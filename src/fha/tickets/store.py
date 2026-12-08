"""Ticket store (SQLite in DATA_DIR, never committed).

- One ticket per Telegram update. `update_id` is UNIQUE and the polling offset is saved in the same
  transaction as the new tickets, so a message is never lost (offset only moves after the insert commits)
  and never turned into two tickets (a repeated update is ignored).
- The customer's own words are personal data: stored encrypted (Fernet, VAULT_KEY); a masked copy is kept for
  anything that might reach a model or a log.
- Every change to a ticket is written to `ticket_log` with who, when, what (the audit trail for approvals).
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from cryptography.fernet import Fernet

STATUSES = ("New", "Pending review", "Manual reply needed", "Approved", "Sending", "Sent", "Rejected", "Closed")
# allowed moves; anything else is refused
MOVES = {
    "New": {"Pending review", "Manual reply needed", "Closed"},
    "Pending review": {"Approved", "Rejected", "Manual reply needed", "Closed"},
    "Manual reply needed": {"Approved", "Rejected", "Closed"},
    "Approved": {"Sending", "Manual reply needed"},  # back to a person if the chat link changed
    "Sending": {"Sent", "Approved"},          # back to Approved only after a failed send that surely did not go
    "Sent": {"Closed"},
    "Rejected": {"Closed"},
    "Closed": set(),
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_links (
  chat_id TEXT PRIMARY KEY, party_id TEXT NOT NULL, linked_by TEXT NOT NULL, linked_at TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS tickets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  update_id INTEGER UNIQUE, chat_id TEXT NOT NULL, message_id INTEGER, received_at TEXT NOT NULL,
  text_enc BLOB NOT NULL, text_masked TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'New', intent TEXT, jobs TEXT, party_id TEXT, language TEXT,
  reason TEXT, staff_notes TEXT, draft TEXT, sources TEXT, has_details INTEGER DEFAULT 0,
  assigned_to TEXT, final_text TEXT, edited INTEGER DEFAULT 0, diff TEXT,
  decided_by TEXT, decided_at TEXT, reject_reason TEXT,
  sent_at TEXT, sent_message_id INTEGER, created TEXT NOT NULL, updated TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS tickets_status ON tickets(status);
CREATE TABLE IF NOT EXISTS ticket_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id INTEGER NOT NULL, at TEXT NOT NULL, who TEXT NOT NULL,
  action TEXT NOT NULL, detail TEXT);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS leases (name TEXT PRIMARY KEY, holder TEXT NOT NULL, until TEXT NOT NULL);
"""


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class TicketStore:
    def __init__(self, path: Path, key: str):
        if not key:
            raise RuntimeError("VAULT_KEY is missing")
        self._f = Fernet(key.encode())
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path, self._local = path, threading.local()
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        cols = {r["name"] for r in self.db.execute("PRAGMA table_info(tickets)")}
        for col in ("pending_since TEXT", "reminded_at TEXT"):  # added in step 9; older databases get them here
            if col.split()[0] not in cols:
                self.db.execute(f"ALTER TABLE tickets ADD COLUMN {col}")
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

    # --- chat links (admin) ---------------------------------------------------------------------------
    def link_chat(self, chat_id: str, party_id: str, by: str) -> None:
        with self.lock:
            self.db.execute("INSERT INTO chat_links(chat_id, party_id, linked_by, linked_at, active) "
                            "VALUES(?,?,?,?,1) ON CONFLICT(chat_id) DO UPDATE SET party_id=excluded.party_id, "
                            "linked_by=excluded.linked_by, linked_at=excluded.linked_at, active=1",
                            (str(chat_id), party_id, by, now()))

    def unlink_chat(self, chat_id: str, by: str) -> None:
        with self.lock:
            self.db.execute("UPDATE chat_links SET active=0, linked_by=?, linked_at=? WHERE chat_id=?",
                            (by, now(), str(chat_id)))

    def party_of(self, chat_id) -> str | None:
        r = self.db.execute("SELECT party_id FROM chat_links WHERE chat_id=? AND active=1", (str(chat_id),)).fetchone()
        return r["party_id"] if r else None

    # --- intake -----------------------------------------------------------------------------------------
    def offset(self) -> int:
        r = self.db.execute("SELECT value FROM kv WHERE key='tg_offset'").fetchone()
        return int(r["value"]) if r else 0

    def add_updates(self, rows: list[dict], mask) -> list[int]:
        """rows: {update_id, chat_id, message_id, date, text}. Inserts tickets and moves the offset in one
        transaction. Returns ids of new tickets (repeats are ignored)."""
        new: list[int] = []
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                top = self.offset()
                for r in rows:
                    top = max(top, r["update_id"] + 1)
                    if self.db.execute("SELECT 1 FROM tickets WHERE update_id=?", (r["update_id"],)).fetchone():
                        continue  # already have it (repeat after a crash before the offset was saved)
                    t = now()
                    cur = self.db.execute(
                        "INSERT OR IGNORE INTO tickets(update_id, chat_id, message_id, received_at, text_enc, "
                        "text_masked, status, created, updated) VALUES(?,?,?,?,?,?, 'New', ?, ?)",
                        (r["update_id"], str(r["chat_id"]), r.get("message_id"), r.get("date") or t,
                         self._f.encrypt((r.get("text") or "").encode()), mask(r.get("text") or ""), t, t))
                    if cur.rowcount:
                        new.append(cur.lastrowid)
                        self._log(cur.lastrowid, "telegram", "received", "")
                    top = max(top, r["update_id"] + 1)
                self.db.execute("INSERT INTO kv(key, value) VALUES('tg_offset', ?) "
                                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(top),))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return new

    # --- reading ---------------------------------------------------------------------------------------
    def get(self, tid: int) -> dict | None:
        r = self.db.execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone()
        return self._row(r) if r else None

    def text_of(self, tid: int) -> str:
        """The customer's own words, for staff screens only (after the role check)."""
        r = self.db.execute("SELECT text_enc FROM tickets WHERE id=?", (tid,)).fetchone()
        return self._f.decrypt(r["text_enc"]).decode() if r else ""

    def list(self, statuses: tuple[str, ...] | None = None) -> list[dict]:
        if statuses:
            q = "SELECT * FROM tickets WHERE status IN (%s) ORDER BY id" % ",".join("?" * len(statuses))
            rows = self.db.execute(q, statuses).fetchall()
        else:
            rows = self.db.execute("SELECT * FROM tickets ORDER BY id").fetchall()
        return [self._row(r) for r in rows]

    def log(self, tid: int) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM ticket_log WHERE ticket_id=? ORDER BY id", (tid,))]

    @staticmethod
    def _row(r: sqlite3.Row) -> dict:
        d = dict(r)
        d.pop("text_enc", None)
        for k in ("jobs", "sources"):
            d[k] = json.loads(d[k]) if d.get(k) else []
        return d

    # --- changes ---------------------------------------------------------------------------------------
    def update(self, tid: int, who: str, action: str, detail: str = "", status: str | None = None,
               expect: tuple[str, ...] | None = None, **fields) -> dict:
        """Change a ticket under a status check (compare-and-set), and log it. Raises ValueError if the ticket
        is not in an expected status or the move is not allowed."""
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                r = self.db.execute("SELECT status FROM tickets WHERE id=?", (tid,)).fetchone()
                if not r:
                    raise ValueError(f"ticket {tid} not found")
                cur = r["status"]
                if expect and cur not in expect:
                    raise ValueError(f"ticket {tid} is {cur}, expected {' / '.join(expect)}")
                if status and status != cur and status not in MOVES[cur]:
                    raise ValueError(f"ticket {tid}: {cur} -> {status} is not allowed")
                for k in ("jobs", "sources"):
                    if k in fields and not isinstance(fields[k], str):
                        fields[k] = json.dumps(fields[k], ensure_ascii=False)
                if status:
                    fields["status"] = status
                    if status in ("Pending review", "Manual reply needed") and status != cur:
                        fields.setdefault("pending_since", now())   # the review clock starts (again)
                        fields.setdefault("reminded_at", None)
                fields["updated"] = now()
                sets = ", ".join(f"{k}=?" for k in fields)
                self.db.execute(f"UPDATE tickets SET {sets} WHERE id=?", (*fields.values(), tid))
                self._log(tid, who, action, detail)
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return self.get(tid)

    def claim_reminder(self, tid: int, at: str) -> bool:
        """Mark a ticket reminded, only if it was not already. True if this caller won (one reminder per ticket,
        also across restarts and several workers)."""
        with self.lock:
            cur = self.db.execute("UPDATE tickets SET reminded_at=? WHERE id=? AND reminded_at IS NULL "
                                  "AND status IN ('Pending review', 'Manual reply needed')", (at, tid))
        return cur.rowcount == 1

    def release_reminder(self, tid: int) -> None:
        with self.lock:
            self.db.execute("UPDATE tickets SET reminded_at=NULL WHERE id=?", (tid,))

    def lease(self, name: str, holder: str, seconds: int) -> bool:
        """A lock in the database so only one worker polls Telegram and sends (two would race). Expires if the
        holder dies; the holder renews it every round."""
        from datetime import datetime, timedelta

        t = datetime.now()
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                r = self.db.execute("SELECT holder, until FROM leases WHERE name=?", (name,)).fetchone()
                ok = r is None or r["holder"] == holder or datetime.fromisoformat(r["until"]) < t
                if ok:
                    self.db.execute("INSERT INTO leases(name, holder, until) VALUES(?,?,?) ON CONFLICT(name) DO "
                                    "UPDATE SET holder=excluded.holder, until=excluded.until",
                                    (name, holder, (t + timedelta(seconds=seconds)).isoformat()))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return ok

    def release_lease(self, name: str, holder: str) -> None:
        with self.lock:
            self.db.execute("DELETE FROM leases WHERE name=? AND holder=?", (name, holder))

    def opened(self, tid: int, who: str) -> None:
        """First time a reviewer opens a waiting ticket: the start of the review, for measured time saved."""
        with self.lock:
            t = self.db.execute("SELECT status FROM tickets WHERE id=?", (tid,)).fetchone()
            if not t or t["status"] not in ("Pending review", "Manual reply needed"):
                return
            if self.db.execute("SELECT 1 FROM ticket_log WHERE ticket_id=? AND who=? AND action='opened'",
                               (tid, who)).fetchone():
                return
            self._log(tid, who, "opened", "")

    def _log(self, tid: int, who: str, action: str, detail: str) -> None:
        self.db.execute("INSERT INTO ticket_log(ticket_id, at, who, action, detail) VALUES(?,?,?,?,?)",
                        (tid, now(), who, action, detail))
