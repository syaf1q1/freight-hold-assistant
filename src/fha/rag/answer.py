"""Answer a procedure question with citations (document, section, page, link) plus similar closed cases.

Procedures are the rule; closed cases are shown separately as history, never as rules or as evidence for a
current shipment. Bad-practice and incomplete cases are labelled so staff do not copy them.
The answer is extractive by default (the cited procedure text itself). A cloud model may word it, but every
sentence it writes must carry citation numbers we gave it, or the extractive answer is used.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from urllib.parse import quote

from .chunks import Chunk
from ..prompts import RAG
from .glossary import expand
from .index import Index

NO_MATCH = 0.40          # cosine of the hybrid top hit below this: "no matching procedure" (tools/rag_eval.py)
NO_CASE = 0.35
NO_MATCH_KEYWORD = 6.0  # BM25 cut-off when embeddings are down (keyword-only fallback, tools/rag_eval.py)
SAME_DOC, OTHER_DOC = 0.10, 0.03  # how far below the top score an extract may be and still be cited
PROMPT_VERSION = RAG.id
NO_ANSWER_TEXT = ("The procedures found do not answer this question. The closest extracts are listed below; "
                  "check them before relying on them, or ask a supervisor.")


def link(base_url: str, c: Chunk) -> str:
    folder = "procedures" if c.kind == "procedure" else "cases"
    return f"{base_url.rstrip('/')}/docs/{folder}/{quote(c.file)}#page={c.page}"


@dataclass
class CaseHit:
    case: str
    score: float
    closed: str
    direction: str
    sections: dict
    link: str
    warnings: list[str] = field(default_factory=list)


@dataclass
class RagAnswer:
    question: str
    masked_question: str
    found: bool
    answer: str
    citations: list[dict]
    cases: list[CaseHit]
    used_model: bool = False
    model_reason: str = ""
    degraded: str = ""      # set when the search ran keyword-only
    no_answer: bool = False # the model read the extracts and found they do not answer the question


def _case_hits(idx: Index, query: str, qvec, base_url: str, k: int = 3) -> list[CaseHit]:
    hits = idx.search(query, qvec, mode="hybrid", kind="case", k=120)
    best: dict[str, float] = {}
    for c, s in hits:
        if c.section not in ("1", "2", "3"):  # match on the problem, not on how it ended
            continue
        best[c.doc] = max(best.get(c.doc, -1), s)
    out = []
    for doc, score in sorted(best.items(), key=lambda x: -x[1])[:k]:
        if score < NO_CASE:
            continue
        secs = {c.section: c for c in idx.chunks if c.doc == doc}
        meta = next(iter(secs.values())).meta
        warn = []
        if meta.get("bad_practice"):
            warn.append(f"Bad practice, do not repeat ({meta['supervisor_note'].replace('Supervisor note: ', '')})")
        if meta.get("incomplete"):
            warn.append("Incomplete record: " + ", ".join(secs[s].section_title for s in meta["incomplete"] if s in secs)
                        + " not filled in")
        out.append(CaseHit(case=doc, score=round(score, 3), closed=meta.get("closed_date", ""),
                           direction=meta.get("direction", ""),
                           sections={s: c.text for s, c in sorted(secs.items()) if s in ("1", "3", "4", "5")},
                           link=link(base_url, secs.get("3", next(iter(secs.values())))), warnings=warn))
    return out


def answer(question: str, idx: Index, embed, mask, base_url: str, llm=None, k: int = 4) -> RagAnswer:
    """embed(list[str]) -> vectors; mask(str) -> masked str; llm: fha.llm.LLMClient or None."""
    mq = mask(question)
    query = expand(mq)  # Malay freight words get their English terms appended
    degraded = ""
    try:
        qvec = embed([query])[0]
    except Exception as e:  # embedding service down or slow: answer from keyword search, and say so
        qvec, degraded = None, f"keyword search only (semantic search unavailable: {type(e).__name__})"
    hits = idx.search(query, qvec, mode="hybrid", kind="procedure", k=8)
    cases = _case_hits(idx, query, qvec, base_url) if qvec is not None else []
    cut = NO_MATCH if qvec is not None else NO_MATCH_KEYWORD
    if not hits or hits[0][1] < cut:
        return RagAnswer(question, mq, False, "No matching procedure was found for this question.", [], cases,
                         degraded=degraded)
    # keep the top document's best items, plus any other document that scores close to it
    top = hits[0][1]
    if qvec is None:  # BM25 scores: only the top document, items within 30% of the best
        keep = [(c, s) for c, s in hits if c.doc == hits[0][0].doc and s >= 0.7 * top][:k]
    else:
        keep = [(c, s) for c, s in hits
                if s >= top - (SAME_DOC if c.doc == hits[0][0].doc else OTHER_DOC)][:k]
    cites = [{"n": i + 1, "doc": c.doc, "version": c.version, "title": c.title, "section": c.section,
              "section_title": c.section_title, "page": c.page, "link": link(base_url, c), "text": c.text,
              "score": round(s, 3)} for i, (c, s) in enumerate(keep)]
    extractive = " ".join(f"{_strip_prefix(c['text'])} [{c['n']}]" for c in cites)
    ans = RagAnswer(question, mq, True, extractive, cites, cases, degraded=degraded)
    if llm is not None:
        _model_answer(ans, llm)
    return ans


def _strip_prefix(text: str) -> str:
    return re.sub(r"^.*? - \d+\.\d+\s+", "", text)


def check_cited(text: str, n: int) -> str:
    if text.strip() == "NO_ANSWER":
        return ""  # a valid, final reply: the extracts do not answer the question (no retry; cached)
    sentences = [s for s in re.split(r"(?<=[.!?\]])\s+(?=[A-Z])", text.strip()) if s.strip()]
    for s in sentences:
        refs = [int(x) for x in re.findall(r"\[(\d+)\]", s)]
        if not refs:
            return "sentence without citation"
        if any(r < 1 or r > n for r in refs):
            return "citation number not given"
    return ""


def _model_answer(ans: RagAnswer, llm, trace: str = "") -> None:
    facts = {"question": ans.masked_question,
             "extracts": [{"n": c["n"], "source": f"{c['doc']} v{c['version']} section {c['section']} page {c['page']}",
                           "text": c["text"]} for c in ans.citations]}

    def check(reply: dict) -> str:
        text = reply.get("answer", "") if isinstance(reply, dict) else ""
        return check_cited(text, len(ans.citations)) if isinstance(text, str) and text.strip() else "bad shape"

    c = llm.run(RAG, json.dumps(facts, ensure_ascii=False), check, "rag", "", trace)
    if c.reply is not None and c.reply["answer"].strip() != "NO_ANSWER":
        ans.answer, ans.used_model = c.reply["answer"], True
    elif c.reply is not None:
        # the closest extracts are on-topic words but not an answer (e.g. an in-domain question no procedure
        # covers): say so rather than present them as the answer; the extracts stay listed for checking
        ans.no_answer = True
        ans.answer = NO_ANSWER_TEXT
    ans.model_reason = "model found no answer" if ans.no_answer else (c.reason or "ok")


def render(ans: RagAnswer) -> str:
    out = [f"Q: {ans.masked_question}", ""] + ([f"[{ans.degraded}]"] if ans.degraded else []) + [ans.answer]
    for c in ans.citations:
        out.append(f"[{c['n']}] {c['doc']} v{c['version']} {c['title']}, section {c['section']} "
                   f"({c['section_title']}), page {c['page']}: {c['link']}")
    out.append("")
    if ans.cases:
        out.append("Similar closed cases (how it was handled before; history only, not rules and not evidence "
                   "for a current shipment):")
        for h in ans.cases:
            out.append(f"- {h.case} ({h.direction}, closed {h.closed}): {h.link}")
            for s in ("3", "4", "5"):
                if s in h.sections:
                    out.append(f"    {h.sections[s][:200]}")
            for w in h.warnings:
                out.append(f"    WARNING: {w}")
    else:
        out.append("No matching closed case.")
    return "\n".join(out)
