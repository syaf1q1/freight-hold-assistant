"""Staff chatbot: read-only answers about procedures / closed cases (with citations, step 6) and about tickets
(status, who handles it, what is overdue) within what the signed-in role may see.

It never approves, sends, assigns or changes anything: a request to do so gets a pointer to the ticket screen.
Questions are masked before they are embedded (rag.answer masks); the audit log keeps the masked question.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..ingest.parse import JOB_RE
from ..tickets.service import OPEN, visible_to

TICKET_TALK = re.compile(r"\b(tickets?|tiket|overdue|lewat|pending|waiting|menunggu|assigned|handling|"
                         r"queue|my (tickets|work|queue)|siapa (pegang|handle|uruskan))\b|#\d+", re.I)
ACTION = re.compile(r"\b(approve|send|reject|delete|assign|reassign|close|lulus|hantar|padam)\b", re.I)
TICKET_NO = re.compile(r"(?:ticket|tiket|#)\s*(\d{1,7})", re.I)
PENDING = ("Pending review", "Manual reply needed")


@dataclass
class Reply:
    kind: str                      # tickets / procedures / refused
    text: str
    rows: list[dict] = field(default_factory=list)
    citations: list[dict] = field(default_factory=list)
    cases: list = field(default_factory=list)
    masked_question: str = ""


def _row(t: dict, minutes: int) -> dict:
    since = datetime.fromisoformat(t.get("pending_since") or t["created"])
    waited = int((datetime.now() - since).total_seconds() // 60)
    return {"id": t["id"], "status": t["status"], "assigned": t["assigned_to"] or "nobody",
            "jobs": ", ".join(t["jobs"]) or "-", "waited": f"{waited // 60} h {waited % 60} min",
            "overdue": t["status"] in PENDING and since < datetime.now() - timedelta(minutes=minutes)}


def ticket_reply(q: str, user: str, role: str, store, minutes: int) -> Reply:
    if role not in ("ops", "supervisor"):
        return Reply("refused", "Ticket details are not available to the Admin role (admins manage users and "
                                "settings, not customer replies).")
    mine = [t for t in store.list() if visible_to(t, user, role)]
    scope = "all tickets" if role == "supervisor" else "the tickets that are unassigned or assigned to you"
    ids = [int(x) for x in TICKET_NO.findall(q)]
    if ids:
        by_id = {t["id"]: t for t in mine}
        rows = [_row(by_id[i], minutes) for i in ids if i in by_id]
        missing = [str(i) for i in ids if i not in by_id]
        text = "; ".join(f"Ticket {r['id']} is {r['status']}, handled by {r['assigned']}"
                         + (f", waiting {r['waited']}" + (" (overdue)" if r["overdue"] else "")
                            if r["status"] in PENDING else "") for r in rows)
        if missing:
            text += ("; " if text else "") + f"no ticket {', '.join(missing)} among {scope}"
        return Reply("tickets", text + ".", rows)
    jobs = [j.upper() for j in JOB_RE.findall(q)]
    if jobs:
        rows = [_row(t, minutes) for t in mine if set(jobs) & set(t["jobs"])]
        return Reply("tickets", f"{len(rows)} ticket(s) about {', '.join(jobs)} among {scope}.", rows)
    if re.search(r"overdue|lewat|late", q, re.I):
        rows = [r for r in (_row(t, minutes) for t in mine if t["status"] in PENDING) if r["overdue"]]
        return Reply("tickets", f"{len(rows)} overdue ticket(s) (waiting more than {minutes} min) among {scope}.",
                     rows)
    if re.search(r"\bmy\b|saya", q, re.I):
        rows = [_row(t, minutes) for t in mine if t["assigned_to"] == user and t["status"] in OPEN]
        return Reply("tickets", f"{len(rows)} open ticket(s) assigned to you.", rows)
    rows = [_row(t, minutes) for t in mine if t["status"] in PENDING]
    return Reply("tickets", f"{len(rows)} ticket(s) waiting for a decision among {scope}.", rows)


def ask(q: str, user: str, role: str, svc) -> Reply:
    q = q.strip()[:500]
    if not q:
        return Reply("refused", "Type a question.")
    if ACTION.search(q) and (TICKET_TALK.search(q) or TICKET_NO.search(q)):
        return Reply("refused", "The chatbot only reads. To approve, edit, reject or assign, open the ticket on the "
                                "Tickets screen.")
    if TICKET_TALK.search(q):
        return ticket_reply(q, user, role, svc.store, svc.settings.review_reminder_minutes)
    from ..rag.answer import answer

    idx = svc.index()
    if idx is None:
        return Reply("refused", "The procedure index is not built yet (run `python -m fha rag-build`).")
    a = answer(q, idx, svc.embedder().embed, svc.mask, svc.settings.app_base_url)
    text = a.answer if a.found else "No matching procedure was found for this question."
    if a.degraded:
        text = f"({a.degraded}; closed cases not searched) {text}"
    return Reply("procedures", text, citations=a.citations, cases=a.cases, masked_question=a.masked_question)
