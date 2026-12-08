"""Masked run log for the repository, and the leak test on everything sent to and from the cloud model.

Runs the model part of the evaluation (`tools/eval_answers.py --model`; replies are cached, so a rerun costs
almost nothing) with every call to the cloud model recorded: the system prompt, the exact user text sent and
the reply that came back. Then:

- runs the leak guard (party dictionary + identity, phone and email patterns) over every recorded text;
- copies the text-free run log (`data/logs/llm_runs.jsonl`: time, model, prompt version, tokens, outcome) to
  `logs/llm_runs.jsonl`;
- writes `logs/masked_examples.md`: one full request and reply per task (explanation, procedure answer,
  customer draft), as the model saw them;
- writes `logs/leak_test.md`: counts per task and per direction.

Nothing is written to `logs/` if a single leak is found.

    python tools/export_run_log.py
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))
sys.stdout.reconfigure(encoding="utf-8")

from fha import config  # noqa: E402
from fha.app import Services  # noqa: E402
from fha.llm import LLMClient  # noqa: E402

CALLS: list[dict] = []
_run = LLMClient.run


def recording_run(self, prompt, user, check, task, ref="", trace=""):
    call = _run(self, prompt, user, check, task, ref, trace)
    CALLS.append(dict(task=task, ref=ref, prompt=prompt.id, system=prompt.text, user=user,
                      reply=json.dumps(call.reply, ensure_ascii=False) if call.reply is not None else "",
                      reason=call.reason))
    return call


def main() -> int:
    LLMClient.run = recording_run
    import eval_answers
    sys.argv = ["eval_answers.py", "--model"]
    eval_answers.main()

    settings = config.load()
    gw = Services(settings).gateway()
    leaks, counts = [], Counter()
    for c in CALLS:
        for direction, text in (("prompt", c["system"]), ("sent", c["user"]), ("received", c["reply"])):
            counts[(c["task"], direction)] += 1
            hits = gw.leaks(text)
            if hits:
                leaks.append((c["task"], c["ref"], direction, sorted({h.kind for h in hits})))
    print(f"calls recorded: {len(CALLS)}; texts checked: {sum(counts.values())}; leaks: {len(leaks)}")
    if leaks:
        for task, ref, direction, kinds in leaks:
            print(f"  LEAK {task} {ref} {direction}: {kinds}")   # kinds only, never the value
        return 1

    out = ROOT / "logs"
    out.mkdir(exist_ok=True)
    shutil.copyfile(settings.data_dir / "logs" / "llm_runs.jsonl", out / "llm_runs.jsonl")

    L = ["# Masked run log: what the cloud model received and returned", "",
         "Recorded by `python tools/export_run_log.py` during the model evaluation. Every text below passed the "
         "leak guard. Tokens such as `[PARTY_3]` or `[PERSON_15]` replace personal data; only the token vault on "
         "the company's machine can turn them back into names. The text-free log of every call (model, prompt "
         "version and hash, tokens, time, outcome) is `logs/llm_runs.jsonl`.", ""]
    for task in ("explain", "rag", "draft"):
        mine = [c for c in CALLS if c["task"] == task]
        pick = next((c for c in mine if c["reply"] and c["reason"] in ("", "cache", "ok")), mine[0] if mine else None)
        if not pick:
            continue
        sent = pick["user"]
        try:
            sent = json.dumps(json.loads(sent), ensure_ascii=False, indent=2)
        except ValueError:
            pass
        reply = json.dumps(json.loads(pick["reply"]), ensure_ascii=False, indent=2) if pick["reply"] else "(none)"
        L += [f"## {task} ({pick['prompt']}, reference {pick['ref'] or '-'})", "",
              "System prompt:", "", "```text", pick["system"].strip(), "```", "",
              "Sent (user message):", "", "```json", sent, "```", "",
              "Received (after the checks):", "", "```json", reply, "```", ""]
    (out / "masked_examples.md").write_text("\n".join(L), encoding="utf-8")

    T = ["# Leak test: texts sent to and received from the cloud model", "",
         f"`python tools/export_run_log.py`: {len(CALLS)} model calls recorded during the evaluation run; every "
         "system prompt, every text sent and every reply was checked by the leak guard (names and aliases from the "
         "party master, tracker and Telegram contacts; identity card, passport, phone, email and address "
         "patterns).", "",
         "| Task | Direction | Texts checked | Leaks |", "|---|---|---|---|"]
    for (task, direction), n in sorted(counts.items()):
        T.append(f"| {task} | {direction} | {n} | 0 |")
    T += ["", f"**Total: {sum(counts.values())} texts, 0 leaks.**"]
    (out / "leak_test.md").write_text("\n".join(T) + "\n", encoding="utf-8")
    print("wrote logs/llm_runs.jsonl, logs/masked_examples.md, logs/leak_test.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
