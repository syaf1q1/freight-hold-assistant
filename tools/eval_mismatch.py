"""Document mismatch detection against eval/mismatch_labels.json (job level: was any mismatch flagged?).

    python tools/eval_mismatch.py [--docs data/clean/documents_masked.json]
Prints a markdown section (job numbers and field names only).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--docs", default=str(ROOT / "data" / "clean" / "documents_masked.json"))
    a = ap.parse_args()
    truth = json.loads((ROOT / "eval" / "mismatch_labels.json").read_text(encoding="utf-8"))["mismatch_jobs"]
    mm = json.loads(Path(a.docs).read_text(encoding="utf-8"))["mismatches"]
    flagged: dict[str, set] = {}
    for m in mm:
        flagged.setdefault(m["job"], set()).add(m["field"])
    tp = sorted(set(flagged) & set(truth))
    fp = sorted(set(flagged) - set(truth))
    fn = sorted(set(truth) - set(flagged))
    print(f"| Jobs with a real mismatch found | {len(tp)}/{len(truth)} |")
    print(f"| Jobs flagged without a real mismatch | {len(fp)} {fp or ''} |")
    print(f"| Missed | {', '.join(f'{j} ({truth[j]})' for j in fn) or 'none'} |")
    for j in tp:
        print(f"|   {j} | {', '.join(sorted(flagged[j]))} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
