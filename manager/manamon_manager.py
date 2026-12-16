"""Manamon Server Manager: run and manage a Manamon 1 community server without the command line.

- Host tab: run a server on this computer (name, welcome message, port, approval, sign-ups),
  start/stop it, allow it through Windows Firewall, and watch its log.
- Connect tab: sign in as an owner or admin to any Manamon 1 server (this computer or a VPS).
- Accounts, Online, Gifts and Settings tabs: manage the connected server.

Built with wxPython (native Windows controls, so screen readers read it) and speaks status
messages through the screen reader with accessible_output2, like the PlayPalace client.
"""
import asyncio
import base64
import ctypes
import json
import logging
import os
import socket
import sys
import threading

import websockets
import wx

HERE = os.path.dirname(os.path.abspath(__file__))
if not getattr(sys, "frozen", False):
    sys.path.insert(0, os.path.join(HERE, "..", "server"))
from manamon_server.db import Database  # noqa: E402
from manamon_server.server import ManamonServer  # noqa: E402

APP_NAME = "Manamon Server Manager"
DATA_DIR = os.path.join(os.environ.get("APPDATA", HERE), APP_NAME)
PREFS_FILE = os.path.join(DATA_DIR, "manager.json")
DEFAULT_PORT = 9589

# ------------------------------------------------------------------------------------------------
# Speech

try:
    from accessible_output2.outputs.auto import Auto
    _speech = Auto()
except Exception:  # no screen reader output available
    _speech = None


def speak(text, interrupt=True):
    if _speech is None or not text:
        return
    try:
        _speech.speak(text, interrupt=interrupt)
    except Exception:
        pass


# ------------------------------------------------------------------------------------------------
# Preferences

def load_prefs():
    try:
        with open(PREFS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_prefs(prefs):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(PREFS_FILE, "w", encoding="utf-8") as f:
        json.dump(prefs, f, indent=1)


def hide(text):
    return base64.b64encode(text.encode("utf-8")).decode("ascii") if text else ""


def unhide(text):
    try:
        return base64.b64decode(text.encode("ascii")).decode("utf-8") if text else ""
    except Exception:
        return ""


def local_addresses():
    found = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in found and not ip.startswith("127."):
                found.append(ip)
    except OSError:
        pass
    return found


# ------------------------------------------------------------------------------------------------
# A server running on this computer (in a background thread)

class GuiLogHandler(logging.Handler):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback
        self.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))

    def emit(self, record):
        try:
            self.callback(self.format(record))
        except Exception:
            pass


class LocalServer:
    def __init__(self, on_log, on_stopped):
        self.on_log = on_log
        self.on_stopped = on_stopped
        self.thread = None
        self.loop = None
        self.stop_future = None
        self.running = False
        self.has_accounts = True
        self.handler = GuiLogHandler(on_log)
        log = logging.getLogger("manamon1")
        log.setLevel(logging.INFO)
        log.addHandler(self.handler)

    def start(self, settings):
        """Starts the server; returns (ok, error message). Waits until it is listening."""
        ready = threading.Event()
        result = {"ok": False, "error": ""}

        def run():
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            try:
                self.loop.run_until_complete(self._serve(settings, ready, result))
            except Exception as e:  # pragma: no cover - reported to the user
                result["error"] = str(e)
                ready.set()
            finally:
                self.running = False
                self.loop.close()
                wx.CallAfter(self.on_stopped)

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        ready.wait(15)
        self.has_accounts = result.get("has_accounts", True)
        return result["ok"], result["error"]

    async def _serve(self, settings, ready, result):
        os.makedirs(DATA_DIR, exist_ok=True)
        db = Database(os.path.join(DATA_DIR, "manamon1.db"))
        db.set_setting("name", settings["name"])
        db.set_setting("motd", settings["motd"])
        db.set_setting("auto_approve", "0" if settings["approval"] else "1")
        db.set_setting("registration_open", "1" if settings["signups"] else "0")
        srv = ManamonServer({"name": settings["name"], "motd": settings["motd"]}, db)
        try:
            server = await websockets.serve(srv.handler, settings.get("host", "0.0.0.0"), settings["port"],
                                            max_size=4 * 1024 * 1024, ping_interval=20, ping_timeout=40)
        except OSError as e:
            result["error"] = (f"The server could not listen on {settings.get('host', '0.0.0.0')} port {settings['port']} "
                               f"({e.strerror or e}). Another program may be using the port, or the address is not one of this computer's.")
            ready.set()
            return
        self.stop_future = self.loop.create_future()
        self.running = True
        result["ok"] = True
        result["has_accounts"] = db.user_count() > 0
        logging.getLogger("manamon1").info("Server '%s' started on %s port %d", settings["name"], settings.get("host", "0.0.0.0"), settings["port"])
        ready.set()
        await self.stop_future
        server.close()
        await server.wait_closed()
        logging.getLogger("manamon1").info("Server stopped")

    def stop(self):
        if self.loop and self.stop_future and not self.stop_future.done():
            self.loop.call_soon_threadsafe(self.stop_future.set_result, True)


# ------------------------------------------------------------------------------------------------
# Admin connection to a server (local or remote)

class AdminClient:
    def __init__(self, on_notice, on_lost):
        self.on_notice = on_notice
        self.on_lost = on_lost
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self.ws = None
        self.waiting = []  # (reply type, future)
        self.welcome = {}
        self.username = ""
        self.role = ""

    @property
    def connected(self):
        return self.ws is not None

    def _call(self, coro, timeout=15):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def connect(self, host, port):
        return self._call(self._connect(host, port))

    async def _connect(self, host, port):
        await self._close()
        try:
            self.ws = await asyncio.wait_for(websockets.connect(f"ws://{host}:{port}", max_size=4 * 1024 * 1024), 8)
        except Exception as e:
            self.ws = None
            return False, f"Could not connect to {host} port {port}: {e}"
        fut = self.loop.create_future()
        self.waiting.append(("welcome", fut))
        self.loop.create_task(self._reader(self.ws))
        try:
            self.welcome = await asyncio.wait_for(fut, 10)
        except asyncio.TimeoutError:
            await self._close()
            return False, "That address did not answer like a Manamon 1 server."
        return True, ""

    async def _reader(self, ws):
        try:
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                t = msg.get("type")
                for i, (want, fut) in enumerate(self.waiting):
                    if want == t and not fut.done():
                        fut.set_result(msg)
                        del self.waiting[i]
                        break
                else:
                    if t in ("notice", "kicked", "error"):
                        wx.CallAfter(self.on_notice, msg.get("message", ""))
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            if self.ws is ws:
                self.ws = None
                wx.CallAfter(self.on_lost)

    def request(self, msg, reply_type, timeout=15):
        if not self.connected:
            return None
        try:
            return self._call(self._request(msg, reply_type), timeout + 2)
        except Exception:
            return None

    async def _request(self, msg, reply_type):
        fut = self.loop.create_future()
        self.waiting.append((reply_type, fut))
        await self.ws.send(json.dumps(msg))
        return await asyncio.wait_for(fut, 15)

    def admin(self, action, **fields):
        return self.request({"type": "admin", "action": action, **fields}, "result")

    def close(self):
        try:
            self._call(self._close(), 5)
        except Exception:
            pass

    async def _close(self):
        ws, self.ws = self.ws, None
        self.username = ""
        self.role = ""
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass


def reply_text(r, fallback="The server did not answer."):
    if r is None:
        return fallback
    return r.get("message", "") or ("Done." if r.get("ok") else "That did not work.")


# ------------------------------------------------------------------------------------------------
# Small helpers for building accessible forms

def labelled(parent, sizer, label, ctrl_factory):
    """Static text directly before its control, so screen readers name the control."""
    sizer.Add(wx.StaticText(parent, label=label), 0, wx.TOP | wx.LEFT | wx.RIGHT, 6)
    ctrl = ctrl_factory()
    ctrl.SetName(label.replace("&", "").rstrip(":"))
    sizer.Add(ctrl, 0, wx.EXPAND | wx.ALL, 6)
    return ctrl


def ask_text(parent, title, prompt, value="", password=False):
    style = wx.TextEntryDialogStyle | (wx.TE_PASSWORD if password else 0)
    dlg = wx.TextEntryDialog(parent, prompt, title, value, style=style)
    try:
        return dlg.GetValue().strip() if dlg.ShowModal() == wx.ID_OK else None
    finally:
        dlg.Destroy()


def confirm(parent, question, title=APP_NAME):
    return wx.MessageBox(question, title, wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, parent) == wx.YES


# ------------------------------------------------------------------------------------------------
# Pages

class HostPage(wx.Panel):
    def __init__(self, parent, frame):
        super().__init__(parent)
        self.frame = frame
        prefs = frame.prefs.get("host", {})
        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(wx.StaticText(self, label="Run a Manamon 1 server on this computer."), 0, wx.ALL, 6)
        self.name = labelled(self, s, "Server &name:", lambda: wx.TextCtrl(self, value=prefs.get("name", "My Manamon 1 server")))
        self.motd = labelled(self, s, "&Welcome message:", lambda: wx.TextCtrl(self, value=prefs.get("motd", "Welcome!")))
        self.bind = labelled(self, s, "Listen on a&ddress (0.0.0.0 means every network on this computer):", lambda: wx.TextCtrl(self, value=prefs.get("host", "0.0.0.0")))
        self.port = labelled(self, s, "&Port:", lambda: wx.SpinCtrl(self, min=1, max=65535, initial=int(prefs.get("port", DEFAULT_PORT))))
        self.approval = wx.CheckBox(self, label="New accounts need &approval by an owner or admin")
        self.approval.SetValue(bool(prefs.get("approval", False)))
        s.Add(self.approval, 0, wx.ALL, 6)
        self.signups = wx.CheckBox(self, label="Players can &create their own accounts")
        self.signups.SetValue(bool(prefs.get("signups", True)))
        s.Add(self.signups, 0, wx.ALL, 6)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.start_btn = wx.Button(self, label="&Start server")
        self.stop_btn = wx.Button(self, label="S&top server")
        self.fw_btn = wx.Button(self, label="Allow through Windows &Firewall")
        for b in (self.start_btn, self.stop_btn, self.fw_btn):
            row.Add(b, 0, wx.ALL, 6)
        s.Add(row)
        self.status = labelled(self, s, "Status:", lambda: wx.TextCtrl(self, value="Stopped.", style=wx.TE_READONLY))
        self.log = labelled(self, s, "Server &log:", lambda: wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 160)))
        s.Add(wx.StaticText(self, label="Players outside your home network can only reach a server on this computer if your router forwards the port to it."), 0, wx.ALL, 6)
        self.SetSizer(s)
        self.stop_btn.Disable()
        self.start_btn.Bind(wx.EVT_BUTTON, self.on_start)
        self.stop_btn.Bind(wx.EVT_BUTTON, self.on_stop)
        self.fw_btn.Bind(wx.EVT_BUTTON, self.on_firewall)
        self.server = LocalServer(self.add_log, self.on_server_stopped)

    def add_log(self, line):
        wx.CallAfter(self.log.AppendText, line + "\n")

    def settings(self):
        return {"name": self.name.GetValue().strip() or "My Manamon 1 server", "motd": self.motd.GetValue().strip(),
                "host": self.bind.GetValue().strip() or "0.0.0.0", "port": self.port.GetValue(),
                "approval": self.approval.GetValue(), "signups": self.signups.GetValue()}

    def on_start(self, _evt):
        st = self.settings()
        self.frame.prefs["host"] = st
        save_prefs(self.frame.prefs)
        self.status.SetValue("Starting...")
        ok, err = self.server.start(st)
        if not ok:
            self.status.SetValue("Stopped.")
            wx.MessageBox(err or "The server could not start.", APP_NAME, wx.ICON_ERROR, self)
            return
        addresses = local_addresses()
        where = (" On your home network, players use " + " or ".join(addresses) + ".") if addresses else ""
        on = "" if st["host"] in ("0.0.0.0", "::") else f" {st['host']}"
        self.status.SetValue(f"Running on{on} port {st['port']}.{where}")
        speak(f"Server started on port {st['port']}.")
        self.start_btn.Disable()
        self.stop_btn.Enable()
        for c in (self.name, self.motd, self.bind, self.port, self.approval, self.signups):
            c.Disable()
        self.frame.connect_page.connect_local(st["port"], self.server.has_accounts, st["host"])

    def on_stop(self, _evt):
        if self.frame.client.connected and self.frame.connect_page.host.GetValue() in ("127.0.0.1", "localhost", self.bind.GetValue().strip()):
            self.frame.connect_page.disconnect(silent=True)
        self.server.stop()

    def on_server_stopped(self):
        self.status.SetValue("Stopped.")
        speak("Server stopped.")
        self.start_btn.Enable()
        self.stop_btn.Disable()
        for c in (self.name, self.motd, self.bind, self.port, self.approval, self.signups):
            c.Enable()

    def on_firewall(self, _evt):
        port = self.port.GetValue()
        params = f'advfirewall firewall add rule name="Manamon 1 server (port {port})" dir=in action=allow protocol=TCP localport={port}'
        r = ctypes.windll.shell32.ShellExecuteW(None, "runas", "netsh", params, None, 0)
        if r > 32:
            speak("Windows will ask for permission. After you allow it, the firewall lets players in on port " + str(port) + ".")
        else:
            wx.MessageBox("Windows Firewall could not be changed.", APP_NAME, wx.ICON_ERROR, self)


class ConnectPage(wx.Panel):
    def __init__(self, parent, frame):
        super().__init__(parent)
        self.frame = frame
        prefs = frame.prefs.get("connect", {})
        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(wx.StaticText(self, label="Sign in to a Manamon 1 server as an owner or admin to manage it."), 0, wx.ALL, 6)
        self.host = labelled(self, s, "Server &address:", lambda: wx.TextCtrl(self, value=prefs.get("host", "")))
        self.port = labelled(self, s, "&Port:", lambda: wx.SpinCtrl(self, min=1, max=65535, initial=int(prefs.get("port", DEFAULT_PORT))))
        self.user = labelled(self, s, "Account &name:", lambda: wx.TextCtrl(self, value=prefs.get("username", "")))
        self.password = labelled(self, s, "Pass&word:", lambda: wx.TextCtrl(self, value=unhide(prefs.get("password", "")), style=wx.TE_PASSWORD))
        self.remember = wx.CheckBox(self, label="&Remember the password on this computer")
        self.remember.SetValue(bool(prefs.get("password")))
        s.Add(self.remember, 0, wx.ALL, 6)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.connect_btn = wx.Button(self, label="&Connect")
        self.register_btn = wx.Button(self, label="Create &account")
        self.disconnect_btn = wx.Button(self, label="&Disconnect")
        for b in (self.connect_btn, self.register_btn, self.disconnect_btn):
            row.Add(b, 0, wx.ALL, 6)
        s.Add(row)
        self.status = labelled(self, s, "Status:", lambda: wx.TextCtrl(self, value="Not connected.", style=wx.TE_READONLY))
        self.messages = labelled(self, s, "&Messages from the server:", lambda: wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 120)))
        self.SetSizer(s)
        self.disconnect_btn.Disable()
        self.connect_btn.Bind(wx.EVT_BUTTON, lambda e: self.connect())
        self.register_btn.Bind(wx.EVT_BUTTON, lambda e: self.register())
        self.disconnect_btn.Bind(wx.EVT_BUTTON, lambda e: self.disconnect())

    def remember_prefs(self):
        self.frame.prefs["connect"] = {"host": self.host.GetValue().strip(), "port": self.port.GetValue(),
                                       "username": self.user.GetValue().strip(),
                                       "password": hide(self.password.GetValue()) if self.remember.GetValue() else ""}
        save_prefs(self.frame.prefs)

    def connect_local(self, port, has_accounts, listen="0.0.0.0"):
        """After starting a server here: sign in to it, creating the owner account the first time."""
        address = "127.0.0.1" if listen in ("0.0.0.0", "::", "") else listen
        self.host.SetValue(address)
        self.port.SetValue(port)
        client = self.frame.client
        ok, err = client.connect(address, port)
        if not ok:
            return
        if not has_accounts:
            if confirm(self, "This server has no accounts yet. The first account created becomes its owner. Create your owner account now? You can use the same account in the game."):
                self.register(already_connected=True)
            else:
                client.close()
            return
        if self.user.GetValue().strip() and self.password.GetValue():
            self.login(already_connected=True)
            return
        client.close()
        self.status.SetValue("Type your owner or admin account name and password, then choose Connect.")
        self.frame.notebook.SetSelection(1)
        self.user.SetFocus()

    def connect(self):
        host = self.host.GetValue().strip()
        if not host:
            wx.MessageBox("Type the server's address first.", APP_NAME, wx.ICON_INFORMATION, self)
            self.host.SetFocus()
            return
        self.status.SetValue(f"Connecting to {host}...")
        speak(f"Connecting to {host}.")
        self.connect_btn.Disable()
        port = self.port.GetValue()

        def work():
            ok, err = self.frame.client.connect(host, port)
            wx.CallAfter(self._after_connect, ok, err)

        threading.Thread(target=work, daemon=True).start()

    def _after_connect(self, ok, err):
        self.connect_btn.Enable()
        if not ok:
            self.status.SetValue("Not connected.")
            wx.MessageBox(err + "

The server may be offline, or a firewall may be blocking the port.", APP_NAME, wx.ICON_ERROR, self)
            return
        self.login(already_connected=True)

    def login(self, already_connected=False):
        client = self.frame.client
        name, pw = self.user.GetValue().strip(), self.password.GetValue()
        if not name or not pw:
            self.status.SetValue("Connected. Type your account name and password, then choose Connect.")
            return
        r = client.request({"type": "login", "username": name, "password": pw}, "login_result")
        if r is None or not r.get("ok"):
            client.close()
            self.status.SetValue("Not connected.")
            wx.MessageBox(reply_text(r), APP_NAME, wx.ICON_ERROR, self)
            return
        client.username, client.role = r.get("username", name), r.get("role", "")
        self.remember_prefs()
        server = client.welcome.get("server", "")
        text = f"Signed in to {server} as {client.username} ({client.role})."
        if client.role not in ("owner", "admin"):
            text += " Only owners and admins can manage the server."
        if r.get("pending"):
            text += f" {r['pending']} sign-ups are waiting for approval."
        self.status.SetValue(text)
        speak(text)
        self.frame.set_connected(client.role in ("owner", "admin"))
        self.connect_btn.Disable()
        self.disconnect_btn.Enable()

    def register(self, already_connected=False):
        client = self.frame.client
        if not already_connected:
            host = self.host.GetValue().strip()
            if not host:
                wx.MessageBox("Type the server's address first.", APP_NAME, wx.ICON_INFORMATION, self)
                return
            ok, err = client.connect(host, self.port.GetValue())
            if not ok:
                wx.MessageBox(err, APP_NAME, wx.ICON_ERROR, self)
                return
        name = ask_text(self, "Create account", "Account name (3 to 24 letters, numbers, spaces, dots, dashes or underscores):", self.user.GetValue())
        if not name:
            return
        pw = ask_text(self, "Create account", "Password (at least 6 characters):", password=True)
        if not pw:
            return
        r = client.request({"type": "register", "username": name, "password": pw}, "register_result")
        wx.MessageBox(reply_text(r), APP_NAME, wx.ICON_INFORMATION if r and r.get("ok") else wx.ICON_ERROR, self)
        if r and r.get("ok"):
            self.user.SetValue(name)
            self.password.SetValue(pw)
            if r.get("approved"):
                self.login(already_connected=True)

    def disconnect(self, silent=False):
        self.frame.client.close()
        self.on_lost(silent)

    def on_lost(self, silent=False):
        self.status.SetValue("Not connected.")
        self.connect_btn.Enable()
        self.disconnect_btn.Disable()
        self.frame.set_connected(False)
        if not silent:
            speak("Disconnected from the server.")

    def add_message(self, text):
        self.messages.AppendText(text + "\n")
        speak(text, interrupt=False)


class AccountsPage(wx.Panel):
    def __init__(self, parent, frame):
        super().__init__(parent)
        self.frame = frame
        self.users = []
        s = wx.BoxSizer(wx.VERTICAL)
        self.only_pending = wx.CheckBox(self, label="Show only sign-ups &waiting for approval")
        s.Add(self.only_pending, 0, wx.ALL, 6)
        self.list = labelled(self, s, "&Accounts:", lambda: wx.ListBox(self, size=(-1, 200)))
        grid = wx.GridSizer(cols=3, hgap=6, vgap=6)
        actions = [("A&pprove", "approve"), ("&Deny sign-up", "deny"), ("Dis&connect", "kick"),
                   ("&Ban", "ban"), ("&Unban", "unban"), ("Set new pass&word", "reset_password"),
                   ("Make u&ser", "role:user"), ("Make ad&min", "role:admin"), ("Make &owner", "role:owner")]
        for label, action in actions:
            b = wx.Button(self, label=label)
            b.Bind(wx.EVT_BUTTON, lambda e, a=action: self.do(a))
            grid.Add(b, 0, wx.EXPAND)
        s.Add(grid, 0, wx.ALL | wx.EXPAND, 6)
        refresh = wx.Button(self, label="&Refresh")
        refresh.Bind(wx.EVT_BUTTON, lambda e: self.refresh())
        s.Add(refresh, 0, wx.ALL, 6)
        self.SetSizer(s)
        self.only_pending.Bind(wx.EVT_CHECKBOX, lambda e: self.refresh())

    def refresh(self):
        r = self.frame.client.admin("users")
        if r is None or not r.get("ok"):
            return
        self.users = r.get("users", [])
        if self.only_pending.GetValue():
            self.users = [u for u in self.users if not u.get("approved")]
        keep = self.list.GetSelection()
        self.list.Set([f"{u['username']}, {u['role']}" + ("" if u.get("approved") else ", waiting for approval") for u in self.users]
                      or ["No accounts."])
        if self.users:
            self.list.SetSelection(min(max(keep, 0), len(self.users) - 1))

    def do(self, action):
        i = self.list.GetSelection()
        if i == wx.NOT_FOUND or i >= len(self.users):
            wx.MessageBox("Choose an account in the list first.", APP_NAME, wx.ICON_INFORMATION, self)
            self.list.SetFocus()
            return
        name = self.users[i]["username"]
        fields = {"username": name}
        if action.startswith("role:"):
            fields["role"] = action[5:]
            action = "set_role"
        if action == "ban" and not confirm(self, f"Ban {name}?"):
            return
        if action == "deny" and not confirm(self, f"Remove {name}'s sign-up?"):
            return
        if action == "reset_password":
            pw = ask_text(self, "New password", f"The new password for {name} (at least 6 characters):", password=True)
            if not pw:
                return
            fields["password"] = pw
        r = self.frame.client.admin(action, **fields)
        speak(reply_text(r))
        self.refresh()
        self.list.SetFocus()


class OnlinePage(wx.Panel):
    def __init__(self, parent, frame):
        super().__init__(parent)
        self.frame = frame
        s = wx.BoxSizer(wx.VERTICAL)
        self.list = labelled(self, s, "&Players online:", lambda: wx.ListBox(self, size=(-1, 220)))
        refresh = wx.Button(self, label="&Refresh")
        refresh.Bind(wx.EVT_BUTTON, lambda e: self.refresh())
        s.Add(refresh, 0, wx.ALL, 6)
        self.SetSizer(s)

    def refresh(self):
        r = self.frame.client.request({"type": "who"}, "who")
        if r is None:
            return
        users = r.get("users", [])
        self.list.Set(users or ["Nobody is online."])
        speak(f"{len(users)} online.")


class GiftsPage(wx.Panel):
    def __init__(self, parent, frame):
        super().__init__(parent)
        self.frame = frame
        self.gifts = []
        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(wx.StaticText(self, label="Unknown gifts players can download from this server. Gift files (.mgft) are made in the game: F1 debug panel, Create Unknown Gift."), 0, wx.ALL, 6)
        self.list = labelled(self, s, "&Gifts:", lambda: wx.ListBox(self, size=(-1, 180)))
        row = wx.BoxSizer(wx.HORIZONTAL)
        add = wx.Button(self, label="&Add a gift file...")
        remove = wx.Button(self, label="R&emove gift")
        refresh = wx.Button(self, label="&Refresh")
        for b in (add, remove, refresh):
            row.Add(b, 0, wx.ALL, 6)
        s.Add(row)
        self.SetSizer(s)
        add.Bind(wx.EVT_BUTTON, self.on_add)
        remove.Bind(wx.EVT_BUTTON, self.on_remove)
        refresh.Bind(wx.EVT_BUTTON, lambda e: self.refresh())

    def refresh(self):
        r = self.frame.client.request({"type": "gifts"}, "gifts")
        if r is None:
            return
        self.gifts = r.get("gifts", [])
        self.list.Set([g["name"] for g in self.gifts] or ["No gifts."])

    def on_add(self, _evt):
        dlg = wx.FileDialog(self, "Choose a gift file", wildcard="Manamon gift (*.mgft)|*.mgft|All files|*.*",
                            style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            path = dlg.GetPath()
        finally:
            dlg.Destroy()
        name = ask_text(self, "Gift name", "The name players see for this gift:", os.path.splitext(os.path.basename(path))[0])
        if not name:
            return
        with open(path, "rb") as f:
            data = base64.b64encode(f.read()).decode("ascii")
        r = self.frame.client.admin("add_gift", name=name, data=data)
        speak(reply_text(r))
        self.refresh()

    def on_remove(self, _evt):
        i = self.list.GetSelection()
        if i == wx.NOT_FOUND or i >= len(self.gifts):
            wx.MessageBox("Choose a gift in the list first.", APP_NAME, wx.ICON_INFORMATION, self)
            return
        g = self.gifts[i]
        if not confirm(self, f"Remove the gift {g['name']}?"):
            return
        r = self.frame.client.admin("remove_gift", id=g["id"])
        speak(reply_text(r))
        self.refresh()


class SettingsPage(wx.Panel):
    def __init__(self, parent, frame):
        super().__init__(parent)
        self.frame = frame
        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(wx.StaticText(self, label="Settings of the connected server. Only owners can change them."), 0, wx.ALL, 6)
        self.name = labelled(self, s, "Server &name:", lambda: wx.TextCtrl(self))
        self.motd = labelled(self, s, "&Welcome message:", lambda: wx.TextCtrl(self))
        self.approval = wx.CheckBox(self, label="New accounts need &approval by an owner or admin")
        s.Add(self.approval, 0, wx.ALL, 6)
        self.signups = wx.CheckBox(self, label="Players can &create their own accounts")
        s.Add(self.signups, 0, wx.ALL, 6)
        self.online = labelled(self, s, "Players online:", lambda: wx.TextCtrl(self, style=wx.TE_READONLY))
        row = wx.BoxSizer(wx.HORIZONTAL)
        save = wx.Button(self, label="&Save settings")
        refresh = wx.Button(self, label="&Refresh")
        row.Add(save, 0, wx.ALL, 6)
        row.Add(refresh, 0, wx.ALL, 6)
        s.Add(row)
        self.SetSizer(s)
        save.Bind(wx.EVT_BUTTON, self.on_save)
        refresh.Bind(wx.EVT_BUTTON, lambda e: self.refresh())
        self.loaded = {}

    def refresh(self):
        r = self.frame.client.admin("settings")
        if r is None or not r.get("ok"):
            return
        self.loaded = r
        self.name.SetValue(r.get("name", ""))
        self.motd.SetValue(r.get("motd", ""))
        self.approval.SetValue(not r.get("auto_approve", True))
        self.signups.SetValue(bool(r.get("registration_open", True)))
        self.online.SetValue(str(r.get("online", 0)))

    def on_save(self, _evt):
        c = self.frame.client
        results = []
        if self.name.GetValue().strip() != self.loaded.get("name") or self.motd.GetValue().strip() != self.loaded.get("motd"):
            results.append(c.admin("set_info", name=self.name.GetValue().strip(), motd=self.motd.GetValue().strip()))
        if self.approval.GetValue() == bool(self.loaded.get("auto_approve", True)):
            results.append(c.admin("set_auto_approve", value=not self.approval.GetValue()))
        if self.signups.GetValue() != bool(self.loaded.get("registration_open", True)):
            results.append(c.admin("set_registration", value=self.signups.GetValue()))
        if not results:
            speak("Nothing changed.")
            return
        failed = [reply_text(r) for r in results if r is None or not r.get("ok")]
        if failed:
            wx.MessageBox("\n".join(failed), APP_NAME, wx.ICON_ERROR, self)
        else:
            speak("Settings saved.")
        self.refresh()


# ------------------------------------------------------------------------------------------------
# Main window

class MainFrame(wx.Frame):
    def __init__(self):
        super().__init__(None, title=APP_NAME, size=(720, 640))
        self.prefs = load_prefs()
        self.client = AdminClient(self.on_notice, self.on_lost)
        panel = wx.Panel(self)
        self.notebook = wx.Notebook(panel)
        self.host_page = HostPage(self.notebook, self)
        self.connect_page = ConnectPage(self.notebook, self)
        self.accounts_page = AccountsPage(self.notebook, self)
        self.online_page = OnlinePage(self.notebook, self)
        self.gifts_page = GiftsPage(self.notebook, self)
        self.settings_page = SettingsPage(self.notebook, self)
        self.notebook.AddPage(self.host_page, "Host on this computer")
        self.notebook.AddPage(self.connect_page, "Connect")
        self.notebook.AddPage(self.accounts_page, "Accounts")
        self.notebook.AddPage(self.online_page, "Online")
        self.notebook.AddPage(self.gifts_page, "Gifts")
        self.notebook.AddPage(self.settings_page, "Settings")
        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(self.notebook, 1, wx.EXPAND | wx.ALL, 4)
        panel.SetSizer(s)
        self.manage_pages = (self.accounts_page, self.online_page, self.gifts_page, self.settings_page)
        self.set_connected(False)
        self.notebook.Bind(wx.EVT_NOTEBOOK_PAGE_CHANGED, self.on_page)
        self.Bind(wx.EVT_CLOSE, self.on_close)

    def set_connected(self, manage):
        for p in self.manage_pages:
            p.Enable(manage)
        if manage:
            self.accounts_page.refresh()
            self.settings_page.refresh()

    def on_page(self, evt):
        page = self.notebook.GetPage(evt.GetSelection())
        if page in self.manage_pages and page.IsEnabled() and hasattr(page, "refresh"):
            page.refresh()
        elif page in self.manage_pages:
            speak("Connect to a server as an owner or admin first, on the Connect tab.")
        evt.Skip()

    def on_notice(self, text):
        self.connect_page.add_message(text)
        if self.accounts_page.IsEnabled():
            self.accounts_page.refresh()

    def on_lost(self):
        self.connect_page.on_lost()

    def on_close(self, evt):
        if self.host_page.server.running:
            if not confirm(self, "The server is running. Closing the manager stops it. Close anyway?"):
                evt.Veto()
                return
            self.host_page.server.stop()
        self.client.close()
        evt.Skip()


def main():
    app = wx.App()
    frame = MainFrame()
    frame.Show()
    if "--start" in sys.argv:  # start hosting right away with the saved Host settings
        wx.CallAfter(frame.host_page.on_start, None)
    app.MainLoop()


if __name__ == "__main__":
    main()
