"""Background worker: Telegram -> tickets -> drafts, send approved replies, send review reminders.

Runs inside `python -m fha serve` (a thread) or alone with `python -m fha poll`. Only the holder of the
database lease does the work, so two running copies never poll or send twice. Every step catches its own
errors: a Telegram or mail outage slows the worker down (back-off) but does not stop the others or lose work.
"""
from __future__ import annotations

import logging
import os
import socket
import threading
import time

from .reminders import send_due
from .service import poll_once, process_new, send_approved
from .telegram import TelegramError

log = logging.getLogger("fha.worker")
LEASE_SECONDS = 60


class Worker:
    def __init__(self, store, users, settings, tg, ctx_factory, mask, wait: int = 10):
        self.store, self.users, self.settings, self.tg = store, users, settings, tg
        self.ctx_factory, self.mask, self.wait = ctx_factory, mask, wait
        self.holder = f"{socket.gethostname()}:{os.getpid()}"
        self.stop = threading.Event()
        self._ctx = None
        self.backoff = 0

    def ctx(self):
        if self._ctx is None:
            self._ctx = self.ctx_factory()
        return self._ctx

    def round(self) -> dict:
        out = {"leader": False, "new": 0, "processed": 0, "sent": 0, "reminded": 0, "errors": []}
        if not self.store.lease("worker", self.holder, LEASE_SECONDS):
            return out
        out["leader"] = True
        try:
            out["new"] = len(poll_once(self.store, self.tg, self.mask, wait=self.wait))
            self.backoff = 0
        except TelegramError as e:
            out["errors"].append(f"telegram: {e}")
            self.backoff = min(60, max(2, self.backoff * 2))
        for name, fn in (("processed", lambda: process_new(self.store, self.ctx())),
                         ("sent", lambda: send_approved(self.store, self.tg)),
                         ("reminded", lambda: send_due(self.store, self.users, self.settings))):
            try:
                out[name] = len(fn())
            except Exception as e:  # one failing step must not stop the others
                log.exception("worker step %s failed", name)
                out["errors"].append(f"{name}: {type(e).__name__}")
        return out

    def run(self, once: bool = False) -> None:
        while not self.stop.is_set():
            r = self.round()
            if r["new"] or r["processed"] or r["sent"] or r["reminded"] or r["errors"]:
                log.info("worker round %s", r)
            if once:
                break
            # long polling already waits for messages; also wait when not the leader or after errors
            self.stop.wait(self.backoff or (0 if r["leader"] else LEASE_SECONDS / 2) or 1)
        self.store.release_lease("worker", self.holder)  # let another copy take over at once

    def start(self) -> threading.Thread:
        t = threading.Thread(target=self.run, name="fha-worker", daemon=True)
        t.start()
        return t
