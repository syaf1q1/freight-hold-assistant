"""Find personal data in text. Plain code, no model: dictionary of known values + patterns.

Order of trust:
1. Dictionary: every name, contact, phone, email, address, IC and registration number we already
   know from the party master, Telegram contacts and the tracker (exact, whitespace/case tolerant).
2. Patterns: IC numbers, passports, phones, emails, addresses, and names next to cue words
   (Encik, Puan, Mr, bin/binti, a/l, a/p, Attn, Regards, ...).
Business identifiers (job, B/L, container, invoice, permit, customs form, HS code, dates, money)
are protected so they are never masked: the answer depends on them and they identify no person.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .vault import TOKEN_RE


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    kind: str
    value: str  # canonical value stored in the vault (e.g. the full name for a first-name mention)
    source: str  # dict / regex / cue / local_model


# ---------- protected business identifiers ----------
PROTECTED = [
    re.compile(r"\b(?:IM|EX)\d{6}\b", re.I),                                  # job
    re.compile(r"\b[A-Z]{4}\d{8}\b", re.I),                                   # B/L
    re.compile(r"\b[A-Z]{4}[\s-]?\d{6}[\s-]?\d\b", re.I),                     # container
    re.compile(r"\b(?:INV|PRM|CC-|SOP|POL|TAR|GDE)[-\w]*\d+\b", re.I),        # invoice, permit, case, procedure
    re.compile(r"\bK[12]/\d{2}/[A-Z]{3}/\d+\b"),                              # customs form number
    re.compile(r"\b(?:HS(?: code)?[:\s]*)\d{4}\.?\d{2}\.?\d{2,4}\b", re.I),   # HS code with its label
    re.compile(r"\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b|\b\d{4}-\d{2}-\d{2}\b"), # dates
    re.compile(r"\b(?:RM|MYR|USD)\s?[\d.,]+\d\b", re.I),                      # money
    TOKEN_RE,                                                                 # already masked
]


def protected_spans(text: str) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for rx in PROTECTED for m in rx.finditer(text)]


# ---------- patterns ----------
NRIC_DASHED = re.compile(r"(?<![\d-])\d{6}-\d{2}-\d{4}(?![\d-])")
TWELVE_DIGITS = re.compile(r"(?<!\d)\d{12}(?!\d)")
PASSPORT = re.compile(r"(?<![A-Za-z0-9])[A-Z]{1,2}\d{7,8}(?![A-Za-z0-9])")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE = re.compile(
    r"(?<![\d+])(?:\+\d{1,3}[\s-]?\(?\d{1,4}\)?(?:[\s-]?\d{2,4}){2,3}"     # +60 12-345 6789, +86 21 5555 1234
    r"|01\d[\s-]?\d{3,4}[\s-]?\d{4}"                                       # 012-345 6789
    r"|01\d[\s-]?\d{6,8}"                                                   # OCR-damaged mobile
    r"|0\d[\s-]\d{3,4}[\s-]?\d{4})(?!\d)")                                 # 03-7788 1234
_STATES = (r"Malaysia|Selangor|Johor|Penang|Pulau Pinang|Kedah|Perak|Melaka|Negeri Sembilan|Pahang|"
           r"Kelantan|Terengganu|Sabah|Sarawak|Perlis|Kuala Lumpur|Putrajaya|Labuan")
ADDRESS = re.compile(  # "No. 12, Jalan Mawar 3, 47100 Puchong, Selangor" (OCR may drop the spaces)
    r"\b(?:Lot|No\.?|Unit|Blok|Block|Level|Tingkat)\s*[\w/-]+\s*,?\s*[^\n]{3,100}?\b\d{5}(?!\d)(?:[ ,]*[A-Z][\w ]{2,30}?)?"
    rf"(?:\s*,\s*(?:{_STATES})\w*)*", re.I)
STREET_ADDRESS = re.compile(  # no house number: "Lorong Pelabuhan 5,47100 Puchong"
    r"\b(?:Jalan|Jln\.?|Lorong|Lrg\.?|Persiaran|Lebuh|Lebuhraya|Taman|Tmn\.?|Kampung|Kg\.?|Kawasan Perindustrian)"
    r"[^\n]{2,80}?\b\d{5}(?!\d)(?:[ ,]*[A-Z][a-zA-Z ]{2,30})?" rf"(?:\s*,\s*(?:{_STATES})\w*)*")
ACCOUNT = re.compile(r"(?i)\b(?:bank\s*)?(?:a/c|acct|account|akaun)(?:\s*no\.?)?\s*[:#]?\s*(\d[\d -]{5,20}\d)")
VEHICLE = re.compile(r"(?i)\b(?:vehicle|lorry|truck|prime mover|plate|kenderaan|no\.? pendaftaran)(?:\s*no\.?)?\s*[:#]?\s*([A-Z]{1,3}\s?\d{1,4}\s?[A-Z]?)\b")
IC_CONTEXT = re.compile(r"\b(?:IC|NRIC|I/C|K/P|KP|MyKad|kad pengenalan|identity card|ID no)\b", re.I)
CHAT_CONTEXT = re.compile(r"\bchat(?:[ _]?id)?\b", re.I)

_NAME_WORD = r"[A-Z][a-zA-Z'’-]+"
_LINK = r"(?:bin|binti|bt\.?|bte|a/l|a/p|s/o|d/o|@|van|de)"
_NAME = rf"{_NAME_WORD}(?:\s+(?:{_LINK}\s+)?{_NAME_WORD}){{0,4}}"
TITLE_NAME = re.compile(
    rf"\b(?:Mr|Mrs|Ms|Miss|Mdm|Madam|Encik|En|Puan|Pn|Cik|Tuan|Dato'?|Datuk|Datin|Dr|Haji|Hajah|Sir)\.?\s+({_NAME})")
PATRONYMIC = re.compile(rf"\b({_NAME_WORD}(?:\s+{_NAME_WORD}){{0,2}}\s+{_LINK}\s+{_NAME_WORD}(?:\s+{_NAME_WORD}){{0,2}})")
LABEL_NAME = re.compile(
    rf"(?im)^\s*(?:Attn|Attention|PIC|Contact(?: person)?|Name|Nama|Driver|Pemandu|Signed|Ditandatangani|"
    rf"Prepared by|Received by|Diterima oleh|Handler)\s*[:\-]\s*({_NAME})")
SIGN_OFF = re.compile(
    rf"(?im)^\s*(?:Regards|Best regards|Kind regards|Thanks|Thank you|Terima kasih|Sincerely|Salam|Yours (?:sincerely|faithfully)|Cheers)"
    rf"[,.!]?\s*\n\s*({_NAME})\s*$")

GREETING = re.compile(  # "Dear Teo," / "Hi Nor Aini," (short names the dictionary may not know)
    rf"(?im)^\s*(?:Dear|Hi|Hello|Hai|Helo|Salam|Assalamualaikum|Good (?:morning|afternoon|day))\s+"
    rf"(?:(?:Mr|Mrs|Ms|Miss|Mdm|Encik|En|Puan|Pn|Cik|Tuan|Dr)\.?\s+)?({_NAME})\s*[,!:]")

# Words that look like names to the patterns but are not people
NOT_NAMES = {w.lower() for w in """
Sdn Bhd Berhad Enterprise Trading Logistics Selat Bestari Team Operations Ops Customs Department Dept Kastam
Jabatan Diraja Malaysia Port Klang Westports Northport Line Shipping Marine Container Orchid Pelican Meridian
Tanjung Manager Supervisor Executive Admin Customer Service Sales Accounts Finance Desk Unit Section Officer
Pihak Syarikat Kami Anda Dear Hi Hello Sir Madam Tuan Puan The Please Kindly Noted Regards Thanks Import Export
Haulier Transport Forwarder Agent Consignee Shipper Carrier Vessel Terminal Permit Duty Invoice
All Everyone Colleagues Valued Customers Partners Friends Semua
Wang Bayaran Jumlah Harga Cukai Kapal Hari Bulan Minggu Jaya Bunga
""".split()}
# (second-last line, step 11: everyday Malay words that are also a first token of a name in the party data,
# e.g. "wang" = money; as a name variant on its own they blocked Malay drafts about payment. Full names still match.)

SUFFIX_ONE = re.compile(
    r"(?:,?\s+)(?:Sdn\.?\s*Bhd\.?|Bhd\.?|Berhad|Enterprise|Trading|Co\.?,?\s*Ltd\.?|Ltd\.?|Pte\.?\s*Ltd\.?|"
    r"GmbH|LLC|Inc\.?|Corp\.?|PLC|AB|K\.?K\.?|JSC|Co\.?)\s*$", re.I)


def _looks_like_person(name: str) -> bool:
    words = re.findall(r"[A-Za-z'’-]+", name)
    real = [w for w in words if w.lower() not in {"bin", "binti", "bt", "bte", "a", "l", "p", "s", "o", "d", "van", "de"}]
    return bool(real) and not all(w.lower() in NOT_NAMES for w in real)


def _trim_name(name: str) -> str:
    """Drop trailing words that are not part of a name ("Ahmad Operations" -> "Ahmad")."""
    words = name.split()
    while words and words[-1].lower() in NOT_NAMES:
        words.pop()
    return " ".join(words)


class Dictionary:
    """Known personal data values, matched case-insensitively with flexible spaces."""

    def __init__(self):
        self._entries: dict[str, tuple[str, str]] = {}  # variant (lower) -> (kind, canonical value)
        self._variants: set[str] = set()  # keys that are shortened forms, not full values
        self._nospace: dict[str, tuple[str, str]] = {}  # "marvan" -> entry (OCR lost the spaces)
        self._cased: dict[str, str] = {}  # names as written, for text where OCR glued words together
        self._glued: re.Pattern | None = None
        self._regex: re.Pattern | None = None

    def add(self, kind: str, value: str | None, variants: list[str] | None = None) -> None:
        value = (value or "").strip()
        if len(value) < 3:
            return
        for i, v in enumerate([value, *(variants or [])]):
            v = re.sub(r"\s+", " ", v.strip())
            key = v.lower()
            if len(v) < 3:
                continue
            # a full value beats a shortened variant of something else ("Wong Mei Ling" the person
            # wins over the short form of "Wong Mei Ling Enterprise")
            if key not in self._entries or (i == 0 and key in self._variants):
                self._entries[key] = (kind, value)
                self._nospace[key.replace(" ", "")] = (kind, value)
                if kind in ("PERSON", "PARTY") and v[:1].isupper():
                    self._cased[key] = v
                if i == 0:
                    self._variants.discard(key)
                else:
                    self._variants.add(key)
        self._regex = None

    def add_person(self, name: str | None) -> None:
        name = (name or "").strip()
        if not name:
            return
        variants = []
        first = name.split()[0]
        if len(first) >= 4 and first.lower() not in NOT_NAMES:
            variants.append(first)  # "Zorlet" alone in a remark
        m = re.match(rf"(.+?)\s+{_LINK}\s+", name, re.I)
        if m:
            variants.append(m[1])  # "Quillet a/l Brenlet" -> "Quillet"
        self.add("PERSON", name, variants)

    def add_party(self, name: str | None) -> None:
        name = (name or "").strip()
        if not name:
            return
        # strip one suffix at a time: "Alpha Trading Sdn Bhd" -> "Alpha Trading" (-> "Alpha" is too short to use)
        variants, current = [], name
        while True:
            m = SUFFIX_ONE.search(current)
            if not m:
                break
            current = current[:m.start()].rstrip(" ,")
            if len(current.split()) >= 2:
                variants.append(current)
        self.add("PARTY", name, variants)

    def __len__(self) -> int:
        return len(self._entries)

    def fuzzy_lines(self, text: str, min_len: int = 8, ratio: float = 0.86) -> list[Span]:
        """For OCR text: a line that nearly contains a known value (one or two misread characters,
        lost spaces, '.' for ',') is masked as a whole line. Over-masking a short OCR line is
        acceptable; a misread name slipping through is not."""
        from difflib import SequenceMatcher

        def norm(s: str) -> str:
            return re.sub(r"[^a-z0-9]", "", s.lower())

        if not hasattr(self, "_fuzzy_keys"):
            self._fuzzy_keys = {}
        if len(self._fuzzy_keys) != len(self._entries):
            self._fuzzy_keys = {norm(k): v for k, v in self._entries.items() if len(norm(k)) >= min_len}
        spans, pos = [], 0
        for line in text.split("\n"):
            n = norm(line)
            if len(n) >= min_len and not TOKEN_RE.fullmatch(line.strip()):
                for key, (kind, value) in self._fuzzy_keys.items():
                    k = len(key)
                    if k > len(n) + 2:
                        continue
                    windows = (n[i:i + k] for i in range(0, max(1, len(n) - k + 1)))
                    if any(SequenceMatcher(None, w, key).ratio() >= ratio for w in windows):
                        start = pos + len(line) - len(line.lstrip())
                        spans.append(Span(start, pos + len(line.rstrip()), kind, value, "dict"))
                        break
            pos += len(line) + 1
        return spans

    def find(self, text: str) -> list[Span]:
        if not self._entries:
            return []
        if self._regex is None:
            parts = sorted(self._entries, key=len, reverse=True)
            alt = "|".join(r"\s*".join(map(re.escape, p.split(" "))) for p in parts)
            # a digit next to a name is not part of it ("Zorlet012-345..." in a handwritten note)
            self._regex = re.compile(rf"(?<![A-Za-z@.])(?:{alt})(?![A-Za-z@])", re.I)
            # OCR glues words: "plscallZorvan" -> a capitalised name right after lower-case letters
            names = sorted({v for k, v in self._cased.items() if len(k) >= 5}, key=len, reverse=True)
            self._glued = re.compile(rf"(?<=[a-z])(?:{'|'.join(r'\s*'.join(map(re.escape, n.split(' '))) for n in names)})(?![a-z])") if names else None
        spans = []
        for rx in (self._regex, self._glued):
            for m in rx.finditer(text) if rx else []:
                key = re.sub(r"\s+", " ", m[0]).lower()
                kind, value = self._entries.get(key, (None, None))
                if kind is None:  # matched with spaces lost: compare without spaces
                    kind, value = self._nospace.get(re.sub(r"\s", "", key), (None, None))
                if kind:
                    spans.append(Span(m.start(), m.end(), kind, value, "dict"))
        return spans


_PB_CODES = set(range(1, 60)) | set(range(60, 69)) | {71, 72} | set(range(74, 80)) | set(range(82, 94)) | {98, 99}


def _plausible_nric(d: str) -> bool:
    """A bare 12-digit number is an IC only if it starts with a real date (yymmdd) and a valid
    place-of-birth code; otherwise it is more likely seal/size digits run together by OCR."""
    month, day, pb = int(d[2:4]), int(d[4:6]), int(d[6:8])
    return 1 <= month <= 12 and 1 <= day <= 31 and pb in _PB_CODES


def pattern_spans(text: str) -> list[Span]:
    spans: list[Span] = []

    def add(m: re.Match, kind: str, group: int = 0, source: str = "regex"):
        value = m[group]
        spans.append(Span(m.start(group), m.end(group), kind, value, source))

    for m in NRIC_DASHED.finditer(text):
        add(m, "NRIC")
    for m in TWELVE_DIGITS.finditer(text):
        before = text[max(0, m.start() - 30):m.start()]
        d = m[0]
        looks_regno = d[:2] in ("19", "20") and d[4:6] in ("01", "02", "03", "04", "05", "06")
        if looks_regno and not IC_CONTEXT.search(before):
            add(m, "REGNO")
        elif IC_CONTEXT.search(before) or _plausible_nric(d):
            add(m, "NRIC")
    for m in PASSPORT.finditer(text):
        add(m, "PASSPORT")
    for m in EMAIL.finditer(text):
        add(m, "EMAIL")
    for m in PHONE.finditer(text):
        if len(re.sub(r"\D", "", m[0])) >= 9:
            add(m, "PHONE")
    for m in ACCOUNT.finditer(text):
        add(m, "ACCOUNT", 1)
    for m in VEHICLE.finditer(text):
        add(m, "VEHICLE", 1)
    for m in ADDRESS.finditer(text):
        add(m, "ADDRESS")
    for m in STREET_ADDRESS.finditer(text):
        add(m, "ADDRESS")
    for m in re.finditer(r"(?<!\d)\d{6,12}(?!\d)", text):
        if CHAT_CONTEXT.search(text[max(0, m.start() - 15):m.start()]):
            add(m, "CHAT")
    for rx in (TITLE_NAME, PATRONYMIC, LABEL_NAME, SIGN_OFF, GREETING):
        for m in rx.finditer(text):
            name = _trim_name(m[1])
            if name and _looks_like_person(name):
                start = m.start(1)
                spans.append(Span(start, start + len(name), "PERSON", name, "cue"))
    return spans


def resolve(text: str, spans: list[Span]) -> list[Span]:
    """Drop spans that touch protected identifiers; on overlap keep dictionary hits, then the longest."""
    protected = protected_spans(text)
    keep = [s for s in spans if not any(a < s.end and s.start < b for a, b in protected)]
    rank = {"dict": 0, "regex": 1, "cue": 2, "local_model": 3}
    # a whole e-mail address wins over a name found inside it ("zorlet.tan@x" -> one EMAIL token)
    keep.sort(key=lambda s: (s.kind != "EMAIL", rank[s.source], -(s.end - s.start), s.start))
    chosen: list[Span] = []
    for s in keep:
        if all(s.end <= c.start or c.end <= s.start for c in chosen):
            chosen.append(s)
    return sorted(chosen, key=lambda s: s.start)
