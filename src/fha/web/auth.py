"""Staff users, passwords and the audit log (SQLite, the same local data/app.db as tickets).

- Roles: ops (Operations executive), supervisor, admin. Checked on the server for every request.
- No default accounts or passwords. The first admin is created from the command line; an admin then creates
  the others with a one-time password that must be changed at first sign-in.
- Passwords: at least 12 characters, not all one kind, hashed with scrypt (werkzeug). 5 failed sign-ins lock
  the account for 15 minutes.
- Audit log: append-only (no update or delete in the code; triggers refuse them in the database too).
  Details hold ids and masked text only, never customer personal data.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path

from werkzeug.security import check_password_hash, generate_password_hash

ROLES = {"ops": "Operations executive", "supervisor": "Supervisor", "admin": "Admin"}
MAX_FAILS, LOCK_MINUTES = 5, 15
# a fixed dummy hash, checked when the user does not exist, so timing does not reveal which usernames exist
_DUMMY = generate_password_hash("not-a-real-password-0000", method="scrypt")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL COLLATE NOCASE, display TEXT NOT NULL,
  email TEXT NOT NULL DEFAULT '', role TEXT NOT NULL, pw_hash TEXT NOT NULL, must_change INTEGER NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1, fails INTEGER NOT NULL DEFAULT 0, locked_until TEXT, created TEXT NOT NULL,
  last_login TEXT);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, who TEXT NOT NULL, role TEXT NOT NULL,
  action TEXT NOT NULL, target TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '', ip TEXT NOT NULL DEFAULT '');
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
"""


class AuthError(Exception):
    pass


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def check_password(pw: str, username: str = "") -> None:
    if len(pw) < 12:
        raise AuthError("password must have at least 12 characters")
    kinds = sum([any(c.islower() for c in pw), any(c.isupper() for c in pw), any(c.isdigit() for c in pw),
                 any(not c.isalnum() for c in pw)])
    if kinds < 2:
        raise AuthError("password must mix at least two of: lower case, upper case, digits, symbols")
    if username and username.lower() in pw.lower():
        raise AuthError("password must not contain the username")


class Users:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path, self._local = path, threading.local()
        self.db.executescript(SCHEMA)
        self.lock = threading.RLock()

    @property
    def db(self) -> sqlite3.Connection:
        """One connection per thread: the web server and the worker run many threads, and a shared connection lets
        one thread's statements land inside another thread's transaction (seen in the load test as staff being
        signed out at random)."""
        con = getattr(self._local, "con", None)
        if con is None:
            con = sqlite3.connect(self._path, isolation_level=None, timeout=10)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA busy_timeout=10000")
            self._local.con = con
        return con

    # --- audit ---------------------------------------------------------------------------------------------
    def audit(self, who: str, role: str, action: str, target: str = "", detail: dict | str = "", ip: str = "") -> None:
        d = json.dumps(detail, ensure_ascii=False) if isinstance(detail, dict) else detail
        with self.lock:
            self.db.execute("INSERT INTO audit(at, who, role, action, target, detail, ip) VALUES(?,?,?,?,?,?,?)",
                            (_now().isoformat(), who, role, action, str(target), d, ip))

    def audit_rows(self, limit: int = 500, action_prefix: str | None = None) -> list[dict]:
        if action_prefix:
            rows = self.db.execute("SELECT * FROM audit WHERE action LIKE ? ORDER BY id DESC LIMIT ?",
                                   (action_prefix + "%", limit))
        else:
            rows = self.db.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    # --- users ---------------------------------------------------------------------------------------------
    def count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def get(self, uid: int) -> dict | None:
        r = self.db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        return dict(r) if r else None

    def by_name(self, username: str) -> dict | None:
        r = self.db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        return dict(r) if r else None

    def all(self) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM users ORDER BY role, username")]

    def with_role(self, *roles: str) -> list[dict]:
        q = "SELECT * FROM users WHERE active=1 AND role IN (%s) ORDER BY username" % ",".join("?" * len(roles))
        return [dict(r) for r in self.db.execute(q, roles)]

    def create(self, username: str, display: str, role: str, password: str, by: str, email: str = "",
               must_change: bool = True) -> dict:
        if role not in ROLES:
            raise AuthError(f"unknown role {role}")
        if not username.isascii() or not username.replace(".", "").replace("_", "").isalnum() or len(username) > 40:
            raise AuthError("username: letters, digits, dot or underscore, at most 40 characters")
        check_password(password, username)
        with self.lock:
            try:
                self.db.execute("INSERT INTO users(username, display, email, role, pw_hash, must_change, created) "
                                "VALUES(?,?,?,?,?,?,?)", (username, display or username, email, role,
                                                          generate_password_hash(password, method="scrypt"),
                                                          int(must_change), _now().isoformat()))
            except sqlite3.IntegrityError:
                raise AuthError("username already exists") from None
        u = self.by_name(username)
        self.audit(by, "admin" if by != "cli" else "cli", "user.create", u["id"],
                   {"username": username, "role": role})
        return u

    def set_role(self, uid: int, role: str, by: str) -> None:
        if role not in ROLES:
            raise AuthError(f"unknown role {role}")
        self._guard_last_admin(uid, new_role=role)
        old = self.get(uid)["role"]
        self.db.execute("UPDATE users SET role=? WHERE id=?", (role, uid))
        self.audit(by, "admin", "user.role", uid, {"from": old, "to": role})

    def set_active(self, uid: int, active: bool, by: str) -> None:
        if not active:
            self._guard_last_admin(uid, deactivate=True)
        self.db.execute("UPDATE users SET active=?, fails=0, locked_until=NULL WHERE id=?", (int(active), uid))
        self.audit(by, "admin", "user.activate" if active else "user.deactivate", uid)

    def reset_password(self, uid: int, password: str, by: str) -> None:
        u = self.get(uid)
        check_password(password, u["username"])
        self.db.execute("UPDATE users SET pw_hash=?, must_change=1, fails=0, locked_until=NULL WHERE id=?",
                        (generate_password_hash(password, method="scrypt"), uid))
        self.audit(by, "admin", "user.reset_password", uid)

    def change_password(self, uid: int, old: str, new: str) -> None:
        u = self.get(uid)
        if not check_password_hash(u["pw_hash"], old):
            raise AuthError("current password is wrong")
        if old == new:
            raise AuthError("choose a new password")
        check_password(new, u["username"])
        self.db.execute("UPDATE users SET pw_hash=?, must_change=0 WHERE id=?",
                        (generate_password_hash(new, method="scrypt"), uid))
        self.audit(u["username"], u["role"], "user.change_password", uid)

    def _guard_last_admin(self, uid: int, new_role: str | None = None, deactivate: bool = False) -> None:
        u = self.get(uid)
        if u and u["role"] == "admin" and (deactivate or new_role != "admin"):
            n = self.db.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1").fetchone()[0]
            if n <= 1:
                raise AuthError("cannot remove the last active admin")

    # --- sign-in -------------------------------------------------------------------------------------------
    def login(self, username: str, password: str, ip: str = "") -> dict:
        """Returns the user or raises AuthError with one message for every failure (no user enumeration)."""
        u = self.by_name(username)
        bad = AuthError("wrong username or password, or the account is locked")
        if not u:
            check_password_hash(_DUMMY, password)
            self.audit(username[:40], "-", "login.fail", "", "no such user", ip)
            raise bad
        now = _now()
        if u["locked_until"] and datetime.fromisoformat(u["locked_until"]) > now:
            self.audit(u["username"], u["role"], "login.locked", u["id"], "", ip)
            raise bad
        if not u["active"] or not check_password_hash(u["pw_hash"], password):
            fails = u["fails"] + 1
            locked = (now + timedelta(minutes=LOCK_MINUTES)).isoformat() if fails >= MAX_FAILS else None
            self.db.execute("UPDATE users SET fails=?, locked_until=? WHERE id=?",
                            (0 if locked else fails, locked, u["id"]))
            self.audit(u["username"], u["role"], "login.fail", u["id"],
                       "inactive" if not u["active"] else ("locked for 15 minutes" if locked else ""), ip)
            raise bad
        self.db.execute("UPDATE users SET fails=0, locked_until=NULL, last_login=? WHERE id=?",
                        (now.isoformat(), u["id"]))
        self.audit(u["username"], u["role"], "login.ok", u["id"], "", ip)
        return self.get(u["id"])
