"""Blind labelling view for the cause test set (step 11).

Prints, for one job, only the masked raw evidence: when, which source, the masked text and raw field values.
It hides what the system concluded (event kind, category, party, cause, D&D split), so the person labelling
decides the cause from the evidence and is not steered by the answer being tested.

    python tools/label_view.py --sample          # print the fixed test sample (seeded, dev jobs excluded)
    python tools/label_view.py --sample2         # second set, drawn after the rule fixes from jobs in neither
    python tools/label_view.py IM260012 [...]    # evidence for these jobs
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "clean"
# jobs looked at while building steps 4-10 (named in code, tests, docs or sample messages): never in the test set
DEV = {"IM260001", "IM260002", "IM260025", "IM260032", "IM260036", "IM260037", "IM260042", "IM260073", "IM260097",
       "EX260001", "EX260002", "EX260003", "EX260014", "EX260031", "EX260066", "EX260088"}
SEED, N_IMPORT, N_EXPORT = 20261208, 18, 12


def sample() -> list[str]:
    fields = json.loads((DATA / "answers_masked.json").read_text(encoding="utf-8"))
    # only direction and coded status are used to stratify; the system's verdict is not looked at
    jobs = sorted(j for j in fields if j not in DEV)
    rng = random.Random(SEED)
    open_ = [j for j in jobs if fields[j]["status"] != "CLS"]          # held / open / booked: always in
    imp = [j for j in jobs if j.startswith("IM") and j not in open_]
    exp = [j for j in jobs if j.startswith("EX") and j not in open_]
    n_imp = N_IMPORT - sum(j.startswith("IM") for j in open_)
    n_exp = N_EXPORT - sum(j.startswith("EX") for j in open_)
    return sorted(open_ + rng.sample(imp, n_imp) + rng.sample(exp, n_exp))


def show(job: str) -> None:
    ev = json.loads((DATA / "events_masked.json").read_text(encoding="utf-8"))["jobs"].get(job, [])
    status = json.loads((DATA / "answers_masked.json").read_text(encoding="utf-8"))[job]["status"]
    print(f"=== {job} (system status code {status}, {len(ev)} items)")
    for e in ev:
        when = (e["when"] or "undated")[:16]
        if e["source_type"] == "field":
            print(f"  {when:16} field  {e['source']}: " + ", ".join(f"{k}={v}" for k, v in e["facts"].items()))
        else:
            text = " ".join((e["text"] or "").split())[:330]
            print(f"  {when:16} {e['source_type']:6} {e['source']}: {text}")


def sample2(n: int = 15) -> list[str]:
    """Confirmation set: labelled after the step-11 rule fixes, from jobs that were neither dev nor test jobs."""
    fields = json.loads((DATA / "answers_masked.json").read_text(encoding="utf-8"))
    rest = sorted(j for j in fields if j not in DEV and j not in set(sample()))
    return sorted(random.Random(SEED + 1).sample(rest, n))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["--sample"]:
        print(" ".join(sample()))
    elif sys.argv[1:] == ["--sample2"]:
        print(" ".join(sample2()))
    else:
        for j in sys.argv[1:]:
            show(j.upper())
