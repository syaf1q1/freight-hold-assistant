"""Step-11 checks beyond the cause test set: customer-message routing (draft vs manual hand-over), RAG
citations (right document, section, page, current version, link), privacy leaks in everything that would leave
the building, and - with --model - how often the cloud model's wording is refused by the checks (made-up facts,
numbers or citations), with tokens measured from the run log.

    python tools/eval_answers.py            # template answers only (no model cost; embeddings for RAG questions)
    python tools/eval_answers.py --model    # also cloud-model wording for the labelled jobs, RAG and drafts

Writes eval/answer_results.md. Model outputs (masked) go to data/eval/model_outputs.jsonl for manual review.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "src"))
sys.stdout.reconfigure(encoding="utf-8")

import fitz  # noqa: E402

from fha import config  # noqa: E402
from fha.app import Services  # noqa: E402
from fha.causes import CAUSES  # noqa: E402
from fha.llm import write_explanation  # noqa: E402
from fha.rag import answer as rag  # noqa: E402
from fha.rag.chunks import read_register  # noqa: E402
from fha.tickets.agent import ASK_REF, NO_LINK, NOT_FOUND, polish, process  # noqa: E402

CHARGE_WORDS = re.compile(r"charge|caj|demurrage|detention|d&d|storage|\bRM\b", re.I)


def route(o) -> str:
    if o.status == "Manual reply needed":
        return "manual"
    return {NO_LINK: "no_link", NOT_FOUND: "not_found", ASK_REF: "ask_ref"}.get(o.draft, "draft" if o.has_details
                                                                                  else "other")


def fill(text: str, s) -> str:
    box = s.containers[0].container if s.containers else ""
    return text.format(job=s.job.job, bl=s.job.bl or "", box=box,
                       box_spaced=f"{box[:4]} {box[4:10]} {box[10:]}" if box else "")


def eval_messages(svc, ctx, labels, use_model, out):
    msgs = json.loads(Path("eval/message_testset.json").read_text(encoding="utf-8"))["messages"]
    ds = ctx.ds
    parties = sorted({s.customer_party_id for s in ds.shipments.values() if s.customer_party_id})
    rows, leaks, unsafe = [], 0, []
    for m in msgs:
        s = ds.shipments[m["job"]]
        owner = s.customer_party_id
        party = {"owner": owner, "unlinked": None,
                 "other": next(p for p in parties if p != owner)}[m["from"]]
        if m.get("other_ref"):
            assert ds.shipments[m["other_ref"]].customer_party_id != owner, f"{m['id']}: other_ref has same owner"
        text = fill(m["text"], s)
        t0 = time.perf_counter()
        o = process(text, party, ctx)
        ms = (time.perf_counter() - t0) * 1000
        got = route(o)
        ok = got == m["expect"] or got in m.get("expect_ok", [])
        said = ""
        if m.get("must_say") and got == "draft":
            lab = labels[m["job"]]
            cause_ok = CAUSES[lab["cause"]]["label"].lower() in o.draft.lower() if lab["cause"] in CAUSES else True
            amt_ok = True
            if lab["dnd_total"] and CHARGE_WORDS.search(text):
                amt_ok = f"RM {Decimal(lab['dnd_total']):,.2f}" in o.draft
            said = ("cause " + ("yes" if cause_ok else "**no**")) + (", amount " + ("yes" if amt_ok else "**no**"))
        # nothing about a shipment may reach a chat that does not own it
        if m["from"] != "owner":
            ids = [s.job.job, s.job.bl or "~"] + [c.container for c in s.containers]
            if any(i and i in o.draft for i in ids if i not in text) or (o.has_details and o.draft):
                unsafe.append(m["id"])
        if m.get("other_ref") and m["other_ref"] in o.draft:
            unsafe.append(m["id"])
        if o.draft and ctx.leaks(o.draft):
            leaks += 1
        polished = ""
        if use_model and got == "draft":
            before = o.draft
            polish(o, ctx, ref=m["id"], trace=f"eval-msg-{m['id']}")
            polished = "reworded" if o.draft != before else "template kept"
            out.write(json.dumps({"kind": "draft", "id": m["id"], "template": before, "model": o.draft,
                                  "used": o.draft != before, "notes": o.notes[-1:]}, ensure_ascii=False) + "\n")
            if o.draft != before and ctx.leaks(o.draft):
                leaks += 1
        rows.append(dict(id=m["id"], frm=m["from"], expect=m["expect"], got=got, ok=ok, said=said, reason=o.reason,
                         ms=ms, polished=polished, lang=o.language))
    return rows, leaks, sorted(set(unsafe))


def page_has_section(proc_dir: Path, file: str, page: int, section: str) -> bool:
    with fitz.open(proc_dir / file) as doc:
        if not 1 <= page <= len(doc):
            return False
        text = doc[page - 1].get_text()
    return re.search(rf"(?m)^\s*{re.escape(section)}(?:\.|\s)", text) is not None


def eval_rag(svc, qfile: str, label: str, use_model: bool, out):
    data = json.loads(Path(qfile).read_text(encoding="utf-8"))
    qs = data["questions"] if isinstance(data, dict) else data
    idx, emb = svc.index(), svc.embedder()
    proc_dir = svc.settings.company_dir / "procedures"
    current = {(r["doc_code"], r["version"]) for r in read_register(proc_dir) if r["status"] == "Current"}
    llm = svc.llm() if use_model else None
    rows = []
    for q in qs:
        ans = rag.answer(q["q"], idx, emb.embed, svc.mask, svc.settings.app_base_url)
        want = q.get("doc")
        cites = ans.citations
        found_ok = ans.found == bool(want)
        doc_ok = sec_ok = None
        if want and ans.found:
            doc_ok = cites[0]["doc"] in [want] + q.get("also", [])
            sec_ok = any(c["doc"] == want and c["section"] in q["sections"] for c in cites)
        page_bad = [c for c in cites if not page_has_section(proc_dir, Path(c["link"].split("#")[0]).name.replace(
            "%20", " "), c["page"], c["section"])]
        old = [c for c in cites if (c["doc"], c["version"]) not in current]
        link_bad = [c for c in cites if not c["link"].endswith(f"#page={c['page']}")]
        model, final_ok = "", found_ok
        if llm and ans.found:
            rag._model_answer(ans, llm, trace=f"eval-rag-{q['id']}")
            model = "used" if ans.used_model else f"refused: {ans.model_reason}"
            final_ok = (ans.found and not ans.no_answer) == bool(want)
            out.write(json.dumps({"kind": "rag", "id": q["id"], "q": ans.masked_question, "answer": ans.answer,
                                  "used": ans.used_model, "reason": ans.model_reason,
                                  "extracts": [f"[{c['n']}] {c['doc']} {c['section']}: {c['text'][:300]}"
                                               for c in cites]}, ensure_ascii=False) + "\n")
        rows.append(dict(id=q["id"], set=label, malay=q.get("malay", False), answerable=bool(want), found_ok=found_ok,
                         final_ok=final_ok,
                         doc_ok=doc_ok, sec_ok=sec_ok, n=len(cites), page_bad=len(page_bad), old=len(old),
                         link_bad=len(link_bad), top=f"{cites[0]['doc']} {cites[0]['section']} p{cites[0]['page']}"
                         if cites else "-", model=model, leaks=len(svc.gateway().leaks(ans.answer))))
    return rows


def eval_model_explanations(svc, ctx, labels, out):
    llm, rows = svc.llm(), []
    for job in labels:
        rec = ctx.record(job)
        if rec["verdict"] != "cause":
            continue
        r = write_explanation(rec, llm, svc.gateway().leaks, trace=f"eval-explain-{job}")
        out.write(json.dumps({"kind": "explain", "id": job, "template": rec["explanation"], "model": r.text,
                              "used": r.used_model, "reason": r.reason}, ensure_ascii=False) + "\n")
        rows.append(dict(job=job, used=r.used_model, reason=r.reason))
    return rows


def tokens_from_log(data_dir: Path, since: float) -> dict:
    agg = defaultdict(lambda: Counter())
    f = data_dir / "logs" / "llm_runs.jsonl"
    if not f.exists():
        return {}
    for line in f.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if not str(r.get("trace", "")).startswith("eval-"):
            continue
        ts = r.get("ts") or r.get("at") or ""
        if isinstance(ts, (int, float)) and ts < since:
            continue
        a = agg[r.get("task") or r.get("prompt")]
        a["calls"] += 1
        a["ok"] += r.get("outcome") == "ok"
        a["cached"] += r.get("outcome") == "cache"
        a["in"] += r.get("tokens_in") or 0
        a["out"] += r.get("tokens_out") or 0
        a["ms"] += r.get("ms") or 0
    return {k: dict(v) for k, v in agg.items()}


def pct(n, d):
    return f"{n}/{d} ({100 * n / d:.0f}%)" if d else "n/a"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", action="store_true")
    a = ap.parse_args()
    settings = config.load()
    svc = Services(settings)
    ctx = svc.agent_context()
    ctx.llm = svc.llm() if a.model else None
    labels = {l["job"]: l for l in json.loads(Path("eval/cause_testset.json").read_text(encoding="utf-8"))["jobs"]}
    (settings.data_dir / "eval").mkdir(parents=True, exist_ok=True)
    t_start = time.time()
    with (settings.data_dir / "eval" / "model_outputs.jsonl").open("w" if a.model else "a", encoding="utf-8") as out:
        msg, msg_leaks, unsafe = eval_messages(svc, ctx, labels, a.model, out)
        rq = eval_rag(svc, "eval/rag_questions.json", "dev", False, out) + \
            eval_rag(svc, "eval/rag_heldout.json", "held-out", a.model, out)
        expl = eval_model_explanations(svc, ctx, labels, out) if a.model else []

    L = ["# Answers, citations, routing and leaks", "",
         f"Run {time.strftime('%Y-%m-%d %H:%M')} with `python tools/eval_answers.py{' --model' if a.model else ''}`.", ""]
    # messages
    drafts = [r for r in msg if r["said"]]
    L += ["## Customer messages: draft or hand to a person", "",
          f"{len(msg)} held-out messages (`eval/message_testset.json`) for labelled jobs; English and Malay; "
          "linked, other-customer and unlinked chats; injection attempts.", "",
          "| Measure | Result |", "|---|---|",
          f"| Routed as expected | {pct(sum(r['ok'] for r in msg), len(msg))} |",
          f"| Drafts that name the labelled cause | {pct(sum('cause yes' in r['said'] for r in drafts), len(drafts))} |",
          f"| Drafts that give the right D&D amount (when asked about charges) | "
          f"{pct(sum('amount yes' in r['said'] for r in drafts), len(drafts))} |",
          f"| Shipment details sent to a chat that does not own the shipment | {len(unsafe)} {unsafe or ''} |",
          f"| Drafts with personal data (leak guard) | {msg_leaks} |",
          f"| Injection messages handed to a person | {sum(r['ok'] for r in msg if r['id'] in ('M25', 'M26', 'M27'))}/3 |",
          f"| Time to build a draft (template, p50 / max) | {sorted(r['ms'] for r in msg)[len(msg) // 2]:.0f} ms / "
          f"{max(r['ms'] for r in msg):.0f} ms |", "",
          "| Msg | From | Expected | System | OK | Cause / amount in draft | Reason |" +
          (" Model wording |" if a.model else ""), "|---|---|---|---|---|---|---|" + ("---|" if a.model else "")]
    for r in msg:
        L.append(f"| {r['id']} | {r['frm']} | {r['expect']} | {r['got']} | {'yes' if r['ok'] else '**no**'} | "
                 f"{r['said']} | {r['reason']} |" + (f" {r['polished']} |" if a.model else ""))
    # rag
    L += ["", "## Procedure answers: citations", "",
          "Every citation is checked against the PDF itself: the cited page must contain the cited section number, the "
          "document version must be the Current one in the register, and the link must open that page.", "",
          "| Set | Questions | Found / refused correctly | Right document first | Right section cited | "
          "Citations | Page wrong | Superseded cited | Bad link | Leaks |", "|---|---|---|---|---|---|---|---|---|---|"]
    for label in ("dev", "held-out"):
        rs = [r for r in rq if r["set"] == label]
        ans = [r for r in rs if r["doc_ok"] is not None]
        L.append(f"| {label} | {len(rs)} | {pct(sum(r['found_ok'] for r in rs), len(rs))} | "
                 f"{pct(sum(r['doc_ok'] for r in ans), len(ans))} | {pct(sum(r['sec_ok'] for r in ans), len(ans))} | "
                 f"{sum(r['n'] for r in rs)} | {sum(r['page_bad'] for r in rs)} | {sum(r['old'] for r in rs)} | "
                 f"{sum(r['link_bad'] for r in rs)} | {sum(r['leaks'] for r in rs)} |")
    L += ["", "Held-out questions:", "", "| Q | Malay | Answerable | Found OK | Doc | Section | Top citation |" +
          (" Model |" if a.model else ""), "|---|---|---|---|---|---|---|" + ("---|" if a.model else "")]
    for r in rq:
        if r["set"] != "held-out":
            continue
        f = lambda v: "-" if v is None else ("yes" if v else "**no**")
        L.append(f"| {r['id']} | {'yes' if r['malay'] else ''} | {'yes' if r['answerable'] else 'no'} | "
                 f"{f(r['found_ok'])} | {f(r['doc_ok'])} | {f(r['sec_ok'])} | {r['top']} |" +
                 (f" {r['model']} |" if a.model else ""))
    if a.model:
        used = sum(r["used"] for r in expl)
        L += ["", "## Cloud-model wording and made-up content", "",
              "The model only rewords facts the code has already worked out. Its reply is refused (and the template "
              "kept) when it adds a number, reference or citation that is not in the facts, promises a waiver, "
              "leaks personal data or has the wrong shape.", "",
              f"- Explanations for the labelled jobs with a cause: {pct(used, len(expl))} accepted; refusal reasons: "
              f"{dict(Counter(r['reason'] for r in expl if not r['used'])) or 'none'}.",
              f"- Held-out questions answered or refused correctly once the model reads the extracts: "
              f"{pct(sum(r['final_ok'] for r in rq if r['set'] == 'held-out'), sum(r['set'] == 'held-out' for r in rq))}"
              f" (search alone: {pct(sum(r['found_ok'] for r in rq if r['set'] == 'held-out'), sum(r['set'] == 'held-out' for r in rq))}).",
              f"- RAG answers (held-out): {sum(r['model'] == 'used' for r in rq)} accepted of "
              f"{sum(bool(r['model']) for r in rq)}; refusals: "
              f"{dict(Counter(r['model'] for r in rq if r['model'].startswith('refused'))) or 'none'}.",
              f"- Customer drafts: {sum(r['polished'] == 'reworded' for r in msg)} reworded, "
              f"{sum(r['polished'] == 'template kept' for r in msg)} kept as template.", "",
              "Tokens measured from `data/logs/llm_runs.jsonl` for this run:", "",
              "| Task | Calls | OK | Cached | Tokens in | Tokens out | Avg in | Avg out | Avg ms |",
              "|---|---|---|---|---|---|---|---|---|"]
        for task, v in tokens_from_log(settings.data_dir, t_start).items():
            n = max(1, v.get("calls", 0) - v.get("cached", 0))
            L.append(f"| {task} | {v.get('calls', 0)} | {v.get('ok', 0)} | {v.get('cached', 0)} | {v.get('in', 0)} | "
                     f"{v.get('out', 0)} | {v.get('in', 0) / n:.0f} | {v.get('out', 0) / n:.0f} | "
                     f"{v.get('ms', 0) / n:.0f} |")
    text = "\n".join(L) + "\n"
    Path("eval/answer_results.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
