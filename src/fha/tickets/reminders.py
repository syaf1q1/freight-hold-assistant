"""Review reminders by email: a draft (or manual-reply ticket) waiting longer than REVIEW_REMINDER_MINUTES
gets ONE email to its reviewer and the supervisors.

- One per ticket: the ticket is claimed in the database (`reminded_at`) before the email is sent, so a restart
  or a second worker cannot send it again. If the mail server refuses, the claim is released and the next
  round tries again. A ticket that goes back to review later (e.g. the chat link changed) starts a new clock.
- Reviewer: the assigned person; if nobody is assigned, the operations executives (the review pool).
- No customer personal data in the email: ticket number, status, waiting time and a link to sign in and open it.
"""
from __future__ import annotations

import smtplib
from datetime import datetime, timedelta
from email.message import EmailMessage

from .store import TicketStore, now

PENDING = ("Pending review", "Manual reply needed")


def waiting_since(t: dict) -> datetime:
    return datetime.fromisoformat(t.get("pending_since") or t["created"])


def due(store: TicketStore, minutes: int, at: datetime | None = None) -> list[dict]:
    at = at or datetime.now()
    return [t for t in store.list(PENDING)
            if not t.get("reminded_at") and waiting_since(t) <= at - timedelta(minutes=minutes)]


def recipients(t: dict, users) -> list[str]:
    reviewers = [u for u in users.with_role("ops", "supervisor") if u["username"] == t["assigned_to"]] \
        if t["assigned_to"] else users.with_role("ops")
    sups = users.with_role("supervisor")
    return sorted({u["email"] for u in reviewers + sups if u["email"]})


def message(t: dict, to: list[str], sender: str, base_url: str, at: datetime) -> EmailMessage:
    mins = int((at - waiting_since(t)).total_seconds() // 60)
    m = EmailMessage()
    m["From"], m["To"] = sender, ", ".join(to)
    m["Subject"] = f"Ticket {t['id']} has waited {mins // 60} h {mins % 60} min for review"
    m.set_content(
        f"Ticket {t['id']} ({t['status']}) has waited {mins // 60} h {mins % 60} min for a staff decision.\n"
        f"Assigned to: {t['assigned_to'] or 'nobody (review pool)'}\n\n"
        f"Sign in to open it: {base_url.rstrip('/')}/tickets/{t['id']}\n\n"
        "This reminder is sent once per ticket. It contains no customer details on purpose.\n")
    return m


def send_due(store: TicketStore, users, settings, smtp_factory=None, at: datetime | None = None) -> list[int]:
    """Send reminders that are due. Returns the ticket ids reminded this round."""
    at = at or datetime.now()
    smtp_factory = smtp_factory or (lambda: smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10))
    done: list[int] = []
    conn = None
    try:
        for t in due(store, settings.review_reminder_minutes, at):
            to = recipients(t, users)
            if not to:
                continue  # nobody with an email address yet; stays due, shown as overdue on screen
            if not store.claim_reminder(t["id"], now()):
                continue  # another worker got it
            try:
                if conn is None:
                    conn = smtp_factory().__enter__()  # one connection for the whole round
                conn.send_message(message(t, to, settings.smtp_from, settings.app_base_url, at))
            except (OSError, smtplib.SMTPException) as e:
                store.release_reminder(t["id"])
                users.audit("system", "system", "reminder.failed", f"ticket {t['id']}", type(e).__name__)
                conn = None
                break  # mail server trouble: try the rest next round
            users.audit("system", "system", "reminder.sent", f"ticket {t['id']}", {"to": len(to)})
            done.append(t["id"])
    finally:
        if conn is not None:
            try:
                conn.__exit__(None, None, None)
            except (OSError, smtplib.SMTPException):
                pass
    return done
