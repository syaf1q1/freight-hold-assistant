"""Compare keyword (BM25), semantic and hybrid retrieval on our own test questions (eval/rag_questions.json).

Reports, per mode: document hit@1 and hit@3, section hit@1 and hit@3, mean reciprocal rank of the right
document, and how well the "no matching procedure" threshold separates answerable questions from
off-topic ones. Writes eval/rag_results.md. Questions are masked before they are embedded, as in `ask`.

    python tools/rag_eval.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fha.__main__ import _embedder, _gateway  # noqa: E402
from fha.rag import answer as rag  # noqa: E402
from fha.rag.glossary import expand  # noqa: E402
from fha.rag.index import Index  # noqa: E402

# (label, search mode, add the Malay glossary terms to the query)
MODES = (("keyword", "keyword", False), ("semantic", "semantic", False), ("hybrid", "hybrid", False),
         ("keyword + glossary", "keyword", True), ("hybrid + glossary", "hybrid", True))


def doc_ok(q, c):
    return c.doc == q["doc"] or c.doc in q.get("also", [])


def main() -> int:
    qs = json.loads((ROOT / "eval" / "rag_questions.json").read_text(encoding="utf-8"))
    gw, _, _, _, data_dir = _gateway(no_local=True)
    idx = Index.load(data_dir / "index")
    emb = _embedder(data_dir)
    masked = [gw.mask_text(q["q"], use_local_model=False).text for q in qs]
    vecs = emb.embed(masked)
    gvecs = emb.embed([expand(m) for m in masked])

    rows = {m[0]: [] for m in MODES}
    for q, mq, v0, gv in zip(qs, masked, vecs, gvecs):
        for m, mode, gl in MODES:
            hits = idx.search(expand(mq) if gl else mq, gv if gl else v0, mode=mode, kind="procedure", k=10)
            top = hits[0][1] if hits else 0.0
            if q["doc"] is None:
                rows[m].append({"id": q["id"], "answerable": False, "top": top,
                                "got": f"{hits[0][0].doc} {hits[0][0].section}" if hits else "-"})
                continue
            docs = [c for c, _ in hits]
            drank = next((i + 1 for i, c in enumerate(docs) if doc_ok(q, c)), None)
            srank = next((i + 1 for i, c in enumerate(docs) if c.doc == q["doc"] and c.section in q["sections"]),
                         None)
            rows[m].append({"id": q["id"], "answerable": True, "top": top, "drank": drank, "srank": srank,
                            "malay": q["id"][0] in "MH", "heldout": q.get("heldout", False),
                            "got": f"{docs[0].doc} {docs[0].section}" if docs else "-"})

    def rate(rs, f):
        return f"{sum(1 for r in rs if f(r))}/{len(rs)}"

    out = ["# Retrieval comparison: keyword vs semantic vs hybrid", "",
           f"{sum(1 for q in qs if q['doc'])} answerable questions "
           f"({sum(1 for q in qs if q['id'][0] in 'MH')} in Malay, of which "
           f"{sum(1 for q in qs if q.get('heldout'))} held out from the glossary) and "
           f"{sum(1 for q in qs if not q['doc'])} off-topic questions, written by us, in `eval/rag_questions.json`. "
           "The held-out Malay questions were written before the glossary, but the glossary author had seen "
           "them, so treat that column as a sanity check rather than a blind test. "
           "Only current procedure versions are indexed. Embeddings: "
           f"`{emb.model}`. Questions are masked before they are embedded.", "",
           "| Mode | Doc hit@1 | Doc hit@3 | Section hit@1 | Section hit@3 | Doc MRR | English doc hit@1 "
           "| Malay doc hit@1 | Held-out Malay doc hit@1 |",
           "|---|---|---|---|---|---|---|---|---|"]
    for m, _, _ in MODES:
        a = [r for r in rows[m] if r["answerable"]]
        mrr = sum(1 / r["drank"] for r in a if r["drank"]) / len(a)
        out.append(f"| {m} | {rate(a, lambda r: r['drank'] == 1)} | {rate(a, lambda r: r['drank'] and r['drank'] <= 3)}"
                   f" | {rate(a, lambda r: r['srank'] == 1)} | {rate(a, lambda r: r['srank'] and r['srank'] <= 3)}"
                   f" | {mrr:.2f} | {rate([r for r in a if not r['malay']], lambda r: r['drank'] == 1)}"
                   f" | {rate([r for r in a if r['malay']], lambda r: r['drank'] == 1)}"
                   f" | {rate([r for r in a if r['heldout']], lambda r: r['drank'] == 1)} |")

    # no-match threshold on the semantic cosine (hybrid uses the same score)
    sem = rows["hybrid + glossary"]
    pos = sorted(r["top"] for r in sem if r["answerable"])
    neg = sorted(r["top"] for r in sem if not r["answerable"])
    out += ["", "## 'No matching procedure' threshold", "",
            f"Top cosine score, answerable questions: min {pos[0]:.3f}, median {pos[len(pos) // 2]:.3f}. "
            f"Off-topic questions: max {neg[-1]:.3f}, median {neg[len(neg) // 2]:.3f}.", "",
            "| Threshold | Answerable answered | Off-topic refused |", "|---|---|---|"]
    for t in (0.25, 0.30, 0.35, 0.38, 0.40, 0.42, 0.45):
        out.append(f"| {t:.2f}{' (used)' if abs(t - rag.NO_MATCH) < 1e-9 else ''} | "
                   f"{sum(1 for s in pos if s >= t)}/{len(pos)} | {sum(1 for s in neg if s < t)}/{len(neg)} |")
    out += ["", "The score is the cosine of the hybrid top hit, so a question is answered only when the best fused "
            "result is also semantically close. The cut-off sits in the gap between the highest off-topic score and "
            "the lowest answerable score. It was set on this same question set, so it is a starting value to watch "
            "in the logs, not a proven one."]
    kw_neg = [r for r in rows["keyword + glossary"] if not r["answerable"]]
    out += ["", f"Keyword search has no comparable cut-off: {sum(1 for r in kw_neg if r['top'] > 0)}/{len(kw_neg)} "
            "off-topic questions still return a procedure because they share a word with it.", "",
            "## Per question (rank of the right document / right section; '-' = not in top 10)", "",
            "| Q | " + " | ".join(m[0] for m in MODES) + " | Hybrid + glossary top hit | Cosine |",
            "|---|---|---|---|---|---|---|---|"]
    for i, q in enumerate(qs):
        cells = []
        for m, mode, _ in MODES:
            r = rows[m][i]
            cells.append(("refused" if r["top"] < rag.NO_MATCH else "answered") if not r["answerable"] and mode != "keyword" else
                         (("answered" if r["top"] > 0 else "refused") if not r["answerable"] else f"{r['drank'] or '-'} / {r['srank'] or '-'}"))
        h = rows["hybrid + glossary"][i]
        out.append(f"| {q['id']} | " + " | ".join(cells) + f" | {h['got']} | {h['top']:.3f} |")
    text = "\n".join(out) + "\n"
    (ROOT / "eval" / "rag_results.md").write_text(text, encoding="utf-8")
    print(text)
    print(f"embedding tokens this run: {emb.tokens_used}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
