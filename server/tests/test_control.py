"""Test of the control service: python tests/test_control.py (from the server folder)."""
import asyncio, json, os, subprocess, sys, tempfile, time
import websockets

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.dirname(HERE)


async def main():
    d = tempfile.mkdtemp()
    with open(os.path.join(d, "config.toml"), "w") as f:
        f.write('[server]\nname = "Control test"\nmotd = "Hi"\nbind_ip = "127.0.0.1"\nport = 8811\n'
                f'database = "{os.path.join(d, "t.db").replace(chr(92), "/")}"\n\n[control]\nbind_ip = "127.0.0.1"\nport = 8812\n')
    with open(os.path.join(d, "control_token"), "w") as f:
        f.write("k" * 40)
    env = dict(os.environ, PYTHONPATH=SERVER)
    proc = subprocess.Popen([sys.executable, "-m", "manamon_server.control", "--config", os.path.join(d, "config.toml")],
                            cwd=d, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ok = True

    def check(cond, text):
        nonlocal ok
        print(("PASS " if cond else "FAIL ") + text)
        ok = ok and cond

    async def game_up(port=8811):
        try:
            async with websockets.connect(f"ws://127.0.0.1:{port}", open_timeout=3) as g:
                return json.loads(await asyncio.wait_for(g.recv(), 3)).get("server")
        except Exception:
            return None

    try:
        await asyncio.sleep(3)
        async with websockets.connect("ws://127.0.0.1:8812") as ws:
            await ws.recv()
            await ws.send(json.dumps({"type": "status"}))
            try:
                await asyncio.wait_for(ws.recv(), 2)
                check(False, "commands are ignored before the key")
            except asyncio.TimeoutError:
                check(True, "commands are ignored before the key")
        async with websockets.connect("ws://127.0.0.1:8812") as ws:
            await ws.recv()
            async def ask(**m):
                await ws.send(json.dumps(m))
                return json.loads(await asyncio.wait_for(ws.recv(), 20))
            r = await ask(type="auth", token="wrong")
            check(not r["ok"], "wrong key refused")
            r = await ask(type="auth", token="k" * 40)
            check(r["ok"], "right key accepted")
            r = await ask(type="status")
            check(r["running"], "server runs at start")
            if not r["running"]:
                lg = await ask(type="log")
                print("   status:", r, " log:", lg["lines"][-8:])
            await asyncio.sleep(1.5)
            check(await game_up() == "Control test", "game server answers")
            r = await ask(type="stop")
            check(r["ok"] and not r["running"], "stop: " + r["message"])
            await asyncio.sleep(1)
            check(await game_up() is None, "game server is down after stop")
            r = await ask(type="start")
            check(r["running"], "start: " + r["message"])
            await asyncio.sleep(1.5)
            check(await game_up() == "Control test", "game server answers after start")
            r = await ask(type="set_settings", name="Renamed", motd="New", port=8813, approval=True, signups=False)
            check(r["ok"] and r["port"] == 8813, "settings: " + r["message"])
            await asyncio.sleep(1.5)
            check(await game_up(8813) == "Renamed", "server moved to the new port with the new name")
            r = await ask(type="get_settings")
            check(r["approval"] and not r["signups"], "approval and sign-ups saved")
            r = await ask(type="log")
            check(any("server started" in l for l in r["lines"]), "log has the server's lines")
            r = await ask(type="stop")
            await asyncio.sleep(1)
        # the stopped state survives a restart of the control service
        proc.terminate(); proc.wait(10)
        proc = subprocess.Popen([sys.executable, "-m", "manamon_server.control", "--config", os.path.join(d, "config.toml")],
                                cwd=d, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        await asyncio.sleep(3)
        async with websockets.connect("ws://127.0.0.1:8812") as ws:
            await ws.recv()
            await ws.send(json.dumps({"type": "auth", "token": "k" * 40})); await ws.recv()
            await ws.send(json.dumps({"type": "status"}))
            r = json.loads(await ws.recv())
            check(not r["running"], "a stopped server stays stopped after the control service restarts (reboot)")
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except Exception:
            pass
    print("ALL PASSED" if ok else "SOME FAILED")
    return ok


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main()) else 1)
