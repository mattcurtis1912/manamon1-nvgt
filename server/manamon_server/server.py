"""Manamon 1 community server.

Adapted from the PlayPalace v11 server (MIT License, Copyright (c) 2026 RoryMichie): Argon2
password hashing, owner/admin/user/banned roles, self sign-up with optional manual approval.

Protocol: JSON text messages over a WebSocket. Every message has a "type". See PROTOCOL.md.
"""
import asyncio
import base64
import collections
import json
import logging
import os
import re
import secrets
import ssl
import time
from dataclasses import dataclass, field

import websockets
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from .db import ADMIN, BANNED, OWNER, ROLE_BY_NAME, ROLE_NAMES, USER, Database

PROTOCOL_VERSION = 1
log = logging.getLogger("manamon1")
USERNAME_RE = re.compile(r"^[A-Za-z0-9 _.-]{3,24}$")
MIN_PASSWORD = 10
FAIL_WINDOW = 600          # seconds
IP_FAIL_LIMIT = 5          # wrong passwords from one address within the window -> locked out
USER_FAIL_LIMIT = 10       # wrong passwords for one account within the window -> locked out
SIGNUPS_PER_IP_HOUR = 3


@dataclass(eq=False)
class Client:
    ws: object
    address: str
    username: str | None = None
    role: int = USER
    room: "Room | None" = None
    last_login_attempt: float = 0.0

    async def send(self, msg: dict) -> None:
        try:
            await self.ws.send(json.dumps(msg))
        except websockets.exceptions.ConnectionClosed:
            pass


@dataclass(eq=False)
class Room:
    id: str
    kind: str          # "battle" or "trade"
    name: str
    host: Client
    guest: Client | None = None
    created_at: float = field(default_factory=time.time)

    def other(self, c: Client) -> Client | None:
        return self.guest if c is self.host else self.host


class _RecentLog(logging.Handler):
    """Keeps the last log lines in memory, so admins can read them from anywhere."""

    def __init__(self, size=300):
        super().__init__()
        self.lines = collections.deque(maxlen=size)
        self.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))

    def emit(self, record):
        try:
            self.lines.append(self.format(record))
        except Exception:
            pass


class ManamonServer:
    def __init__(self, config: dict, db: Database):
        self.config = config
        self.db = db
        self.recent_log = _RecentLog()
        log.addHandler(self.recent_log)
        log.setLevel(logging.INFO)
        self.hasher = PasswordHasher()
        self.dummy_hash = self.hasher.hash(secrets.token_hex(16))  # equal timing for unknown names
        self.fail_ip = collections.defaultdict(list)
        self.fail_user = collections.defaultdict(list)
        self.signups_ip = collections.defaultdict(list)
        self.clients: set[Client] = set()
        self.rooms: dict[str, Room] = {}

    # ------------------------------------------------------------------ settings
    def auto_approve(self) -> bool:
        v = self.db.get_setting("auto_approve", "")
        if v == "":
            return bool(self.config.get("auto_approve_new_accounts", True))
        return v == "1"

    def registration_open(self) -> bool:
        v = self.db.get_setting("registration_open", "")
        if v == "":
            return bool(self.config.get("allow_registration", True))
        return v == "1"

    def server_name(self) -> str:
        return self.db.get_setting("name", "") or self.config.get("name", "Manamon 1 server")

    def server_motd(self) -> str:
        v = self.db.get_setting("motd", None)
        return v if v is not None else self.config.get("motd", "")

    # ------------------------------------------------------------------ connection
    async def handler(self, ws) -> None:
        client = Client(ws, str(ws.remote_address[0]) if ws.remote_address else "?")
        self.clients.add(client)
        await client.send({"type": "welcome", "server": self.server_name(),
                           "motd": self.server_motd(), "protocol": PROTOCOL_VERSION,
                           "registration_open": self.registration_open()})
        try:
            async for raw in ws:
                if not isinstance(raw, str) or len(raw) > 4 * 1024 * 1024:
                    continue
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                try:
                    await self.dispatch(client, msg)
                except Exception:
                    log.exception("error handling %s from %s", msg.get("type"), client.username or client.address)
                    await client.send({"type": "error", "message": "The server could not handle that request."})
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            await self.leave_room(client)
            self.clients.discard(client)
            if client.username:
                log.info("%s disconnected", client.username)

    async def dispatch(self, c: Client, msg: dict) -> None:
        t = msg.get("type")
        if t == "ping":
            await c.send({"type": "pong"})
            return
        if t == "register":
            await self.on_register(c, msg)
            return
        if t == "login":
            await self.on_login(c, msg)
            return
        if not c.username:
            await c.send({"type": "error", "message": "Please log in first."})
            return
        handler = {
            "rooms": self.on_rooms,
            "host_room": self.on_host_room,
            "join_room": self.on_join_room,
            "leave_room": self.on_leave_room,
            "relay": self.on_relay,
            "gifts": self.on_gifts,
            "who": self.on_who,
            "admin": self.on_admin,
            "change_password": self.on_change_password,
        }.get(t)
        if handler:
            await handler(c, msg)
        else:
            await c.send({"type": "error", "message": "Unknown request."})

    # ------------------------------------------------------------------ accounts
    async def on_register(self, c: Client, msg: dict) -> None:
        username = str(msg.get("username", "")).strip()
        password = str(msg.get("password", ""))
        if not self.registration_open() and self.db.user_count() > 0:
            await c.send({"type": "register_result", "ok": False, "message": "This server is not accepting new accounts."})
            return
        if not USERNAME_RE.match(username):
            await c.send({"type": "register_result", "ok": False,
                          "message": "Names must be 3 to 24 letters, numbers, spaces, dots, dashes or underscores."})
            return
        if len(password) < MIN_PASSWORD or len(password) > 128:
            await c.send({"type": "register_result", "ok": False, "message": f"Passwords must be {MIN_PASSWORD} to 128 characters."})
            return
        now = time.time()
        recent = [t for t in self.signups_ip[c.address] if now - t < 3600]
        self.signups_ip[c.address] = recent
        if len(recent) >= SIGNUPS_PER_IP_HOUR and self.db.user_count() > 0:
            await c.send({"type": "register_result", "ok": False, "message": "Too many new accounts from your address. Please try again later."})
            return
        if self.db.get_user(username):
            await c.send({"type": "register_result", "ok": False, "message": "That name is already taken."})
            return
        first = self.db.user_count() == 0
        self.signups_ip[c.address].append(time.time())
        role = OWNER if first else USER
        approved = first or self.auto_approve()
        self.db.create_user(username, self.hasher.hash(password), role, approved)
        log.info("registered %s (%s, approved=%s)", username, ROLE_NAMES[role], approved)
        if first:
            text = "Account created. You are the first account, so you are the owner of this server."
        elif approved:
            text = "Account created. You can log in now."
        else:
            text = "Account created. An owner or admin needs to approve it before you can log in."
            await self.notify_admins(f"{username} has signed up and is waiting for approval.")
        await c.send({"type": "register_result", "ok": True, "approved": approved, "message": text})

    async def on_login(self, c: Client, msg: dict) -> None:
        now = time.time()
        if now - c.last_login_attempt < 1.0:
            await c.send({"type": "login_result", "ok": False, "message": "Please wait a moment and try again."})
            return
        c.last_login_attempt = now
        username = str(msg.get("username", "")).strip()
        password = str(msg.get("password", ""))
        key = username.lower()
        self.fail_ip[c.address] = [t for t in self.fail_ip[c.address] if now - t < FAIL_WINDOW]
        self.fail_user[key] = [t for t in self.fail_user[key] if now - t < FAIL_WINDOW]
        if len(self.fail_ip[c.address]) >= IP_FAIL_LIMIT or len(self.fail_user[key]) >= USER_FAIL_LIMIT:
            await c.send({"type": "login_result", "ok": False,
                          "message": "Too many wrong passwords. Please wait 10 minutes and try again."})
            return
        user = self.db.get_user(username)
        ok = False
        try:
            ok = self.hasher.verify(user.password_hash if user else self.dummy_hash, password) and user is not None
        except (VerifyMismatchError, InvalidHashError):
            ok = False
        if not ok:
            self.fail_ip[c.address].append(now)
            self.fail_user[key].append(now)
            if len(self.fail_user[key]) == USER_FAIL_LIMIT:
                log.warning("account %s locked for 10 minutes after repeated wrong passwords", username)
            await c.send({"type": "login_result", "ok": False, "message": "Wrong name or password."})
            return
        self.fail_ip.pop(c.address, None)
        self.fail_user.pop(key, None)
        if user.role == BANNED:
            await c.send({"type": "login_result", "ok": False, "message": "This account is banned from this server."})
            return
        if not user.approved:
            await c.send({"type": "login_result", "ok": False, "message": "Your account is waiting for approval by an owner or admin."})
            return
        for other in list(self.clients):
            if other is not c and other.username and other.username.lower() == user.username.lower():
                await other.send({"type": "kicked", "message": "You logged in from somewhere else."})
                await other.ws.close()
        c.username = user.username
        c.role = user.role
        log.info("%s logged in from %s", c.username, c.address)
        extra = {}
        if c.role >= ADMIN:
            extra["pending"] = len(self.db.list_users(pending_only=True))
        await c.send({"type": "login_result", "ok": True, "username": c.username, "role": ROLE_NAMES[c.role],
                      "message": f"Logged in as {c.username}.", **extra})

    async def on_change_password(self, c: Client, msg: dict) -> None:
        old, new = str(msg.get("old", "")), str(msg.get("new", ""))
        user = self.db.get_user(c.username)
        try:
            self.hasher.verify(user.password_hash, old)
        except (VerifyMismatchError, InvalidHashError):
            await c.send({"type": "result", "ok": False, "message": "Your current password is wrong."})
            return
        if len(new) < MIN_PASSWORD or len(new) > 128:
            await c.send({"type": "result", "ok": False, "message": f"Passwords must be {MIN_PASSWORD} to 128 characters."})
            return
        self.db.set_password(c.username, self.hasher.hash(new))
        await c.send({"type": "result", "ok": True, "message": "Password changed."})

    async def notify_admins(self, text: str) -> None:
        for other in self.clients:
            if other.username and other.role >= ADMIN:
                await other.send({"type": "notice", "message": text})

    async def on_who(self, c: Client, msg: dict) -> None:
        names = sorted(o.username for o in self.clients if o.username)
        await c.send({"type": "who", "users": names})

    # ------------------------------------------------------------------ rooms (battles and trades)
    def room_info(self, r: Room) -> dict:
        return {"id": r.id, "kind": r.kind, "name": r.name, "host": r.host.username, "full": r.guest is not None}

    async def on_rooms(self, c: Client, msg: dict) -> None:
        kind = msg.get("kind")
        rooms = [self.room_info(r) for r in self.rooms.values() if (not kind or r.kind == kind)]
        await c.send({"type": "rooms", "rooms": rooms})

    async def on_host_room(self, c: Client, msg: dict) -> None:
        await self.leave_room(c)
        kind = msg.get("kind") if msg.get("kind") in ("battle", "trade", "coop") else "battle"
        name = str(msg.get("name", "")).strip()[:60] or f"{c.username}'s {kind}"
        room = Room(secrets.token_hex(4), kind, name, c)
        self.rooms[room.id] = room
        c.room = room
        await c.send({"type": "room_hosted", "room": self.room_info(room)})

    async def on_join_room(self, c: Client, msg: dict) -> None:
        room = self.rooms.get(str(msg.get("id", "")))
        if room is None:
            await c.send({"type": "join_result", "ok": False, "message": "That room no longer exists."})
            return
        if room.guest is not None or room.host is c:
            await c.send({"type": "join_result", "ok": False, "message": "That room is full."})
            return
        await self.leave_room(c)
        room.guest = c
        c.room = room
        await c.send({"type": "join_result", "ok": True, "room": self.room_info(room)})
        await room.host.send({"type": "peer_joined", "name": c.username})
        await c.send({"type": "peer_joined", "name": room.host.username})

    async def on_leave_room(self, c: Client, msg: dict) -> None:
        await self.leave_room(c)

    async def leave_room(self, c: Client) -> None:
        room = c.room
        if room is None:
            return
        c.room = None
        other = room.other(c)
        if c is room.host:
            self.rooms.pop(room.id, None)
            if other:
                other.room = None
                await other.send({"type": "peer_left", "name": c.username})
        else:
            room.guest = None
            await room.host.send({"type": "peer_left", "name": c.username})

    async def on_relay(self, c: Client, msg: dict) -> None:
        """Passes a game message (the game's own battle/trade protocol) to the other player."""
        room = c.room
        other = room.other(c) if room else None
        if other is None:
            return
        await other.send({"type": "relay", "channel": int(msg.get("channel", 0)), "data": str(msg.get("data", ""))})

    # ------------------------------------------------------------------ gifts
    async def on_gifts(self, c: Client, msg: dict) -> None:
        gifts = [{"id": g.id, "name": g.name, "data": g.data} for g in self.db.list_gifts()]
        await c.send({"type": "gifts", "gifts": gifts})

    # ------------------------------------------------------------------ administration
    async def on_admin(self, c: Client, msg: dict) -> None:
        if c.role < ADMIN:
            await c.send({"type": "result", "ok": False, "message": "Only owners and admins can do that."})
            return
        action = msg.get("action")
        target = str(msg.get("username", "")).strip()

        async def reply(ok, text, **kw):
            await c.send({"type": "result", "ok": ok, "message": text, **kw})

        if action == "pending":
            await reply(True, "", users=[u.username for u in self.db.list_users(pending_only=True)])
            return
        if action == "users":
            await reply(True, "", users=[{"username": u.username, "role": ROLE_NAMES[u.role], "approved": u.approved}
                                         for u in self.db.list_users()])
            return
        if action in ("approve", "deny", "ban", "unban", "set_role", "kick", "reset_password"):
            user = self.db.get_user(target)
            if not user:
                await reply(False, "There is no account with that name.")
                return
            if user.role >= c.role and c.role != OWNER and action != "approve":
                await reply(False, "You cannot change an account with the same or a higher role.")
                return
            if action == "approve":
                self.db.set_approved(target, True)
                await reply(True, f"{user.username} is approved.")
            elif action == "deny":
                if user.approved:
                    await reply(False, f"{user.username} is already approved.")
                    return
                self.db.delete_user(target)
                await reply(True, f"{user.username}'s sign-up was removed.")
            elif action == "ban":
                self.db.set_role(target, BANNED)
                await self.disconnect_user(target, "You have been banned from this server.")
                await reply(True, f"{user.username} is banned.")
            elif action == "unban":
                self.db.set_role(target, USER)
                await reply(True, f"{user.username} is no longer banned.")
            elif action == "kick":
                await self.disconnect_user(target, "You were disconnected by an admin.")
                await reply(True, f"{user.username} was disconnected.")
            elif action == "reset_password":
                new = str(msg.get("password", ""))
                if len(new) < MIN_PASSWORD:
                    await reply(False, f"Passwords must be at least {MIN_PASSWORD} characters.")
                    return
                self.db.set_password(target, self.hasher.hash(new))
                await reply(True, f"{user.username}'s password was changed.")
            elif action == "set_role":
                role = ROLE_BY_NAME.get(str(msg.get("role", "")))
                if role is None or role == BANNED:
                    await reply(False, "Roles are owner, admin or user.")
                    return
                if role >= OWNER and c.role != OWNER:
                    await reply(False, "Only an owner can make another owner.")
                    return
                self.db.set_role(target, role)
                await reply(True, f"{user.username} is now {ROLE_NAMES[role]}.")
            return
        if action == "set_auto_approve":
            if c.role != OWNER:
                await reply(False, "Only an owner can change this.")
                return
            on = bool(msg.get("value"))
            self.db.set_setting("auto_approve", "1" if on else "0")
            await reply(True, "New accounts are approved automatically." if on else "New accounts now need approval.")
            return
        if action == "set_registration":
            if c.role != OWNER:
                await reply(False, "Only an owner can change this.")
                return
            on = bool(msg.get("value"))
            self.db.set_setting("registration_open", "1" if on else "0")
            await reply(True, "Sign-ups are open." if on else "Sign-ups are closed.")
            return
        if action == "settings":
            await reply(True, "", auto_approve=self.auto_approve(), registration_open=self.registration_open(),
                        name=self.server_name(), motd=self.server_motd(),
                        online=len([o for o in self.clients if o.username]))
            return
        if action == "log":
            await reply(True, "", lines=list(self.recent_log.lines)[-200:])
            return
        if action == "announce":
            text = str(msg.get("message", "")).strip()[:500]
            if not text:
                await reply(False, "Type a message to send.")
                return
            sent = 0
            for other in list(self.clients):
                if other.username:
                    await other.send({"type": "notice", "message": f"Announcement from {c.username}: {text}"})
                    sent += 1
            log.info("announcement from %s: %s", c.username, text)
            await reply(True, f"Message sent to {sent} players.")
            return
        if action == "restart":
            if c.role != OWNER:
                await reply(False, "Only an owner can restart the server.")
                return
            if not self.config.get("allow_restart"):
                await reply(False, "This server cannot restart itself. If it runs in the Manamon Server Manager, use Stop and Start there.")
                return
            log.info("restart requested by %s", c.username)
            for other in list(self.clients):
                if other.username and other is not c:
                    await other.send({"type": "notice", "message": "The server is restarting. Please sign in again in a moment."})
            await reply(True, "The server is restarting. Connect again in a few seconds.")
            asyncio.get_running_loop().call_later(0.5, os._exit, 3)
            return
        if action == "set_info":
            if c.role != OWNER:
                await reply(False, "Only an owner can change this.")
                return
            name = str(msg.get("name", "")).strip()[:80]
            motd = str(msg.get("motd", "")).strip()[:500]
            if not name:
                await reply(False, "The server needs a name.")
                return
            self.db.set_setting("name", name)
            self.db.set_setting("motd", motd)
            await reply(True, "Server name and welcome message saved.")
            return
        if action == "add_gift":
            name = str(msg.get("name", "")).strip()[:80]
            data = str(msg.get("data", ""))
            try:
                base64.b64decode(data, validate=True)
            except Exception:
                await reply(False, "The gift data is not valid.")
                return
            if not name or not data:
                await reply(False, "A gift needs a name and data.")
                return
            gid = self.db.add_gift(name, data, c.username)
            await reply(True, f"Gift {name} added.", id=gid)
            return
        if action == "remove_gift":
            ok = self.db.remove_gift(int(msg.get("id", -1)))
            await reply(ok, "Gift removed." if ok else "There is no gift with that number.")
            return
        await reply(False, "Unknown admin action.")

    async def disconnect_user(self, username: str, text: str) -> None:
        for other in list(self.clients):
            if other.username and other.username.lower() == username.lower():
                await other.send({"type": "kicked", "message": text})
                await other.ws.close()


def tls_context(config: dict):
    """TLS (wss://) when the config names a certificate and key (ssl_cert, ssl_key)."""
    cert, key = config.get("ssl_cert"), config.get("ssl_key")
    if not cert or not key:
        return None
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)
    return ctx


async def run(config: dict, db: Database) -> None:
    srv = ManamonServer(config, db)
    host = config.get("bind_ip", "0.0.0.0")
    port = int(config.get("port", 8765))
    async with websockets.serve(srv.handler, host, port, max_size=4 * 1024 * 1024, ping_interval=20, ping_timeout=40,
                                ssl=tls_context(config)):
        log.info("Manamon 1 server '%s' listening on %s:%d (%s)", config.get("name", ""), host, port,
                 "encrypted, TLS" if config.get("ssl_cert") else "NOT encrypted")
        await asyncio.Future()
