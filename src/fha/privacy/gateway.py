"""Privacy gateway: the only way text reaches a model or an index.

    masked = gateway.mask_text(raw)          # rules + dictionary + (optional) local model
    gateway.guard(masked.text)               # raises LeakError if anything still looks personal

Structured records are masked per field with an explicit policy (token, drop, keep, free text).
Fields not listed in a policy are dropped: new columns never leak by accident.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .detect import Dictionary, Span, pattern_spans, resolve
from .local_ner import LocalNER
from .vault import Vault


class LeakError(Exception):
    """Raised when text about to leave the privacy boundary still contains personal data."""


@dataclass
class Masked:
    text: str
    counts: dict[str, int] = field(default_factory=dict)
    local_model_used: bool = False


# Field policies: "keep" business data, a vault kind to tokenise, "text" to mask as free text, "drop".
PARTY_POLICY = {
    "PARTYID": "keep", "PTYPE": "keep", "COUNTRY": "keep",
    "NAME": "PARTY", "ADDR": "ADDRESS", "REGNO": "REGNO", "CONTACT": "PERSON",
    "PHONE": "PHONE", "EMAIL": "EMAIL", "NRIC": "drop",  # the model never needs an IC number
}


class PrivacyGateway:
    def __init__(self, vault: Vault, dictionary: Dictionary | None = None, local: LocalNER | None = None):
        self.vault = vault
        self.dictionary = dictionary or Dictionary()
        self.local = local

    # ---------- free text ----------
    def find(self, text: str, use_local_model: bool = True, ocr: bool = False) -> tuple[list[Span], bool]:
        spans = self.dictionary.find(text) + pattern_spans(text)
        if ocr:  # misread characters: near-matches of known values, minus business numbers on the line
            spans += _without_protected(text, self.dictionary.fuzzy_lines(text))
        used = False
        if use_local_model and self.local is not None:
            # the local model sees the rule-masked text, so it only has to find what is left
            first = resolve(text, spans)
            partly = self._apply(text, first, dry_run=True)
            found = self.local.find(partly)
            if found is not None:
                used = True
                spans += _map_back(text, first, partly, found)
        return resolve(text, spans), used

    def mask_text(self, text: str | None, use_local_model: bool = True, ocr: bool = False) -> Masked:
        text = text or ""
        spans, used = self.find(text, use_local_model, ocr)
        counts: dict[str, int] = {}
        for _ in range(3):  # overlapping finds can leave a remainder: mask until a re-scan is clean
            for s in spans:
                counts[s.kind] = counts.get(s.kind, 0) + 1
            text = self._apply(text, spans)
            spans = self.leaks(text)
            if not spans:
                break
        return Masked(text, counts, used)

    def _apply(self, text: str, spans: list[Span], dry_run: bool = False) -> str:
        out, pos = [], 0
        for s in spans:
            out.append(text[pos:s.start])
            out.append(f"[{s.kind}_0]" if dry_run else self.vault.token_for(s.kind, s.value))
            pos = s.end
        out.append(text[pos:])
        return "".join(out)

    # ---------- structured records ----------
    def mask_record(self, record: dict, policy: dict[str, str], use_local_model: bool = False) -> dict:
        out = {}
        for key, value in record.items():
            rule = policy.get(key, "drop")
            if rule == "drop" or value in (None, ""):
                continue
            if rule == "keep":
                out[key] = value
            elif rule == "text":
                out[key] = self.mask_text(str(value), use_local_model).text
            else:
                out[key] = self.vault.token_for(rule, str(value))
        return out

    # ---------- leak guard ----------
    def leaks(self, text: str) -> list[Span]:
        """Anything in already-masked text that still looks like personal data (rules only, fast)."""
        return resolve(text, self.dictionary.find(text) + pattern_spans(text))

    def leaks_in(self, obj) -> list[Span]:
        """Leak check over every string inside a JSON-like structure (each string checked on its own,
        so JSON escapes such as \n never glue words together)."""
        found: list[Span] = []
        if isinstance(obj, str):
            found += self.leaks(obj)
        elif isinstance(obj, dict):
            for k, v in obj.items():
                found += self.leaks_in(k) + self.leaks_in(v)
        elif isinstance(obj, (list, tuple)):
            for v in obj:
                found += self.leaks_in(v)
        return found

    def guard(self, text: str) -> str:
        found = self.leaks(text)
        if found:
            kinds = sorted({s.kind for s in found})
            raise LeakError(f"blocked: {len(found)} possible personal data item(s) of kind {kinds}")
        return text


def _without_protected(text: str, spans: list[Span]) -> list[Span]:
    """Cut business identifiers (container, B/L, dates, money) out of whole-line spans."""
    from .detect import protected_spans

    prot = sorted(protected_spans(text))
    out = []
    for s in spans:
        pieces, start = [], s.start
        for a, b in prot:
            if a < s.end and s.start < b:
                pieces.append((start, max(start, a)))
                start = max(start, b)
        pieces.append((start, s.end))
        for a, b in pieces:
            seg = text[a:b]
            if len(re.findall(r"[A-Za-z0-9]", seg)) >= 3:
                lead = len(seg) - len(seg.lstrip())
                out.append(Span(a + lead, a + len(seg.rstrip()), s.kind, s.value, s.source))
    return out


def _map_back(original: str, first: list[Span], partly: str, found: list[Span]) -> list[Span]:
    """Model spans are positions in the partly-masked text; move them back to the original text."""
    # build offset map from partly-masked positions to original positions (only outside tokens)
    segments = []  # (partly_start, partly_end, original_start)
    p = o = 0
    for s in first:
        length = s.start - o
        segments.append((p, p + length, o))
        p += length + len(f"[{s.kind}_0]")
        o = s.end
    segments.append((p, p + len(original) - o, o))
    out = []
    for f in found:
        for ps, pe, os_ in segments:
            if ps <= f.start and f.end <= pe:
                start = os_ + (f.start - ps)
                out.append(Span(start, start + (f.end - f.start), f.kind, f.value, f.source))
                break
    return out


def build_dictionary(parties: dict[str, dict], tracker_rows=(), telegram_contacts=()) -> Dictionary:
    """Every personal data value we already know about, from the party master, tracker and contacts."""
    d = Dictionary()
    for p in parties.values():
        d.add_party(p.get("NAME"))
        d.add_person(p.get("CONTACT"))
        d.add("ADDRESS", p.get("ADDR"))
        d.add("PHONE", p.get("PHONE"))
        d.add("EMAIL", p.get("EMAIL"))
        d.add("NRIC", p.get("NRIC"))
        d.add("REGNO", p.get("REGNO"))
    for row in tracker_rows:
        d.add_person(row.pic)
    for c in telegram_contacts:
        d.add_person(c.get("contact_name"))
        d.add_party(c.get("company"))
        d.add("PHONE", c.get("phone"))
        d.add("CHAT", c.get("chat_id"))
    return d


def open_gateway(data_dir: Path, vault_key: str, parties: dict, tracker_rows=(), telegram_contacts=(),
                 local: LocalNER | None = None) -> PrivacyGateway:
    vault = Vault(data_dir / "vault" / "vault.db", vault_key)
    return PrivacyGateway(vault, build_dictionary(parties, tracker_rows, telegram_contacts), local)
