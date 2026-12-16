"""Control service for a Manamon 1 server on a VPS (python -m manamon_server.control).

It stays running (as the systemd service) and starts, stops and restarts the Manamon server
process on request, so the Manamon Server Manager can control a server on another computer:
Stop in the manager stops the server on the box, Start starts it, settings change it there.

Commands arrive as JSON over a WebSocket on the control port (default 9590) and need the
control key (a long random token in control_token, created by setup_manamon_server.sh).

Messages: control_hello -> {type: auth, token} -> auth_result; then status, start, stop,
restart, log, get_settings, set_settings {name, motd, port, approval, signups}.
The service remembers whether the server should run (state file), also across reboots, and
restarts it if it exits unexpectedly.
"""
import argparse
import asyncio
import collections
import hmac
import json
import logging
import os
import sys
import time

import websockets

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 and older
    import tomli as tomllib

from .db import Database

log = logging.getLogger("manamon1.control")


def load_config(path):
    with open(path, "rb") as f:
        return tomllib.load(f)


def toml_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    return json.dumps(str(v), ensure_ascii=False)


def write_config(path, data):
    lines = []
    for section, values in data.items():
        lines.append(f"[{section}]")
        for k, v in values.items():
            lines.append(f"{k} = {toml_value(v)}")
        lines.append("")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    os.replace(tmp, path)


class Supervisor:
    def __init__(self, config_path):
        self.config_path = os.path.abspath(config_path)
        self.base = os.path.dirname(self.config_path)
        self.state_path = os.path.join(self.base, "server_state")
        self.proc = None
        self.started_at = 0.0
        self.lines = collections.deque(maxlen=400)
        self.want_running = self.read_state()
        self.stopping = False

    # ---------------------------------------------------------------- state and settings
    def read_state(self):
        try:
            with open(self.state_path) as f:
                return f.read().strip() != "stopped"
        except OSError:
            return True

    def write_state(self):
        with open(self.state_path, "w") as f:
            f.write("running" if self.want_running else "stopped")

    def config(self):
        return load_config(self.config_path)

    def database(self):
        server = self.config().get("server", {})
        path = server.get("database", "manamon1.db")
        if not os.path.isabs(path):
            path = os.path.join(self.base, path)
        return Database(path)

    def settings(self):
        server = self.config().get("server", {})
        db = self.database()
        try:
            auto = db.get_setting("auto_approve", "")
            reg = db.get_setting("registration_open", "")
            return {
                "name": db.get_setting("name", "") or server.get("name", "Manamon 1 server"),
                "motd": db.get_setting("motd", None) if db.get_setting("motd", None) is not None else server.get("motd", ""),
                "port": int(server.get("port", 9589)),
                "approval": (auto == "0") if auto != "" else not server.get("auto_approve_new_accounts", True),
                "signups": (reg == "1") if reg != "" else bool(server.get("allow_registration", True)),
            }
        finally:
            db.conn.close()

    def set_settings(self, s):
        data = self.config()
        server = data.setdefault("server", {})
        old_port = int(server.get("port", 9589))
        name = str(s.get("name", "")).strip()[:80] or server.get("name", "Manamon 1 server")
        motd = str(s.get("motd", "")).strip()[:500]
        port = int(s.get("port", old_port))
        if not 1 <= port <= 65535:
            raise ValueError("The port must be between 1 and 65535.")
        server.update({"name": name, "motd": motd, "port": port,
                       "auto_approve_new_accounts": not bool(s.get("approval", False)),
                       "allow_registration": bool(s.get("signups", True))})
        write_config(self.config_path, data)
        db = self.database()
        try:
            db.set_setting("name", name)
            db.set_setting("motd", motd)
            db.set_setting("auto_approve", "0" if s.get("approval") else "1")
            db.set_setting("registration_open", "1" if s.get("signups", True) else "0")
        finally:
            db.conn.close()
        return port != old_port

    # ---------------------------------------------------------------- the server process
    @property
    def running(self):
        return self.proc is not None and self.proc.returncode is None

    async def start(self):
        if self.running:
            return False
        env = dict(os.environ)
        package_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env["PYTHONPATH"] = package_parent + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONUNBUFFERED"] = "1"
        self.proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "manamon_server", "--config", self.config_path,
            cwd=self.base, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        self.started_at = time.time()
        self.lines.append(time.strftime("%Y-%m-%d %H:%M:%S") + " control: server started")
        asyncio.get_running_loop().create_task(self._pump(self.proc))
        return True

    async def _pump(self, proc):
        assert proc.stdout is not None
        async for raw in proc.stdout:
            self.lines.append(raw.decode("utf-8", "replace").rstrip())
        code = await proc.wait()
        self.lines.append(time.strftime("%Y-%m-%d %H:%M:%S") + f" control: server exited (code {code})")
        if self.proc is proc and self.want_running and not self.stopping:
            await asyncio.sleep(2)
            if self.want_running and not self.running:
                await self.start()

    async def stop(self):
        if not self.running:
            return False
        self.stopping = True
        try:
            self.proc.terminate()
            try:
                await asyncio.wait_for(self.proc.wait(), 10)
            except asyncio.TimeoutError:
                self.proc.kill()
                await self.proc.wait()
        finally:
            self.stopping = False
        return True

    def status(self):
        s = self.settings()
        return {"running": self.running, "want_running": self.want_running,
                "uptime": int(time.time() - self.started_at) if self.running else 0,
                "port": s["port"], "name": s["name"]}


class ControlService:
    def __init__(self, supervisor, token):
        self.sup = supervisor
        self.token = token
        self.failed = collections.defaultdict(list)

    async def handler(self, ws):
        addr = ws.remote_address[0] if ws.remote_address else "?"
        await ws.send(json.dumps({"type": "control_hello", "service": "manamon1-control"}))
        authed = False
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            t = msg.get("type")
            if not authed:
                if t != "auth":
                    continue
                now = time.time()
                recent = [x for x in self.failed[addr] if now - x < 60]
                self.failed[addr] = recent
                if len(recent) >= 5:
                    await ws.send(json.dumps({"type": "auth_result", "ok": False, "message": "Too many wrong keys. Wait a minute and try again."}))
                    continue
                if hmac.compare_digest(str(msg.get("token", "")), self.token):
                    authed = True
                    log.info("control connection from %s", addr)
                    await ws.send(json.dumps({"type": "auth_result", "ok": True, "message": "Connected to the control service."}))
                else:
                    self.failed[addr].append(now)
                    await asyncio.sleep(1)
                    await ws.send(json.dumps({"type": "auth_result", "ok": False, "message": "Wrong control key."}))
                continue
            try:
                reply = await self.command(t, msg)
            except Exception as e:  # report problems instead of dropping the connection
                reply = {"ok": False, "message": str(e)}
            reply.setdefault("type", "control_result")
            reply["request"] = t
            await ws.send(json.dumps(reply))

    async def command(self, t, msg):
        sup = self.sup
        if t == "status":
            return {"ok": True, **sup.status()}
        if t == "start":
            sup.want_running = True
            sup.write_state()
            started = await sup.start()
            return {"ok": True, "message": "Server started." if started else "The server is already running.", **sup.status()}
        if t == "stop":
            sup.want_running = False
            sup.write_state()
            stopped = await sup.stop()
            return {"ok": True, "message": "Server stopped." if stopped else "The server is already stopped.", **sup.status()}
        if t == "restart":
            sup.want_running = True
            sup.write_state()
            await sup.stop()
            await sup.start()
            return {"ok": True, "message": "Server restarted.", **sup.status()}
        if t == "log":
            return {"ok": True, "lines": list(sup.lines)[-200:]}
        if t == "get_settings":
            return {"ok": True, **sup.settings()}
        if t == "set_settings":
            port_changed = sup.set_settings(msg)
            text = "Settings saved."
            if port_changed and sup.running:
                await sup.stop()
                await sup.start()
                text = "Settings saved. The server restarted on the new port."
            return {"ok": True, "message": text, **sup.settings()}
        return {"ok": False, "message": "Unknown command."}


async def main_async(config_path):
    sup = Supervisor(config_path)
    cfg = sup.config()
    control = cfg.get("control", {})
    token_file = control.get("token_file", "control_token")
    if not os.path.isabs(token_file):
        token_file = os.path.join(sup.base, token_file)
    with open(token_file, encoding="utf-8") as f:
        token = f.read().strip()
    if len(token) < 16:
        raise SystemExit("The control key in " + token_file + " is too short.")
    service = ControlService(sup, token)
    bind = control.get("bind_ip", "0.0.0.0")
    port = int(control.get("port", 9590))
    if sup.want_running:
        await sup.start()
    done = asyncio.get_running_loop().create_future()
    try:  # stop the server too when the control service is told to stop (systemctl stop)
        import signal
        for sig in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(sig, lambda: done.done() or done.set_result(True))
    except (NotImplementedError, AttributeError, ValueError):
        pass  # Windows: no signal handlers in asyncio
    from .server import tls_context
    tls = tls_context({"ssl_cert": control.get("ssl_cert") or cfg.get("server", {}).get("ssl_cert"),
                       "ssl_key": control.get("ssl_key") or cfg.get("server", {}).get("ssl_key")})
    try:
        async with websockets.serve(service.handler, bind, port, max_size=1024 * 1024, ssl=tls):
            log.info("control service listening on %s:%d (%s, server %s)", bind, port,
                     "encrypted, TLS" if tls else "NOT encrypted", "running" if sup.running else "stopped")
            await done
    finally:
        sup.stopping = True
        await sup.stop()


def main():
    ap = argparse.ArgumentParser(description="Manamon 1 server control service")
    ap.add_argument("--config", default="config.toml")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        asyncio.run(main_async(args.config))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
