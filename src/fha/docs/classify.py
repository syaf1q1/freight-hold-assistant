"""What kind of page is this? Works on noisy OCR text ("BILLOFLADING", "PACKINGLIST").

ID card copies are detected here so the reader can drop them before their text is cached,
indexed, masked or shown anywhere. Nothing from an ID card page goes further than this module.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

# type -> title keys (letters only, upper case), checked against the top of the page
TITLES = {
    "BL": ["BILLOFLADING", "SEAWAYBILL"],
    "INVOICE": ["COMMERCIALINVOICE", "INVOICE"],
    "PACKING_LIST": ["PACKINGLIST"],
    "K1": ["DECLARATIONFORMK1", "BORANGK1"],
    "K2": ["DECLARATIONFORMK2", "BORANGK2"],
    "PERMIT": ["PERMITAPPLICATION", "PERMIT", "IMPORTLICENCE", "EXPORTLICENCE", "APPROVALLETTER", "CERTIFICATE"],
    "DO": ["DELIVERYORDER"],
    "NOTICE": ["NOTICE", "NOTIS", "ARRIVALNOTICE", "QUERY", "PERTANYAAN"],
}
ID_CARD_KEYS = ["MYKAD", "KADPENGENALAN", "IDENTITYCARD", "WARGANEGARA", "PASSPORT", "PASPORT", "MYPR", "MYKAS",
                "IDCARDCOPY", "SALINANKP"]
NRIC_RE = re.compile(r"\d{6}\s*-?\s*\d{2}\s*-?\s*\d{4}")


def letters(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def fuzzy_contains(haystack: str, key: str, threshold: float = 0.82) -> bool:
    if key in haystack:
        return True
    n = len(key)
    if n < 6 or len(haystack) < n - 1:
        return False
    for i in range(0, len(haystack) - n + 2):
        if SequenceMatcher(None, haystack[i:i + n], key).ratio() >= threshold:
            return True
    return False


def is_id_card(text: str) -> bool:
    """ID card copy: an ID keyword, or an IC number on a page with little other text."""
    flat = letters(text)
    if any(fuzzy_contains(flat, k, 0.85) for k in ID_CARD_KEYS):
        return True
    words = re.findall(r"[A-Za-z]{3,}", text)
    return bool(NRIC_RE.search(text)) and len(words) < 25 and not any(
        fuzzy_contains(flat[:120], k) for keys in TITLES.values() for k in keys if len(k) >= 8)


def page_type(text: str) -> str:
    head = letters("\n".join(text.splitlines()[:6]))[:160]
    # longest keys first so "COMMERCIALINVOICE" wins over "INVOICE" and K1/K2 are told apart
    keys = sorted(((k, t) for t, ks in TITLES.items() for k in ks), key=lambda kt: -len(kt[0]))
    for key, t in keys:  # exact first, so a clean "FORM K2" is never read as K1
        if key in head:
            return t
    for key, t in keys:
        if fuzzy_contains(head, key):
            if t in ("K1", "K2"):  # one OCR letter decides K1 vs K2: use the declaration number too
                m = re.search(r"K([12])/\d{2}/", text)
                return f"K{m[1]}" if m else t
            return t
    return "UNKNOWN"
