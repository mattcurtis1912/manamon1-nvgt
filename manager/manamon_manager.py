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
import ssl
import sys
import threading

import websockets
import wx
import wx.adv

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


# ---------------------------------------------------------------------------------------------
# Secrets (the control key and remembered passwords) live in Windows Credential Manager, which
# protects them with DPAPI for the signed-in Windows user. They are never written to manager.json.
from ctypes import wintypes  # noqa: E402

CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2


class _CREDENTIAL(ctypes.Structure):
    _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]


try:
    _advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    _advapi.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIAL), wintypes.DWORD]
    _advapi.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(_CREDENTIAL))]
    _advapi.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    _advapi.CredFree.argtypes = [ctypes.c_void_p]
except (OSError, AttributeError):
    _advapi = None

SECRET_CONTROL_KEY = APP_NAME + "/control key"
SECRET_ADMIN_PASSWORD = APP_NAME + "/admin password"


def secret_set(target, value, user=""):
    """Stores a secret in Credential Manager (an empty value removes it)."""
    if _advapi is None:
        return False
    if not value:
        _advapi.CredDeleteW(target, CRED_TYPE_GENERIC, 0)
        return True
    blob = value.encode("utf-8")
    buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
    c = _CREDENTIAL()
    c.Type = CRED_TYPE_GENERIC
    c.TargetName = target
    c.UserName = user or None
    c.CredentialBlobSize = len(blob)
    c.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
    c.Persist = CRED_PERSIST_LOCAL_MACHINE
    ok = bool(_advapi.CredWriteW(ctypes.byref(c), 0))
    ctypes.memset(buf, 0, len(blob))
    return ok


def secret_get(target):
    if _advapi is None:
        return ""
    p = ctypes.POINTER(_CREDENTIAL)()
    if not _advapi.CredReadW(target, CRED_TYPE_GENERIC, 0, ctypes.byref(p)):
        return ""
    try:
        c = p.contents
        return ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize).decode("utf-8", "replace")
    finally:
        _advapi.CredFree(p)


def migrate_old_secrets(prefs):
    """Older versions kept the control key and password base64-encoded in manager.json:
    move them into Credential Manager and remove them from the file."""
    changed = False
    for section, field, target in (("remote", "key", SECRET_CONTROL_KEY), ("connect", "password", SECRET_ADMIN_PASSWORD)):
        old = prefs.get(section, {}).get(field)
        if old:
            try:
                secret_set(target, base64.b64decode(old.encode("ascii")).decode("utf-8"))
            except Exception:
                pass
            prefs[section].pop(field, None)
            if section == "connect":
                prefs[section]["remember"] = True
            changed = True
    if changed:
        save_prefs(prefs)


# ---------------------------------------------------------------------------------------------
# Connections: encrypted (wss://) first, with the certificate checked against Windows' trusted
# certificates. A server that has been encrypted once is never used unencrypted again (so nobody
# can strip the encryption), and an unencrypted server is only used after the person agrees.
SECURITY_PREFS = {}
LOOPBACK = ("127.0.0.1", "localhost", "::1")


class NotEncrypted(Exception):
    pass


def _server_id(host, port):
    return f"{host.lower()}:{port}"


async def open_ws(host, port, max_size):
    """Returns an open websocket. Raises ssl.SSLCertVerificationError for an untrusted certificate,
    NotEncrypted when the server only offers an unencrypted connection the person has not allowed."""
    sid = _server_id(host, port)
    try:
        ws = await asyncio.wait_for(websockets.connect(f"wss://{host}:{port}", ssl=ssl.create_default_context(),
                                                       max_size=max_size), 8)
        tls = SECURITY_PREFS.setdefault("encrypted_servers", [])
        if sid not in tls:
            tls.append(sid)
            plain = SECURITY_PREFS.get("unencrypted_ok", [])
            if sid in plain:
                plain.remove(sid)
            save_prefs(SECURITY_PREFS)
        return ws
    except ssl.SSLCertVerificationError:
        raise
    except Exception as first:
        encrypted_error = first
    if sid in SECURITY_PREFS.get("encrypted_servers", []):
        raise NotEncrypted(f"{host} normally uses encryption, but this time it did not. Someone may be trying to "
                           f"intercept the connection, so nothing was sent. ({encrypted_error})")
    # nothing secret is sent while connecting, so it is safe to check for an unencrypted server
    ws = await asyncio.wait_for(websockets.connect(f"ws://{host}:{port}", max_size=max_size), 8)
    if host.lower() in LOOPBACK or sid in SECURITY_PREFS.get("unencrypted_ok", []):
        return ws
    await ws.close()
    raise NotEncrypted("unencrypted")


def allow_unencrypted(host, port):
    lst = SECURITY_PREFS.setdefault("unencrypted_ok", [])
    if _server_id(host, port) not in lst:
        lst.append(_server_id(host, port))
        save_prefs(SECURITY_PREFS)


def connect_error_text(e, host, port, what="the server"):
    if isinstance(e, ssl.SSLCertVerificationError):
        return (f"Stopped: the security certificate of {host} is not trusted, so this may not be the real server. "
                f"Nothing secret was sent. ({e.verify_message})")
    if isinstance(e, NotEncrypted):
        return str(e)
    return f"Could not reach {what} at {host} port {port}: {e}"


def ask_unencrypted(parent, host, port):
    """Asks before using a server that does not offer encryption; remembers a yes."""
    if confirm(parent, f"{host} port {port} does not use encryption. Passwords, the control key and everything "
                       f"else sent to it could be read by others on the network. Connect anyway?"):
        allow_unencrypted(host, port)
        return True
    return False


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
# Starting with Windows (the current user's Run key; no administrator rights needed)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = APP_NAME


def manager_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --start --tray'
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return f'"{pythonw}" "{os.path.abspath(__file__)}" --start --tray'


def run_at_logon_enabled():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_NAME)
            return True
    except OSError:
        return False


def set_run_at_logon(on):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, manager_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except FileNotFoundError:
                pass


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
    last_unencrypted = False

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
        self.last_unencrypted = False
        try:
            self.ws = await open_ws(host, port, 4 * 1024 * 1024)
        except Exception as e:
            self.ws = None
            self.last_unencrypted = isinstance(e, NotEncrypted) and str(e) == "unencrypted"
            return False, connect_error_text(e, host, port)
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


class ControlClient:
    """Connection to the control service on a remote server (start, stop, settings, log)."""
    last_unencrypted = False


    def __init__(self, on_lost):
        self.on_lost = on_lost
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self.ws = None
        self.lock = threading.Lock()

    @property
    def connected(self):
        return self.ws is not None

    def connect(self, host, port, key):
        try:
            return asyncio.run_coroutine_threadsafe(self._connect(host, port, key), self.loop).result(20)
        except Exception as e:
            return False, str(e)

    async def _connect(self, host, port, key):
        await self._close()
        self.last_unencrypted = False
        try:
            ws = await open_ws(host, port, 1024 * 1024)
        except Exception as e:
            self.last_unencrypted = isinstance(e, NotEncrypted) and str(e) == "unencrypted"
            return False, connect_error_text(e, host, port, "the control service")
        try:
            hello = json.loads(await asyncio.wait_for(ws.recv(), 8))
            if hello.get("type") != "control_hello":
                await ws.close()
                return False, "That port is not a Manamon control service."
            await ws.send(json.dumps({"type": "auth", "token": key}))
            r = json.loads(await asyncio.wait_for(ws.recv(), 8))
        except Exception as e:
            await ws.close()
            return False, f"The control service did not answer: {e}"
        if not r.get("ok"):
            await ws.close()
            return False, r.get("message", "The control key was refused.")
        self.ws = ws
        return True, r.get("message", "")

    def request(self, kind, **fields):
        if not self.connected:
            return None
        with self.lock:
            try:
                return asyncio.run_coroutine_threadsafe(self._request(kind, fields), self.loop).result(30)
            except Exception:
                ws, self.ws = self.ws, None
                if ws is not None:
                    wx.CallAfter(self.on_lost)
                return None

    async def _request(self, kind, fields):
        await self.ws.send(json.dumps({"type": kind, **fields}))
        while True:
            r = json.loads(await asyncio.wait_for(self.ws.recv(), 25))
            if r.get("type") == "control_result" and r.get("request") == kind:
                return r

    def close(self):
        try:
            asyncio.run_coroutine_threadsafe(self._close(), self.loop).result(5)
        except Exception:
            pass

    async def _close(self):
        ws, self.ws = self.ws, None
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
    """Run a server on this computer, or control one on a remote computer (VPS) through its
    control service: Start, Stop, Restart and Save settings act where the server runs."""

    def __init__(self, parent, frame):
        super().__init__(parent)
        self.frame = frame
        prefs = frame.prefs.get("host", {})
        remote = frame.prefs.get("remote", {})
        s = wx.BoxSizer(wx.VERTICAL)
        self.mode = wx.RadioBox(self, label="Where does your server run?",
                                choices=["This computer", "A remote server (VPS) with the control service"],
                                majorDimension=1, style=wx.RA_SPECIFY_COLS)
        self.mode.SetSelection(1 if frame.prefs.get("host_mode") == "remote" else 0)
        s.Add(self.mode, 0, wx.ALL | wx.EXPAND, 6)
        # remote connection
        self.remote_box = wx.BoxSizer(wx.VERTICAL)
        self.r_host = labelled(self, self.remote_box, "Remote server a&ddress:", lambda: wx.TextCtrl(self, value=remote.get("host", "")))
        self.r_port = labelled(self, self.remote_box, "Control p&ort:", lambda: wx.SpinCtrl(self, min=1, max=65535, initial=int(remote.get("port", 9590))))
        self.r_key = labelled(self, self.remote_box, "Control &key (shown at the end of the server setup):", lambda: wx.TextCtrl(self, value=secret_get(SECRET_CONTROL_KEY), style=wx.TE_PASSWORD))
        self.r_connect = wx.Button(self, label="Connect to the &remote server")
        self.remote_box.Add(self.r_connect, 0, wx.ALL, 6)
        s.Add(self.remote_box, 0, wx.EXPAND)
        # settings (both modes)
        self.name = labelled(self, s, "Server &name:", lambda: wx.TextCtrl(self, value=prefs.get("name", "My Manamon 1 server")))
        self.motd = labelled(self, s, "&Welcome message:", lambda: wx.TextCtrl(self, value=prefs.get("motd", "Welcome!")))
        self.bind = labelled(self, s, "Listen on a&ddress (0.0.0.0 means every network on this computer):", lambda: wx.TextCtrl(self, value=prefs.get("host", "0.0.0.0")))
        self.port = labelled(self, s, "&Port players use:", lambda: wx.SpinCtrl(self, min=1, max=65535, initial=int(prefs.get("port", DEFAULT_PORT))))
        self.approval = wx.CheckBox(self, label="New accounts need &approval by an owner or admin")
        self.approval.SetValue(bool(prefs.get("approval", False)))
        s.Add(self.approval, 0, wx.ALL, 6)
        self.signups = wx.CheckBox(self, label="Players can &create their own accounts")
        self.signups.SetValue(bool(prefs.get("signups", True)))
        s.Add(self.signups, 0, wx.ALL, 6)
        self.tray = wx.CheckBox(self, label="&Keep the manager in the system tray when its window is closed or minimized (the server keeps running)")
        self.tray.SetValue(bool(frame.prefs.get("tray", False)))
        s.Add(self.tray, 0, wx.ALL, 6)
        self.startup = wx.CheckBox(self, label="Start the manager and this computer's server when I sign &in to Windows (in the system tray)")
        self.startup.SetValue(run_at_logon_enabled())
        s.Add(self.startup, 0, wx.ALL, 6)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.start_btn = wx.Button(self, label="&Start server")
        self.stop_btn = wx.Button(self, label="S&top server")
        self.restart_btn = wx.Button(self, label="R&estart server")
        self.save_btn = wx.Button(self, label="Sa&ve settings")
        self.fw_btn = wx.Button(self, label="Allow through Windows &Firewall")
        for b in (self.start_btn, self.stop_btn, self.restart_btn, self.save_btn, self.fw_btn):
            row.Add(b, 0, wx.ALL, 4)
        s.Add(row)
        self.status = labelled(self, s, "Status:", lambda: wx.TextCtrl(self, value="Stopped.", style=wx.TE_READONLY))
        self.log = labelled(self, s, "Server &log:", lambda: wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 140)))
        self.log_btn = wx.Button(self, label="Refresh lo&g")
        s.Add(self.log_btn, 0, wx.ALL, 4)
        self.hint = wx.StaticText(self, label="")
        s.Add(self.hint, 0, wx.ALL, 6)
        self.SetSizer(s)
        self.server = LocalServer(self.add_log, self.on_server_stopped)
        self.control = ControlClient(self.on_control_lost)
        self.remote_running = False
        self.timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, lambda e: self.poll_remote(), self.timer)
        self.mode.Bind(wx.EVT_RADIOBOX, self.on_mode)
        self.r_connect.Bind(wx.EVT_BUTTON, self.on_remote_connect)
        self.tray.Bind(wx.EVT_CHECKBOX, self.on_tray_option)
        self.startup.Bind(wx.EVT_CHECKBOX, self.on_startup_option)
        self.start_btn.Bind(wx.EVT_BUTTON, self.on_start)
        self.stop_btn.Bind(wx.EVT_BUTTON, self.on_stop)
        self.restart_btn.Bind(wx.EVT_BUTTON, self.on_restart)
        self.save_btn.Bind(wx.EVT_BUTTON, self.on_save)
        self.fw_btn.Bind(wx.EVT_BUTTON, self.on_firewall)
        self.log_btn.Bind(wx.EVT_BUTTON, lambda e: self.refresh_remote_log())
        self.apply_mode()

    # ------------------------------------------------------------------ mode
    @property
    def remote(self):
        return self.mode.GetSelection() == 1

    def on_mode(self, _evt):
        self.frame.prefs["host_mode"] = "remote" if self.remote else "local"
        save_prefs(self.frame.prefs)
        if not self.remote and self.control.connected:
            self.control.close()
            self.timer.Stop()
        self.apply_mode()
        speak("Remote server: connect with the control key, then Start, Stop and Save settings act on that server." if self.remote
              else "This computer.")

    def apply_mode(self):
        remote = self.remote
        for c in (self.r_host, self.r_port, self.r_key, self.r_connect):
            c.Show(remote)
        for c in (self.bind, self.fw_btn, self.startup):
            c.Show(not remote)
        self.restart_btn.Show(remote)
        self.save_btn.Show(remote)
        self.log_btn.Show(remote)
        self.Layout()
        if remote:
            self.hint.SetLabel("Your server runs on another computer. Its control service (port 9590 by default) starts, stops and configures it. Install it with deploy/setup_manamon_server.sh.")
            if self.control.connected:
                self.poll_remote()
            else:
                self.status.SetValue("Not connected to the remote server.")
                for b in (self.start_btn, self.stop_btn, self.restart_btn, self.save_btn, self.log_btn):
                    b.Disable()
        else:
            self.hint.SetLabel("Players outside your home network can only reach a server on this computer if your router forwards the port to it.")
            running = self.server.running
            self.status.SetValue("Running." if running else "Stopped.")
            self.start_btn.Enable(not running)
            self.stop_btn.Enable(running)
            for c in (self.name, self.motd, self.bind, self.port, self.approval, self.signups):
                c.Enable(not running)

    # ------------------------------------------------------------------ local options
    def add_log(self, line):
        if not self.remote:
            wx.CallAfter(self.log.AppendText, line + "\n")

    def on_tray_option(self, _evt):
        self.frame.prefs["tray"] = self.tray.GetValue()
        save_prefs(self.frame.prefs)
        speak("The manager now goes to the system tray when closed." if self.tray.GetValue() else "Closing the manager now exits it.")

    def on_startup_option(self, _evt):
        on = self.startup.GetValue()
        try:
            set_run_at_logon(on)
        except OSError as e:
            self.startup.SetValue(not on)
            wx.MessageBox(f"Windows startup could not be changed: {e}", APP_NAME, wx.ICON_ERROR, self)
            return
        if on:
            self.tray.SetValue(True)
            self.frame.prefs["tray"] = True
            save_prefs(self.frame.prefs)
            speak("When you sign in to Windows, the manager starts in the system tray and starts this computer's server.")
        else:
            speak("The manager no longer starts with Windows.")

    def settings(self):
        return {"name": self.name.GetValue().strip() or "My Manamon 1 server", "motd": self.motd.GetValue().strip(),
                "host": self.bind.GetValue().strip() or "0.0.0.0", "port": self.port.GetValue(),
                "approval": self.approval.GetValue(), "signups": self.signups.GetValue()}

    # ------------------------------------------------------------------ remote control
    def on_remote_connect(self, _evt):
        host, key = self.r_host.GetValue().strip(), self.r_key.GetValue().strip()
        if not host or not key:
            wx.MessageBox("Type the remote server's address and its control key first.", APP_NAME, wx.ICON_INFORMATION, self)
            return
        self.status.SetValue(f"Connecting to {host}...")
        speak(f"Connecting to {host}.")
        self.r_connect.Disable()
        port = self.r_port.GetValue()

        def work():
            ok, msg = self.control.connect(host, port, key)
            wx.CallAfter(self.after_remote_connect, ok, msg, host, port, key)

        threading.Thread(target=work, daemon=True).start()

    def after_remote_connect(self, ok, msg, host, port, key):
        self.r_connect.Enable()
        if not ok and self.control.last_unencrypted:
            if ask_unencrypted(self, host, port):
                self.on_remote_connect(None)
            else:
                self.status.SetValue("Not connected to the remote server.")
            return
        if not ok:
            self.status.SetValue("Not connected to the remote server.")
            wx.MessageBox(msg, APP_NAME, wx.ICON_ERROR, self)
            return
        self.frame.prefs["remote"] = {"host": host, "port": port}
        secret_set(SECRET_CONTROL_KEY, key)
        save_prefs(self.frame.prefs)
        r = self.control.request("get_settings")
        if r and r.get("ok"):
            self.name.SetValue(r.get("name", ""))
            self.motd.SetValue(r.get("motd", ""))
            self.port.SetValue(int(r.get("port", DEFAULT_PORT)))
            self.approval.SetValue(bool(r.get("approval")))
            self.signups.SetValue(bool(r.get("signups", True)))
        self.poll_remote(announce=True)
        self.refresh_remote_log()
        self.timer.Start(5000)

    def poll_remote(self, announce=False):
        if not self.remote or not self.control.connected:
            return
        r = self.control.request("status")
        if r is None:
            return
        was = self.remote_running
        self.remote_running = bool(r.get("running"))
        text = f"{r.get('name', '')} is {'running' if self.remote_running else 'stopped'} on {self.r_host.GetValue().strip()}, port {r.get('port')}."
        if self.remote_running and r.get("uptime"):
            mins = int(r["uptime"]) // 60
            text += f" Up for {mins} minutes." if mins else " Just started."
        if self.status.GetValue() != text:
            self.status.SetValue(text)
        if announce:
            speak(text)
        elif was != self.remote_running:
            speak("The server is now " + ("running." if self.remote_running else "stopped."))
        self.start_btn.Enable(not self.remote_running)
        self.stop_btn.Enable(self.remote_running)
        self.restart_btn.Enable(True)
        self.save_btn.Enable(True)
        self.log_btn.Enable(True)
        for c in (self.name, self.motd, self.port, self.approval, self.signups):
            c.Enable(True)

    def refresh_remote_log(self):
        r = self.control.request("log")
        if r and r.get("ok"):
            self.log.SetValue("\n".join(r.get("lines", [])))
            self.log.SetInsertionPointEnd()

    def remote_command(self, kind, **fields):
        r = self.control.request(kind, **fields)
        if r is None:
            wx.MessageBox("The remote server's control service did not answer.", APP_NAME, wx.ICON_ERROR, self)
            return None
        if r.get("ok"):
            speak(r.get("message", "Done."))
        else:
            wx.MessageBox(r.get("message", "That did not work."), APP_NAME, wx.ICON_ERROR, self)
        self.remote_running = bool(r.get("running", self.remote_running))
        self.poll_remote()
        self.refresh_remote_log()
        return r

    def on_control_lost(self):
        self.timer.Stop()
        if self.remote:
            self.status.SetValue("Lost the connection to the remote server's control service.")
            speak("Lost the connection to the remote server.")
            for b in (self.start_btn, self.stop_btn, self.restart_btn, self.save_btn, self.log_btn):
                b.Disable()

    # ------------------------------------------------------------------ buttons
    def on_start(self, _evt):
        if self.remote:
            self.remote_command("start")
            return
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
        if self.remote:
            if confirm(self, "Stop the server? Everyone online is disconnected, and nobody can join until you start it again."):
                self.remote_command("stop")
            return
        if self.frame.client.connected and self.frame.connect_page.host.GetValue() in ("127.0.0.1", "localhost", self.bind.GetValue().strip()):
            self.frame.connect_page.disconnect(silent=True)
        self.server.stop()

    def on_restart(self, _evt):
        if self.remote and confirm(self, "Restart the server? Everyone online is disconnected and can sign in again a few seconds later."):
            self.remote_command("restart")

    def on_save(self, _evt):
        if not self.remote:
            return
        st = self.settings()
        self.remote_command("set_settings", name=st["name"], motd=st["motd"], port=st["port"],
                            approval=st["approval"], signups=st["signups"])

    def on_server_stopped(self):
        if self.remote:
            return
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
        self.password = labelled(self, s, "Pass&word:", lambda: wx.TextCtrl(self, value=secret_get(SECRET_ADMIN_PASSWORD) if prefs.get("remember") else "", style=wx.TE_PASSWORD))
        self.remember = wx.CheckBox(self, label="&Remember the password on this computer (kept in Windows Credential Manager)")
        self.remember.SetValue(bool(prefs.get("remember")))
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
                                       "remember": self.remember.GetValue()}
        secret_set(SECRET_ADMIN_PASSWORD, self.password.GetValue() if self.remember.GetValue() else "",
                   self.user.GetValue().strip())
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
        if not ok and self.frame.client.last_unencrypted:
            if ask_unencrypted(self, self.host.GetValue().strip(), self.port.GetValue()):
                self.connect()
            else:
                self.status.SetValue("Not connected.")
            return
        if not ok:
            self.status.SetValue("Not connected.")
            wx.MessageBox(err + " The server may be offline, or a firewall may be blocking the port.", APP_NAME, wx.ICON_ERROR, self)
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
            if not ok and client.last_unencrypted and ask_unencrypted(self, host, self.port.GetValue()):
                ok, err = client.connect(host, self.port.GetValue())
            if not ok:
                if not client.last_unencrypted:
                    wx.MessageBox(err, APP_NAME, wx.ICON_ERROR, self)
                return
        name = ask_text(self, "Create account", "Account name (3 to 24 letters, numbers, spaces, dots, dashes or underscores):", self.user.GetValue())
        if not name:
            return
        pw = ask_text(self, "Create account", "Password (at least 10 characters):", password=True)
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
            pw = ask_text(self, "New password", f"The new password for {name} (at least 10 characters):", password=True)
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


class ControlPage(wx.Panel):
    """Messages to everyone, the server's recent log, and restarting (works for remote servers)."""

    def __init__(self, parent, frame):
        super().__init__(parent)
        self.frame = frame
        s = wx.BoxSizer(wx.VERTICAL)
        self.message = labelled(self, s, "&Message to everyone online:", lambda: wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER))
        send = wx.Button(self, label="&Send to everyone")
        s.Add(send, 0, wx.ALL, 6)
        self.log = labelled(self, s, "Server &log (most recent at the end):", lambda: wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 240)))
        row = wx.BoxSizer(wx.HORIZONTAL)
        refresh = wx.Button(self, label="&Refresh log")
        restart = wx.Button(self, label="Res&tart server")
        row.Add(refresh, 0, wx.ALL, 6)
        row.Add(restart, 0, wx.ALL, 6)
        s.Add(row)
        s.Add(wx.StaticText(self, label="Restart works for servers running as a service, such as on a VPS. For a server running in this manager, use Stop and Start on the Host tab."), 0, wx.ALL, 6)
        self.SetSizer(s)
        send.Bind(wx.EVT_BUTTON, self.on_send)
        self.message.Bind(wx.EVT_TEXT_ENTER, self.on_send)
        refresh.Bind(wx.EVT_BUTTON, lambda e: self.refresh())
        restart.Bind(wx.EVT_BUTTON, self.on_restart)

    def refresh(self):
        r = self.frame.client.admin("log")
        if r is None or not r.get("ok"):
            return
        self.log.SetValue("\n".join(r.get("lines", [])))
        self.log.SetInsertionPointEnd()

    def on_send(self, _evt):
        text = self.message.GetValue().strip()
        if not text:
            self.message.SetFocus()
            return
        r = self.frame.client.admin("announce", message=text)
        speak(reply_text(r))
        if r and r.get("ok"):
            self.message.SetValue("")

    def on_restart(self, _evt):
        if not confirm(self, "Restart the server? Everyone online is disconnected and can sign in again a few seconds later."):
            return
        r = self.frame.client.admin("restart")
        if r and r.get("ok"):
            speak(reply_text(r))
        else:
            wx.MessageBox(reply_text(r), APP_NAME, wx.ICON_INFORMATION, self)


# ------------------------------------------------------------------------------------------------
# System tray

def make_tray_icon():
    bmp = wx.Bitmap(32, 32)
    dc = wx.MemoryDC(bmp)
    dc.SetBackground(wx.Brush(wx.Colour(40, 90, 170)))
    dc.Clear()
    dc.SetTextForeground(wx.WHITE)
    dc.SetFont(wx.Font(18, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD))
    w, h = dc.GetTextExtent("M")
    dc.DrawText("M", (32 - w) // 2, (32 - h) // 2)
    dc.SelectObject(wx.NullBitmap)
    icon = wx.Icon()
    icon.CopyFromBitmap(bmp)
    return icon


class TrayIcon(wx.adv.TaskBarIcon):
    def __init__(self, frame):
        super().__init__()
        self.frame = frame
        self.update_tooltip()
        self.Bind(wx.adv.EVT_TASKBAR_LEFT_DCLICK, lambda e: frame.show_from_tray())

    def update_tooltip(self):
        hp = self.frame.host_page
        running = hp.remote_running if hp.remote else hp.server.running
        self.SetIcon(make_tray_icon(), APP_NAME + (": server running" if running else ""))

    def CreatePopupMenu(self):
        menu = wx.Menu()
        show = menu.Append(wx.ID_ANY, "&Show " + APP_NAME)
        hp = self.frame.host_page
        running = hp.remote_running if hp.remote else hp.server.running
        toggle = menu.Append(wx.ID_ANY, "S&top server" if running else "&Start server")
        menu.AppendSeparator()
        quit_item = menu.Append(wx.ID_EXIT, "E&xit")
        self.Bind(wx.EVT_MENU, lambda e: self.frame.show_from_tray(), show)
        self.Bind(wx.EVT_MENU, lambda e: self.frame.host_page.on_stop(None) if running else self.frame.host_page.on_start(None), toggle)
        self.Bind(wx.EVT_MENU, lambda e: self.frame.exit_app(), quit_item)
        return menu


# ------------------------------------------------------------------------------------------------
# Main window

class MainFrame(wx.Frame):
    def __init__(self):
        super().__init__(None, title=APP_NAME, size=(720, 640))
        self.prefs = load_prefs()
        global SECURITY_PREFS
        SECURITY_PREFS = self.prefs
        migrate_old_secrets(self.prefs)
        self.client = AdminClient(self.on_notice, self.on_lost)
        panel = wx.Panel(self)
        self.notebook = wx.Notebook(panel)
        self.host_page = HostPage(self.notebook, self)
        self.connect_page = ConnectPage(self.notebook, self)
        self.accounts_page = AccountsPage(self.notebook, self)
        self.online_page = OnlinePage(self.notebook, self)
        self.gifts_page = GiftsPage(self.notebook, self)
        self.settings_page = SettingsPage(self.notebook, self)
        self.control_page = ControlPage(self.notebook, self)
        self.notebook.AddPage(self.host_page, "Host on this computer")
        self.notebook.AddPage(self.connect_page, "Connect")
        self.notebook.AddPage(self.accounts_page, "Accounts")
        self.notebook.AddPage(self.online_page, "Online")
        self.notebook.AddPage(self.gifts_page, "Gifts")
        self.notebook.AddPage(self.settings_page, "Settings")
        self.notebook.AddPage(self.control_page, "Server control")
        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(self.notebook, 1, wx.EXPAND | wx.ALL, 4)
        panel.SetSizer(s)
        self.manage_pages = (self.accounts_page, self.online_page, self.gifts_page, self.settings_page, self.control_page)
        self.set_connected(False)
        self.notebook.Bind(wx.EVT_NOTEBOOK_PAGE_CHANGED, self.on_page)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.Bind(wx.EVT_ICONIZE, self.on_iconize)
        self.tray_icon = None
        self.exiting = False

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

    def hide_to_tray(self, announce=True):
        if self.tray_icon is None:
            self.tray_icon = TrayIcon(self)
        else:
            self.tray_icon.update_tooltip()
        self.Hide()
        if announce:
            speak(APP_NAME + " is in the system tray. Press Windows plus B to reach it.")

    def show_from_tray(self):
        self.Show()
        self.Iconize(False)
        self.Raise()
        if self.tray_icon is not None:
            self.tray_icon.RemoveIcon()
            self.tray_icon.Destroy()
            self.tray_icon = None

    def on_iconize(self, evt):
        if evt.IsIconized() and self.prefs.get("tray"):
            wx.CallAfter(self.hide_to_tray)
        evt.Skip()

    def exit_app(self):
        self.exiting = True
        self.Close()

    def on_close(self, evt):
        if not self.exiting and self.prefs.get("tray") and evt.CanVeto():
            evt.Veto()
            self.hide_to_tray()
            return
        if self.host_page.server.running:
            if evt.CanVeto() and not confirm(self, "The server is running. Exiting the manager stops it. Exit anyway?"):
                evt.Veto()
                self.exiting = False
                return
            self.host_page.server.stop()
        self.client.close()
        if self.tray_icon is not None:
            self.tray_icon.RemoveIcon()
            self.tray_icon.Destroy()
            self.tray_icon = None
        evt.Skip()


def main():
    app = wx.App()
    frame = MainFrame()
    if "--tray" in sys.argv:  # started with Windows: go straight to the tray
        frame.hide_to_tray(announce=False)
    else:
        frame.Show()
    if "--start" in sys.argv:  # start hosting right away with the saved Host settings
        wx.CallAfter(frame.host_page.on_start, None)
    app.MainLoop()


if __name__ == "__main__":
    main()
