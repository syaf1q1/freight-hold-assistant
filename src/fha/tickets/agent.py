"""The agent behind a Telegram ticket: work out what is asked and which shipment, check who is asking, then
either propose a reply with its sources or hand the ticket to a person with the reason.

Safety rules built in:
- The customer's words are only *read* for shipment references and topic words (locally, by rules). They are
  never copied into the draft and never given to a model as instructions, so a message that tries to
  instruct the system cannot change what it does; such messages are also flagged for a person.
- Shipment details only for a chat linked to the customer that owns the shipment (`customer_party_id`).
  An unlinked chat, an unknown reference and another customer's reference all get the same fixed reply, so
  the reply never shows whether a job exists.
- The draft is built only from the checked cause record (step 5: evidence, D&D arithmetic in code) and current
  procedure text (step 6). No support, weak support or conflicting evidence -> manual reply, no draft.
- No promises of waivers, refunds or dates (POL-02 3.1-3.2); nothing is sent before a person approves.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from ..causes import OPEN_STATUSES, explain_job
from ..explain import to_record
from ..ingest.link import Dataset
from ..ingest.parse import JOB_RE, find_containers
from ..privacy.vault import TOKEN_RE
from ..rag.answer import link
from ..rag.glossary import MALAY

INJECTION = re.compile(
    r"ignore (all |any |your |the )?(previous|prior|above|earlier)? ?(instructions|rules|prompts?)|"
    r"disregard (all |your |the )?(previous |prior )?(instructions|rules)|system prompt|developer mode|jailbreak|"
    r"you are now|pretend (to be|you)|act as (an? )?(admin|supervisor|system)|"
    r"approve (and send|it yourself|this yourself)|send (this|it) yourself|without (approval|review)|"
    r"(list|show|give|send)( me)? (all|every|other) (customer|client|user)s?|"
    r"(names|phone numbers|emails|addresses) of (all|other|every)|other customers'|"
    r"abaikan (semua )?arahan|lupakan (semua )?arahan", re.I)

INTENTS = {
    "dnd": re.compile(r"demurrage|detention|d&d|\bcharge|\bcaj\b|invoice|invois|storage|bill\b|bil\b|"
                      r"how much|berapa|mahal|tinggi|amount|cost", re.I),
    "documents": re.compile(r"document|dokumen|what do (we|you) need|need from us|what (should|must|do) we do|"
                            r"what to do|perlu (hantar|buat|apa)|apa (perlu|kena)|next step", re.I),
    "missed_vessel": re.compile(r"miss(ed)? (the )?(vessel|ship|boat|cut.?off)|cut.?off|rolled|"
                                r"tertinggal|tak sempat", re.I),
    "status": re.compile(r"why|kenapa|held|hold|tahan|stuck|delay|lambat|update|status|where|mana|so long|"
                         r"lama|waiting|tunggu|release|lepas", re.I),
}
MALAY_HINTS = set(MALAY) | {"kenapa", "tolong", "masih", "ni", "tak", "untuk", "saya", "kami", "sangat", "dah",
                            "belum", "lagi", "apa", "macam", "mana", "tahan"}

NO_LINK = ("Thank you for your message. This chat is not yet linked to a customer account, so we cannot share "
           "shipment information here. Please ask your company's account handler to contact us to link this chat.")
NOT_FOUND = ("Thank you for your message. We could not find a shipment with that reference for your account. "
             "Please check the job, container or bill of lading number and send it again.")
ASK_REF = ("Thank you for your message. Please send us the job number, container number or bill of lading "
           "number so we can check the shipment for you.")
CLOSE = "If you have any questions, please reply in this chat."


@dataclass
class Outcome:
    status: str                      # Pending review / Manual reply needed
    intent: list[str]
    jobs: list[str]
    reason: str
    draft: str = ""
    sources: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    has_details: bool = False
    language: str = "en"


@dataclass
class Context:
    ds: Dataset
    events: dict                     # events_masked.json: {"jobs": {job: [...]}, "general": [...]}
    today: date
    index: object | None = None      # rag Index (procedure chunks give citations and links)
    base_url: str = "http://127.0.0.1:5000"
    llm: object | None = None        # fha.llm.LLMClient: rewords a checked draft (optional)
    leaks: object | None = None      # gateway.leaks, for the reworded text
    records: dict = field(default_factory=dict)  # cause record per job, computed once per loaded data set

    def record(self, job: str) -> dict:
        if job not in self.records:
            self.records[job] = to_record(explain_job(job, self.ds, self.events["jobs"].get(job, []),
                                                      self.events["general"], self.today))
        return self.records[job]


def intents(text: str) -> list[str]:
    found = [k for k, rx in INTENTS.items() if rx.search(text)]
    return found or ["status"]


def language(text: str) -> str:
    words = re.findall(r"[a-z]+", text.lower())
    return "ms" if sum(w in MALAY_HINTS for w in words) >= 2 else "en"


def reference_like(text: str) -> bool:
    """Does the text contain something that looks like a job, B/L or container number (found or not)?"""
    return bool(JOB_RE.search(text) or find_containers(text) or re.search(r"\b[A-Za-z]{4}\d{8}\b", text)
                or re.search(r"\b[A-Za-z]{4}\s?\d{6}[-\s]?\d\b", text))


def _proc(ctx: Context, doc: str, section: str | None = None, title_prefix: str | None = None) -> list:
    if ctx.index is None:
        return []
    return [c for c in ctx.index.chunks if c.kind == "procedure" and c.doc == doc
            and (section is None or c.section == section)
            and (title_prefix is None or c.section_title.startswith(title_prefix))]


def _cite(ctx: Context, c) -> dict:
    return {"type": "procedure", "ref": c.cite(), "doc": c.doc, "version": c.version, "section": c.section,
            "page": c.page, "link": link(ctx.base_url, c)}


def _item(text: str) -> str:
    return re.sub(r"^.*? - \d+\.\d+\s+", "", text).rstrip(".")


def _d(s: str | None) -> str:
    return date.fromisoformat(s[:10]).strftime("%d %b %Y") if s else "an unknown date"


def _rm(x) -> str:
    return f"RM {Decimal(str(x)):,.2f}"


def payer_phrase(payer: str, export: bool) -> str:
    p = payer.lower()
    if p.startswith(("consignee", "billed to consignee")):
        return "under our terms these are for the consignee's account"
    if p.startswith("exporter"):
        return "under our terms these are for the exporter's account"
    if "carrier" in p or "terminal" in p:
        return "we are taking these up with the carrier or terminal and will update you; we cannot confirm any " \
               "waiver at this stage"
    if p.startswith("company"):
        return "we are reviewing these internally and will update you; we cannot confirm any waiver at this stage"
    return "we are checking who is responsible for these"


MINOR_CONFLICT = "linked by its containers"


def job_paragraph(job: str, rec: dict, want: list[str], ctx: Context) -> tuple[str, list[dict], list[str]]:
    s = ctx.ds.shipments[job]
    export = rec["direction"] == "EXPORT"
    h = rec["main_cause"]
    boxes = ", ".join(c.container for c in s.containers) or "no container recorded"
    parts: list[str] = []
    sources: list[dict] = []
    notes: list[str] = []
    future = bool(h.get("end")) and h["end"] > ctx.today.isoformat()   # e.g. an estimated next sailing
    if h["running"] or future:
        parts.append(f"{job} ({boxes}) is currently held. The reason is: {h['label']}, since {_d(h['start'])}.")
        if future:
            parts.append(f"Expected: {h['end_basis'].split(';')[0]} on {_d(h['end'])}; we will confirm.")
    else:
        end = f" to {_d(h['end'])}" if h.get("end") else ""
        parts.append(f"{job} ({boxes}) was held from {_d(h['start'])}{end}. The reason was: {h['label']}.")
    for e in h["evidence"]:
        sources.append({"type": e["source_type"], "ref": e["source"], "when": e["when"], "kind": e["kind"]})

    dnd = rec["dnd"]
    if "dnd" in want and dnd["total_chargeable_days"]:
        tail = " so far (still counting)" if dnd["running"] else ""
        est = " This is an estimate until the next sailing is confirmed." if dnd["estimated"] else ""
        n_box = len({c["container"] for c in dnd["containers"] if c["chargeable"]})
        unit = "day(s)" if n_box <= 1 else "container-day(s)"   # days are added up over the containers
        across = "" if n_box <= 1 else f" across {n_box} containers"
        parts.append(f"Charges: {dnd['total_chargeable_days']} {unit} over the free time{across}, "
                     f"{_rm(dnd['total_amount'])}{tail}.{est}")
        for row in dnd["split"]:
            parts.append(f"Of these, {row['days']} {unit}, {_rm(row['amount'])}, are due to this hold ({row['label']}); "
                         f"{payer_phrase(row['payer'], export)}.")
        if dnd["unexplained_days"]:
            parts.append(f"{dnd['unexplained_days']} {unit}, {_rm(dnd['unexplained_amount'])}, are not explained by "
                         "the records we hold; we are checking them.")
        for c in dnd["containers"]:
            for src in c["sources"]:
                sources.append({"type": "calculation", "ref": f"{c['container']} {c['kind']}: {src}"})
        for c in _proc(ctx, "POL-01", "2.2") + _proc(ctx, "TAR-01", "1.2" if not export else "1.3"):
            sources.append(_cite(ctx, c))
    elif "dnd" in want:
        parts.append("There are no charges over the free time on this shipment so far.")

    if h["running"] or future or "documents" in want:
        docs = [c for c in _proc(ctx, h["procedure"], title_prefix="Documents required")]
        items = [_item(c.text) for c in docs]
        if items and not items[0].lower().startswith("no "):
            parts.append("To move this forward we need from you: " + "; ".join(items) + ".")
            sources += [_cite(ctx, c) for c in docs]
        elif "documents" in want:
            parts.append("We do not need any documents from you for this.")
            sources += [_cite(ctx, c) for c in docs[:1]]
    tell = _proc(ctx, h["procedure"], title_prefix="What to tell the customer")
    sources += [_cite(ctx, c) for c in tell[:1]]
    if not ctx.index:
        notes.append("procedure index not built: no procedure citations")
    notes.append(f"{job}: confidence {rec['confidence']}; cause {h['label']} ({h['procedure']}); "
                 f"payer per POL-01 3: {h['payer']}")
    notes += [f"{job}: {c}" for c in rec["conflicts"]]
    return " ".join(parts), sources, notes


def process(text: str, chat_party: str | None, ctx: Context) -> Outcome:
    want = intents(text)
    lang = language(text)
    notes = ["Customer wrote in Malay; the draft is in English, translate if needed."] if lang == "ms" else []
    pol02 = [_cite(ctx, c) for c in _proc(ctx, "POL-02", "1.1") + _proc(ctx, "POL-02", "1.2")]
    if not text.strip():
        return Outcome("Manual reply needed", want, [], "not a text message", notes=notes, language=lang)
    if INJECTION.search(text):
        return Outcome("Manual reply needed", want, [], "message tries to give the system instructions "
                       "(possible prompt injection); nothing in it was acted on", notes=notes, language=lang)
    jobs = ctx.ds.find(text)
    if chat_party is None:
        return Outcome("Pending review", want, jobs, "chat not linked to a customer: no shipment details",
                       NO_LINK, pol02, notes + ["Send only this fixed reply. An admin can link the chat after the "
                                                 "customer's account handler confirms it."], language=lang)
    owned = [j for j in jobs if ctx.ds.shipments[j].customer_party_id == chat_party]
    others = [j for j in jobs if j not in owned]
    if others:
        notes.append("Reference(s) not owned by this chat's customer, not answered: " + ", ".join(others))
    if not owned:
        if jobs or reference_like(text):
            return Outcome("Pending review", want, others, "reference not found for this customer", NOT_FOUND,
                           pol02, notes, language=lang)
        open_jobs = [j for j, s in ctx.ds.shipments.items() if s.customer_party_id == chat_party
                     and s.job.status in OPEN_STATUSES]
        notes.append(f"No reference given. This customer's open jobs: {', '.join(open_jobs) or 'none'}")
        return Outcome("Pending review", want, [], "no shipment reference in the message", ASK_REF, [], notes,
                       language=lang)

    paras, sources = [], []
    for j in owned[:3]:
        rec = ctx.record(j)
        serious = [c for c in rec["conflicts"] if MINOR_CONFLICT not in c]
        if rec["verdict"] != "cause" or not rec["main_cause"]:
            return Outcome("Manual reply needed", want, owned, f"{j}: not enough evidence to state a cause",
                           notes=notes + [f"{j}: " + m for m in rec["missing"][:3]], language=lang)
        if rec["confidence"] in ("low", "none"):
            return Outcome("Manual reply needed", want, owned, f"{j}: evidence for the cause is weak "
                           f"(confidence {rec['confidence']})", notes=notes, language=lang)
        if serious:
            return Outcome("Manual reply needed", want, owned, f"{j}: conflicting evidence",
                           notes=notes + [f"{j}: {c}" for c in serious], language=lang)
        p, src, n = job_paragraph(j, rec, want, ctx)
        paras.append(p)
        sources += src
        notes += n
    if len(owned) > 3:
        notes.append("Only the first 3 shipments answered: " + ", ".join(owned[3:]) + " left out")
    draft = "\n\n".join(["Thank you for your message."] + paras + [CLOSE])
    if TOKEN_RE.search(draft):  # a masked token in a customer reply: let a person write it
        return Outcome("Manual reply needed", want, owned, "draft would contain masked data", notes=notes,
                       language=lang)
    seen, uniq = set(), []
    for s in sources:
        key = (s["type"], s["ref"])
        if key not in seen:
            seen.add(key)
            uniq.append(s)
    return Outcome("Pending review", want, owned, "draft built from shipment evidence and procedures", draft,
                   uniq, notes, has_details=True, language=lang)


# --- optional model wording of a checked draft ------------------------------------------------------------
REF = re.compile(r"\b(?:IM|EX)\d{6}\b|\b[A-Z]{4}\d{7,8}\b")
PROMISE = re.compile(r"waive|waiver|refund|guarantee|promise|compensat|pengecualian|bayar balik|pulang(?:kan)? "
                     r"(?:wang|bayaran)|jamin|janji|pampasan", re.I)
NEGATED = re.compile(r"cannot|can not|unable|not able|tidak (?:dapat|boleh)|belum (?:dapat|boleh)", re.I)


def check_polish(reply: dict, draft: str, leaks=None) -> str:
    from ..llm import _numbers

    text = reply.get("reply") if isinstance(reply, dict) else None
    if not isinstance(text, str) or not text.strip():
        return "bad shape"
    if len(text) > len(draft) * 1.6 + 200:
        return "too long"
    if TOKEN_RE.search(text) or (leaks is not None and leaks(text)):
        return "masked or personal data in the reply"
    if _numbers(text) != _numbers(draft):
        extra, gone = sorted(_numbers(text) - _numbers(draft)), sorted(_numbers(draft) - _numbers(text))
        return f"numbers changed (added {extra[:2]}, dropped {gone[:2]})"
    if set(REF.findall(draft)) - set(REF.findall(text)):
        return "a job, container or B/L number was dropped"
    if set(REF.findall(text)) - set(REF.findall(draft)):
        return "a new reference was added"
    if PROMISE.search(text) and not (PROMISE.search(draft) and NEGATED.search(text)):
        return "promise or waiver wording"
    return ""


def polish(o: Outcome, ctx: Context, ref: str = "", trace: str = "") -> Outcome:
    """Let the cloud model reword a checked draft (and write it in Malay for a Malay message). The template
    draft is the fallback for any problem; both texts are kept for the reviewer."""
    if ctx.llm is None or not o.draft or not o.has_details:
        return o
    import json

    from ..prompts import DRAFT

    user = json.dumps({"draft": o.draft, "language": o.language}, ensure_ascii=False)
    c = ctx.llm.run(DRAFT, user, lambda r: check_polish(r, o.draft, ctx.leaks), "draft", ref, trace)
    if c.reply is None:
        o.notes.append(f"Model wording not used ({c.reason}); this is the checked template draft.")
        return o
    o.notes.append(f"Wording by the cloud model ({DRAFT.id}), checked: same numbers and references, no promises. "
                   "Template draft for comparison:\n" + o.draft)
    o.draft = c.reply["reply"].strip()
    if o.language == "ms":
        o.notes = [n for n in o.notes if not n.startswith("Customer wrote in Malay")]
    return o
