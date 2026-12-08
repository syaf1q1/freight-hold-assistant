"""Read exported .eml files into plain records. Nothing here is masked: callers mask before use."""
from __future__ import annotations

import email
import email.policy
import email.utils
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fha.privacy.detect import _looks_like_person



def internal_domain() -> str:
    """The company's own e-mail domain (setting INTERNAL_EMAIL_DOMAIN); mail from it is internal."""
    return os.environ.get("INTERNAL_EMAIL_DOMAIN", "ourco.test").strip().lower()


MAX_BYTES = 2_000_000
MYT = timezone(timedelta(hours=8))


@dataclass
class Address:
    name: str
    addr: str

    @property
    def domain(self) -> str:
        return self.addr.rsplit("@", 1)[-1].lower() if "@" in self.addr else ""


@dataclass
class Email:
    file: str
    sent: datetime          # local time of the sender (Malaysia, +08:00), stored without tz
    sender: Address
    to: list[Address]
    cc: list[Address]
    subject: str
    body: str
    message_id: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def inbound(self) -> bool:
        return self.sender.domain != internal_domain()

    @property
    def outside(self) -> Address | None:
        """The other side of the conversation (sender if inbound, first outside recipient if outbound)."""
        if self.inbound:
            return self.sender
        return next((a for a in self.to + self.cc if a.domain != internal_domain()), None)


def _addresses(value) -> list[Address]:
    return [Address(n.strip(), a.strip()) for n, a in email.utils.getaddresses([str(value or "")]) if a or n]


def read_email(path: Path) -> Email:
    raw = path.read_bytes()
    if len(raw) > MAX_BYTES:
        raise ValueError(f"{path.name}: larger than {MAX_BYTES} bytes")
    m = email.message_from_bytes(raw, policy=email.policy.default)
    notes = []
    part = m.get_body(preferencelist=("plain",)) if m.is_multipart() else m
    body = part.get_content() if part is not None and part.get_content_type() == "text/plain" else ""
    if not body:
        notes.append("no plain-text body")
    try:
        sent = email.utils.parsedate_to_datetime(str(m["Date"]))
        sent = sent.replace(tzinfo=None) if sent.utcoffset() is None else \
            (sent - sent.utcoffset()).replace(tzinfo=None) + __import__("datetime").timedelta(hours=8)
    except (TypeError, ValueError):
        sent = datetime.strptime(path.stem[:8], "%Y%m%d")
        notes.append("date taken from file name")
    senders = _addresses(m["From"])
    return Email(
        file=path.name, sent=sent, sender=senders[0] if senders else Address("", ""),
        to=_addresses(m["To"]), cc=_addresses(m["Cc"]),
        subject=re.sub(r"\s+", " ", str(m["Subject"] or "")).strip(),
        body=body.replace("\r\n", "\n"), message_id=str(m["Message-ID"] or ""), notes=notes)


def read_emails(folder: Path) -> list[Email]:
    out = []
    for f in sorted(folder.glob("*.eml")):
        out.append(read_email(f))
    return sorted(out, key=lambda e: (e.sent, e.file))


def strip_signature(body: str) -> str:
    """Cut the sign-off block and anything quoted below it; events come from the message itself."""
    cut = re.search(r"(?im)^\s*(?:best regards|kind regards|regards|thanks|thank you|terima kasih|"
                    r"sincerely|salam|cheers)[,.!]?\s*$", body)
    return body[:cut.start()].rstrip() if cut else body.rstrip()


def register_names(emails: list[Email], gw) -> None:
    """Add header display names to the masking dictionary, so the same person is caught in greetings,
    signatures and other emails too."""
    for e in emails:
        for a in [e.sender, *e.to, *e.cc]:
            if a.name and "@" not in a.name and _looks_like_person(a.name):
                gw.dictionary.add_person(a.name)


def mask_email(e: Email, gw, use_local_model: bool = False) -> dict:
    """Masked view of one email (call register_names first)."""
    register_names([e], gw)

    def tok(a: Address) -> str:
        return gw.mask_text(f"{a.name} <{a.addr}>" if a.name else a.addr, use_local_model=False).text

    return {
        "file": e.file, "sent": e.sent.isoformat(timespec="minutes"),
        "from": tok(e.sender), "from_domain": e.sender.domain, "to": [tok(a) for a in e.to],
        "subject": gw.mask_text(e.subject, use_local_model=False).text,
        "body": gw.mask_text(strip_signature(e.body), use_local_model=use_local_model).text,
    }
