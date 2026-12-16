"""SQLite storage: accounts, roles, gifts and server settings."""
import sqlite3
import time
from dataclasses import dataclass

# Roles (same levels as PlayPalace's TrustLevel)
BANNED, USER, ADMIN, OWNER = 0, 1, 2, 3
ROLE_NAMES = {BANNED: "banned", USER: "user", ADMIN: "admin", OWNER: "owner"}
ROLE_BY_NAME = {v: k for k, v in ROLE_NAMES.items()}


@dataclass
class User:
    username: str
    password_hash: str
    role: int
    approved: bool
    created_at: int


@dataclass
class Gift:
    id: int
    name: str
    data: str  # base64 of the gift file the game produces
    added_by: str
    created_at: int


class Database:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path)
        self.conn.execute("""CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            role INTEGER NOT NULL DEFAULT 1,
            approved INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL)""")
        self.conn.execute("""CREATE TABLE IF NOT EXISTS gifts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            data TEXT NOT NULL,
            added_by TEXT NOT NULL,
            created_at INTEGER NOT NULL)""")
        self.conn.execute("""CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL)""")
        self.conn.commit()

    # --- users
    def user_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def get_user(self, username: str) -> User | None:
        r = self.conn.execute("SELECT username, password_hash, role, approved, created_at FROM users WHERE username = ?",
                              (username,)).fetchone()
        return User(r[0], r[1], r[2], bool(r[3]), r[4]) if r else None

    def create_user(self, username: str, password_hash: str, role: int, approved: bool) -> None:
        self.conn.execute("INSERT INTO users (username, password_hash, role, approved, created_at) VALUES (?, ?, ?, ?, ?)",
                          (username, password_hash, role, int(approved), int(time.time())))
        self.conn.commit()

    def set_role(self, username: str, role: int) -> bool:
        c = self.conn.execute("UPDATE users SET role = ? WHERE username = ?", (role, username))
        self.conn.commit()
        return c.rowcount > 0

    def set_approved(self, username: str, approved: bool) -> bool:
        c = self.conn.execute("UPDATE users SET approved = ? WHERE username = ?", (int(approved), username))
        self.conn.commit()
        return c.rowcount > 0

    def set_password(self, username: str, password_hash: str) -> bool:
        c = self.conn.execute("UPDATE users SET password_hash = ? WHERE username = ?", (password_hash, username))
        self.conn.commit()
        return c.rowcount > 0

    def delete_user(self, username: str) -> bool:
        c = self.conn.execute("DELETE FROM users WHERE username = ?", (username,))
        self.conn.commit()
        return c.rowcount > 0

    def list_users(self, pending_only: bool = False) -> list[User]:
        q = "SELECT username, password_hash, role, approved, created_at FROM users"
        if pending_only:
            q += " WHERE approved = 0"
        q += " ORDER BY created_at"
        return [User(r[0], r[1], r[2], bool(r[3]), r[4]) for r in self.conn.execute(q)]

    # --- gifts
    def add_gift(self, name: str, data: str, added_by: str) -> int:
        c = self.conn.execute("INSERT INTO gifts (name, data, added_by, created_at) VALUES (?, ?, ?, ?)",
                              (name, data, added_by, int(time.time())))
        self.conn.commit()
        return c.lastrowid

    def remove_gift(self, gift_id: int) -> bool:
        c = self.conn.execute("DELETE FROM gifts WHERE id = ?", (gift_id,))
        self.conn.commit()
        return c.rowcount > 0

    def list_gifts(self) -> list[Gift]:
        return [Gift(*r) for r in self.conn.execute(
            "SELECT id, name, data, added_by, created_at FROM gifts ORDER BY id")]

    # --- settings
    def get_setting(self, key: str, default: str = "") -> str:
        r = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return r[0] if r else default

    def set_setting(self, key: str, value: str) -> None:
        self.conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                          (key, value))
        self.conn.commit()
