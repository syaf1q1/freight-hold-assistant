"""Token vault: personal data value <-> stable token such as [PERSON_7].

- The same value always gets the same token (lookup by keyed HMAC of the normalised value), so the
  model can still see that two mentions are the same person without seeing who it is.
- Values are encrypted at rest (Fernet, key from VAULT_KEY). The vault file lives in DATA_DIR,
  which is never committed.
- Only `reveal()` turns tokens back into values. It is called by the staff web app after the
  role check, never on the path to a model.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import sqlite3
import threading
from pathlib import Path

from cryptography.fernet import Fernet

KINDS = ("PARTY", "PERSON", "NRIC", "PASSPORT", "PHONE", "EMAIL", "ADDRESS", "REGNO", "CHAT", "ACCOUNT", "VEHICLE")
TOKEN_RE = re.compile(r"\[(%s)_(\d+)\]" % "|".join(KINDS))


def new_key() -> str:
    return Fernet.generate_key().decode()


def _normalise(kind: str, value: str) -> str:
    v = re.sub(r"\s+", " ", value).strip().lower()
    if kind in ("PHONE", "NRIC", "REGNO", "CHAT", "ACCOUNT", "PASSPORT"):
        v = re.sub(r"[^0-9a-z]", "", v)
        if kind == "PHONE" and v.startswith("60"):
            v = v[1:]  # +60 12-345 6789 and 012-345 6789 are the same number
    return v


class Vault:
    def __init__(self, path: Path, key: str):
        if not key:
            raise RuntimeError("VAULT_KEY is missing. Create one with: python -m fha newkey")
        self._fernet = Fernet(key.encode())
        self._mac_key = hashlib.sha256(b"fha-vault-index" + key.encode()).digest()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock, self._db:
            self._db.execute("""CREATE TABLE IF NOT EXISTS tokens (
                token TEXT PRIMARY KEY, kind TEXT NOT NULL, num INTEGER NOT NULL,
                lookup TEXT UNIQUE NOT NULL, value_enc BLOB NOT NULL,
                created TEXT DEFAULT CURRENT_TIMESTAMP)""")

    def token_for(self, kind: str, value: str) -> str:
        if kind not in KINDS:
            raise ValueError(f"unknown kind {kind}")
        lookup = hmac.new(self._mac_key, f"{kind}:{_normalise(kind, value)}".encode(), "sha256").hexdigest()
        with self._lock, self._db:
            row = self._db.execute("SELECT token FROM tokens WHERE lookup=?", (lookup,)).fetchone()
            if row:
                return row[0]
            num = self._db.execute("SELECT COALESCE(MAX(num),0)+1 FROM tokens WHERE kind=?", (kind,)).fetchone()[0]
            token = f"[{kind}_{num}]"
            self._db.execute("INSERT INTO tokens(token, kind, num, lookup, value_enc) VALUES (?,?,?,?,?)",
                             (token, kind, num, lookup, self._fernet.encrypt(value.strip().encode())))
            return token

    def value_of(self, token: str) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT value_enc FROM tokens WHERE token=?", (token,)).fetchone()
        return self._fernet.decrypt(row[0]).decode() if row else None

    def reveal(self, text: str, kinds: set[str] | None = None) -> str:
        """Replace tokens with real values (staff screens only). `kinds` limits what is revealed."""
        def repl(m: re.Match) -> str:
            if kinds is not None and m[1] not in kinds:
                return m[0]
            return self.value_of(m[0]) or m[0]
        return TOKEN_RE.sub(repl, text)

    def count(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM tokens").fetchone()[0]

    def close(self) -> None:
        self._db.close()
