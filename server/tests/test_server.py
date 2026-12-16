"""End-to-end test of the Manamon 1 server: python tests/test_server.py (from the server folder)."""
import asyncio
import base64
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import websockets  # noqa: E402

from manamon_server.db import Database  # noqa: E402
from manamon_server.server import ManamonServer  # noqa: E402


class C:
    def __init__(self, ws):
        self.ws = ws

    async def send(self, **msg):
        await self.ws.send(json.dumps(msg))

    async def recv(self, want=None):
        while True:
            m = json.loads(await asyncio.wait_for(self.ws.recv(), 5))
            if want is None or m["type"] == want:
                return m

    async def ask(self, want, **msg):
        await self.send(**msg)
        return await self.recv(want)


async def connect(port):
    ws = await websockets.connect(f"ws://127.0.0.1:{port}")
    c = C(ws)
    welcome = await c.recv("welcome")
    return c, welcome


async def main():
    tmp = tempfile.mkdtemp()
    db = Database(os.path.join(tmp, "t.db"))
    srv = ManamonServer({"name": "Test", "auto_approve_new_accounts": False}, db)
    server = await websockets.serve(srv.handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    ok = True

    def check(cond, text):
        nonlocal ok
        print(("PASS " if cond else "FAIL ") + text)
        ok = ok and cond

    owner, welcome = await connect(port)
    check(welcome["server"] == "Test", "welcome names the server")
    r = await owner.ask("register_result", type="register", username="Owner", password="secret1-long")
    check(r["ok"] and "owner" in r["message"], "first account becomes owner")
    r = await owner.ask("login_result", type="login", username="owner", password="secret1-long")
    check(r["ok"] and r["role"] == "owner", "owner logs in (name not case sensitive)")

    alice, _ = await connect(port)
    r = await alice.ask("register_result", type="register", username="Alice", password="secret2-long")
    check(r["ok"] and not r["approved"], "second account needs approval")
    n = await owner.recv("notice")
    check("Alice" in n["message"], "owner is told about the sign-up")
    await asyncio.sleep(1.05)
    r = await alice.ask("login_result", type="login", username="Alice", password="secret2-long")
    check(not r["ok"] and "approval" in r["message"], "pending account cannot log in")
    r = await owner.ask("result", type="admin", action="pending")
    check(r["users"] == ["Alice"], "owner sees pending list")
    r = await owner.ask("result", type="admin", action="approve", username="alice")
    check(r["ok"], "owner approves")
    await asyncio.sleep(1.05)
    r = await alice.ask("login_result", type="login", username="Alice", password="wrong")
    check(not r["ok"], "wrong password refused")
    await asyncio.sleep(1.05)
    r = await alice.ask("login_result", type="login", username="Alice", password="secret2-long")
    check(r["ok"] and r["role"] == "user", "approved user logs in")
    r = await alice.ask("result", type="admin", action="pending")
    check(not r["ok"], "users cannot use admin actions")

    r = await owner.ask("room_hosted", type="host_room", kind="trade", name="Owner's trade")
    room_id = r["room"]["id"]
    r = await alice.ask("rooms", type="rooms")
    check(len(r["rooms"]) == 1 and r["rooms"][0]["host"] == "Owner", "room is listed")
    r = await alice.ask("join_result", type="join_room", id=room_id)
    check(r["ok"], "alice joins the room")
    p1 = await owner.recv("peer_joined")
    p2 = await alice.recv("peer_joined")
    check(p1["name"] == "Alice" and p2["name"] == "Owner", "both sides learn who joined")
    await owner.send(type="relay", channel=1, data="hello")
    m = await alice.recv("relay")
    check(m["data"] == "hello" and m["channel"] == 1, "game message relayed host -> guest")
    await alice.send(type="relay", channel=0, data="world")
    m = await owner.recv("relay")
    check(m["data"] == "world", "game message relayed guest -> host")
    await alice.send(type="leave_room")
    m = await owner.recv("peer_left")
    check(m["name"] == "Alice", "host is told when the guest leaves")

    gift = base64.b64encode(b"gift bytes").decode()
    r = await owner.ask("result", type="admin", action="add_gift", name="Test gift", data=gift)
    check(r["ok"], "owner adds a gift")
    r = await alice.ask("gifts", type="gifts")
    check(len(r["gifts"]) == 1 and r["gifts"][0]["data"] == gift, "players receive the gift")

    r = await owner.ask("result", type="admin", action="announce", message="Server maintenance soon")
    check(r["ok"], "owner sends an announcement")
    n = await alice.recv("notice")
    check("Server maintenance soon" in n["message"], "players receive the announcement")
    r = await owner.ask("result", type="admin", action="log")
    check(r["ok"] and any("registered Alice" in line for line in r["lines"]), "owner reads the server log")
    r = await owner.ask("result", type="admin", action="restart")
    check(not r["ok"], "restart refused when the server cannot restart itself")

    r = await owner.ask("result", type="admin", action="set_role", username="Alice", role="admin")
    check(r["ok"], "owner makes alice an admin")
    r = await owner.ask("result", type="admin", action="ban", username="Alice")
    check(r["ok"], "owner bans alice")
    k = await alice.recv("kicked")
    check("banned" in k["message"], "banned user is disconnected")
    alice2, _ = await connect(port)
    r = await alice2.ask("login_result", type="login", username="Alice", password="secret2-long")
    check(not r["ok"] and "banned" in r["message"], "banned user cannot log in")

    # short passwords are refused for new accounts
    short, _ = await connect(port)
    r = await short.ask("register_result", type="register", username="Shorty", password="abc12")
    check(not r["ok"] and "10" in r["message"], "passwords under 10 characters are refused")

    # lockout after repeated wrong passwords from one address
    guesser, _ = await connect(port)
    for i in range(5):
        r = await guesser.ask("login_result", type="login", username="Owner", password=f"wrong-{i}-xxxx")
        await asyncio.sleep(1.05)
    r = await guesser.ask("login_result", type="login", username="Owner", password="secret1-long")
    check(not r["ok"] and "Too many" in r["message"], "address locked out after 5 wrong passwords (even the right one is refused)")

    server.close()
    print("ALL PASSED" if ok else "SOME FAILED")
    return ok


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main()) else 1)
