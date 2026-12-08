"""Ticket workflow: intake -> agent -> staff decision -> send.

Authority is checked here, on the server side, whatever screen or command calls it:
- approve / edit / reject: Operations executive or Supervisor only. Admin cannot approve replies.
- linking chats: Admin only.
- send: only tickets in Approved. Shipment details are sent only if the chat is *still* linked to the
  customer that owns the shipment at the moment of sending.
A send is marked Sending before the Telegram call and Sent after it, so a crash in between leaves the ticket
in Sending for a person to check: it is never sent twice automatically.
"""
from __future__ import annotations

import difflib
import json
import logging

from .agent import Context, polish, process
from .store import TicketStore
from .telegram import Telegram, TelegramError

log = logging.getLogger("fha.tickets")

APPROVERS = {"ops", "supervisor"}
ADMINS = {"admin"}
MAX_REPLY = 3500  # Telegram limit is 4096


class NotAllowed(Exception):
    pass


def _need(role: str, allowed: set[str], what: str) -> None:
    if role not in allowed:
        raise NotAllowed(f"role {role!r} may not {what}")


def link_chat(store: TicketStore, chat_id: str, party_id: str, user: str, role: str, parties: dict) -> None:
    _need(role, ADMINS, "link chats")
    if party_id not in parties:
        raise ValueError(f"unknown party {party_id}")
    store.link_chat(chat_id, party_id, user)


def poll_once(store: TicketStore, tg: Telegram, mask, wait: int = 20) -> list[int]:
    """Fetch updates and store them as tickets (offset saved with them). Returns new ticket ids."""
    rows = tg.get_updates(store.offset(), wait=wait)
    return store.add_updates(rows, mask) if rows else []


CHAT_BURST, CHAT_WINDOW_MIN = 6, 10  # more than 6 messages from one chat in 10 minutes: a person takes over


def burst(store: TicketStore, t: dict) -> bool:
    from datetime import datetime, timedelta

    since = (datetime.fromisoformat(t["created"]) - timedelta(minutes=CHAT_WINDOW_MIN)).isoformat()
    n = store.db.execute("SELECT COUNT(*) FROM tickets WHERE chat_id=? AND created>=? AND id<=?",
                         (t["chat_id"], since, t["id"])).fetchone()[0]
    return n > CHAT_BURST


def process_new(store: TicketStore, ctx: Context) -> list[dict]:
    """Run the agent on every ticket still New (also those left New by a crash)."""
    done = []
    for t in store.list(("New",)):
        party = store.party_of(t["chat_id"])
        if burst(store, t):  # never dropped: kept as a ticket for a person, no agent work or model cost
            done.append(store.update(t["id"], "agent", "manual hand-over", "message burst", "Manual reply needed",
                                     expect=("New",), party_id=party,
                                     reason=f"more than {CHAT_BURST} messages from this chat in "
                                            f"{CHAT_WINDOW_MIN} minutes; not drafted automatically"))
            continue
        try:
            o = process(store.text_of(t["id"]), party, ctx)
            if getattr(ctx, "llm", None) is not None:
                o = polish(o, ctx, ref=f"ticket {t['id']}", trace=f"t{t['id']}")
        except Exception as e:  # never lose the ticket: a person takes it
            log.exception("agent failed on ticket %s", t["id"])
            done.append(store.update(t["id"], "agent", "agent failed", type(e).__name__, "Manual reply needed",
                                     expect=("New",), reason=f"agent error ({type(e).__name__})"))
            continue
        done.append(store.update(
            t["id"], "agent", "drafted" if o.draft else "manual hand-over", o.reason, o.status, expect=("New",),
            intent=",".join(o.intent), jobs=o.jobs, party_id=party, language=o.language, reason=o.reason,
            draft=o.draft or None, sources=o.sources, staff_notes="\n".join(o.notes),
            has_details=int(o.has_details)))
    return done


def approve(store: TicketStore, tid: int, user: str, role: str, text: str | None = None) -> dict:
    """Approve the draft as it is, or with an edited text. A ticket with no draft needs a text written by the
    person. Records who, when and the change (a unified diff against the draft)."""
    _need(role, APPROVERS, "approve replies")
    t = store.get(tid)
    if not t:
        raise ValueError(f"ticket {tid} not found")
    if not visible_to(t, user, role):
        raise NotAllowed("ticket is assigned to someone else")
    draft = t["draft"] or ""
    # browsers submit a textarea with CRLF line ends: normalise, or every approval counts as "edited"
    final = (text if text is not None else draft).replace("\r\n", "\n").replace("\r", "\n").strip()
    if not final:
        raise ValueError("there is no draft: write the reply text to approve")
    if len(final) > MAX_REPLY:
        raise ValueError(f"reply too long ({len(final)} characters, limit {MAX_REPLY})")
    edited = final != draft.strip()
    diff = "\n".join(difflib.unified_diff(draft.splitlines(), final.splitlines(), "draft", "approved",
                                          lineterm="")) if edited else ""
    detail = json.dumps({"edited": edited, "chars_changed": sum(len(l) - 1 for l in diff.splitlines()
                                                                 if l[:1] in "+-" and l[:3] not in ("+++", "---"))})
    # a hand-written reply to a linked chat may hold shipment details: the send-time link check applies
    has_details = t["has_details"] or (edited and t["party_id"] is not None)
    return store.update(tid, user, "approved" + (" with edits" if edited else ""), detail, "Approved",
                        expect=("Pending review", "Manual reply needed"), final_text=final, edited=int(edited),
                        diff=diff or None, decided_by=user, decided_at=_now(), has_details=int(bool(has_details)))


OPEN = ("New", "Pending review", "Manual reply needed", "Approved", "Sending")


def visible_to(t: dict, user: str, role: str) -> bool:
    """Supervisor: every ticket. Ops: unassigned tickets and their own. Admin: none (manages users, not replies)."""
    if role == "supervisor":
        return True
    return role == "ops" and t["assigned_to"] in (None, "", user)


def assign(store: TicketStore, tid: int, user: str, role: str, to: str | None) -> dict:
    """Supervisor reassigns to anyone (or clears); ops may only take an unassigned ticket for themselves."""
    t = store.get(tid)
    if not t:
        raise ValueError(f"ticket {tid} not found")
    if role == "supervisor":
        pass
    elif role == "ops" and to == user and t["assigned_to"] in (None, ""):
        pass
    else:
        raise NotAllowed(f"role {role!r} may not assign this ticket")
    return store.update(tid, user, "assigned", f"to {to or 'nobody'} (was {t['assigned_to'] or 'nobody'})",
                        expect=OPEN, assigned_to=to or None)


def reject(store: TicketStore, tid: int, user: str, role: str, reason: str) -> dict:
    _need(role, APPROVERS, "reject replies")
    t = store.get(tid)
    if t and not visible_to(t, user, role):
        raise NotAllowed("ticket is assigned to someone else")
    if not reason.strip():
        raise ValueError("give a reason for rejecting")
    return store.update(tid, user, "rejected", reason, "Rejected", expect=("Pending review", "Manual reply needed"),
                        reject_reason=reason, decided_by=user, decided_at=_now())


def send_approved(store: TicketStore, tg: Telegram) -> list[dict]:
    """Send every Approved ticket. Re-checks the chat link for replies with shipment details."""
    out = []
    for t in store.list(("Approved",)):
        if t["has_details"]:
            owner_now = store.party_of(t["chat_id"])
            if owner_now is None or owner_now != t["party_id"]:
                out.append(store.update(t["id"], "system", "send blocked",
                                        "chat no longer linked to the shipment's customer", "Manual reply needed",
                                        expect=("Approved",), reason="chat link changed after approval; not sent"))
                continue
        store.update(t["id"], "system", "sending", "", "Sending", expect=("Approved",))
        try:
            mid = tg.send_message(t["chat_id"], t["final_text"])
        except TelegramError as e:
            if e.maybe_sent:  # timed out after the request went out: a person checks the chat, no automatic retry
                out.append(store.update(t["id"], "system", "send unknown", str(e), None, expect=("Sending",),
                                        reason="send timed out; check the chat before sending again"))
            else:             # refused or never reached Telegram: safe to try again on the next run
                out.append(store.update(t["id"], "system", "send failed", str(e), "Approved", expect=("Sending",)))
            continue
        out.append(store.update(t["id"], "system", "sent", f"telegram message {mid}", "Sent", expect=("Sending",),
                                sent_at=_now(), sent_message_id=mid))
    return out


def _now() -> str:
    from .store import now

    return now()
