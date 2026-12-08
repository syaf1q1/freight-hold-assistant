"""Score the cause answers (data/clean/answers_masked.json, made by `python -m fha explain`) against the held-out
labels in eval/cause_testset.json. Prints a table and writes eval/cause_results.md. No personal data: job numbers,
cause keys, source file names and amounts only.

    python tools/eval_causes.py [--answers path] [--out eval/cause_results.md]
"""
from __future__ import annotations

import argparse
import json
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NO_CAUSE = {"none", "insufficient"}


def score(label: dict, ans: dict) -> dict:
    got = ans["main_cause"]["cause"] if ans["verdict"] == "cause" else "not_enough_evidence"
    ok_set = {label["cause"], *label.get("also_ok", [])}
    if got == "not_enough_evidence":
        cause_ok = bool(ok_set & NO_CAUSE)
    else:
        cause_ok = got in ok_set
    invented = got != "not_enough_evidence" and label["cause"] in NO_CAUSE and not cause_ok
    cited = [e["source"] for e in (ans["main_cause"] or {}).get("evidence", [])] if got != "not_enough_evidence" else []
    want = label.get("evidence", [])
    ev_ok = None
    if want and label["cause"] not in NO_CAUSE:
        ev_ok = cause_ok and any(w in c for w in want for c in cited)
    trap_src = [c for c in cited for n in label.get("not_evidence", []) if n in c]
    trap_cause = got in label.get("not_cause", [])
    other = {h["cause"] for h in ans.get("other_holds", [])}
    held_ok = all(h in other or h == got for h in label.get("also_held", []))
    calc = Decimal(str((ans.get("dnd") or {}).get("total_amount") or 0))
    dnd_ok = abs(calc - Decimal(str(label["dnd_total"]))) <= 1
    split = (ans.get("dnd") or {}).get("split") or []
    split_ok = None
    if calc > 0 and got != "not_enough_evidence":
        split_ok = any(s["cause"] == got for s in split)
    return dict(job=label["job"], want=label["cause"], got=got, conf=ans.get("confidence", ""), cause_ok=cause_ok,
                invented=invented, ev_ok=ev_ok, trap=bool(trap_src or trap_cause), held_ok=held_ok, dnd_ok=dnd_ok,
                calc=calc, billed=label["dnd_total"], split_ok=split_ok, unexplained=(ans.get("dnd") or {}).get(
                    "unexplained_amount", "0"), conflicts=len(ans.get("conflicts") or []), note=label.get("note", ""))


def pct(n, d):
    return f"{n}/{d} ({100 * n / d:.0f}%)" if d else "n/a"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--answers", default=str(ROOT / "data" / "clean" / "answers_masked.json"))
    ap.add_argument("--out", default=str(ROOT / "eval" / "cause_results.md"))
    a = ap.parse_args()
    labels = json.loads((ROOT / "eval" / "cause_testset.json").read_text(encoding="utf-8"))["jobs"]
    answers = json.loads(Path(a.answers).read_text(encoding="utf-8"))
    rows = [dict(score(l, answers[l["job"]]), set=l.get("set", "test")) for l in labels]
    by_job = {l["job"]: l for l in labels}

    def summary(rs):
        has = [r for r in rs if r["want"] not in NO_CAUSE]
        no = [r for r in rs if r["want"] in NO_CAUSE]
        ev = [r for r in rs if r["ev_ok"] is not None]
        sp = [r for r in rs if r["split_ok"] is not None]
        tr = [r for r in rs if by_job[r["job"]].get("not_evidence") or by_job[r["job"]].get("not_cause")]
        hd = [r for r in rs if by_job[r["job"]].get("also_held")]
        return [pct(sum(r["cause_ok"] for r in rs), len(rs)), pct(sum(r["cause_ok"] for r in has), len(has)),
                pct(sum(r["cause_ok"] for r in no), len(no)), str(sum(r["invented"] for r in rs)),
                pct(sum(r["ev_ok"] for r in ev), len(ev)), f"{sum(r['trap'] for r in rs)} of {len(tr)}",
                pct(sum(r["held_ok"] for r in hd), len(hd)), pct(sum(r["dnd_ok"] for r in rs), len(rs)),
                pct(sum(r["split_ok"] for r in sp), len(sp))]

    names = ["Correct primary cause (all jobs)", "... jobs that have a cause",
             "... jobs with no cause to give ('not enough evidence' expected)", "Invented cause where there is none",
             "Right evidence cited (cause right and a key source cited)",
             "Wrong source or trap cause used (trap jobs)", "Second hold also listed",
             "D&D total equal to carrier bill (within RM 1)", "D&D split names the main cause"]
    sets = [s for s in ("test", "confirm") if any(r["set"] == s for r in rows)]
    cols = {s: summary([r for r in rows if r["set"] == s]) for s in sets}
    head = {"test": f"Test set ({sum(r['set'] == 'test' for r in rows)} jobs)",
            "confirm": f"Confirmation set ({sum(r['set'] == 'confirm' for r in rows)} jobs)"}
    lines = ["# Cause test set results", "",
             f"Labels in `eval/cause_testset.json` ({sum(r['job'].startswith('IM') for r in rows)} imports, "
             f"{sum(r['job'].startswith('EX') for r in rows)} exports). Answers from `{Path(a.answers).name}`.", "",
             "| Measure | " + " | ".join(head[s] for s in sets) + " |", "|---|" + "---|" * len(sets)]
    for i, n in enumerate(names):
        lines.append(f"| {n} | " + " | ".join(cols[s][i] for s in sets) + " |")
    lines += ["", "| Set | Job | Expected | System | Conf. | Cause | Evidence | Trap hit | D&D calc / bill | Note |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        mark = lambda v: "-" if v is None else ("yes" if v else "**no**")
        lines.append(f"| {r['set']} | {r['job']} | {r['want']} | {r['got']} | {r['conf']} | {mark(r['cause_ok'])} | "
                     f"{mark(r['ev_ok'])} | {'**yes**' if r['trap'] else 'no'} | {r['calc']} / {r['billed']}"
                     f"{'' if r['dnd_ok'] else ' **diff**'} | {r['note']} |")
    text = "\n".join(lines) + "\n"
    Path(a.out).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
