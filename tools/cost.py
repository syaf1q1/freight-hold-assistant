"""Cost per run from measured tokens (data/logs/llm_runs.jsonl, eval-* traces written by tools/eval_answers.py
--model). The log holds no text, only tokens, so this script reads no personal data.

Method: the first evaluation run calibrates tokens per item for each task; the estimate made from it is checked
against the next run's measured tokens (different inputs after the step-11 fixes). Writes eval/cost.md.

    python tools/cost.py
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# USD per 1M tokens, read on OpenAI's model pages 8 Dec 2026:
#   https://developers.openai.com/api/docs/models/gpt-6-luna            input 0.10, cached input 0.01, output 0.50
#   https://developers.openai.com/api/docs/models/text-embedding-3-small  0.02
PRICE_IN, PRICE_OUT, PRICE_EMBED = 0.10, 0.50, 0.02
USD_MYR = 4.20          # assumption for the RM column (rate moves; costs are tiny either way)
EMBED_QUESTION = 40     # tokens per masked, glossary-expanded question (about 4 characters per token)
INDEX_CHARS = 122_412   # text in data/index/chunks.json (1,306 chunks) -> ~30,600 tokens per full rebuild
TASKS = {"draft": "customer draft wording (draft_v1)", "rag": "procedure answer (rag_v1)",
         "explain": "staff explanation (explain_v1)"}


def usd(tin, tout):
    return tin * PRICE_IN / 1e6 + tout * PRICE_OUT / 1e6


def runs(lines):
    """Split eval-* log lines into runs at gaps of more than 3 minutes."""
    out, last = [], None
    for r in lines:
        t = datetime.fromisoformat(r["ts"])
        if last is None or t - last > timedelta(minutes=3):
            out.append([])
        out[-1].append(r)
        last = t
    return out


def per_task(run):
    agg = defaultdict(lambda: {"items": 0, "in": 0, "out": 0, "attempts": 0, "cache": 0, "ms": 0})
    for r in run:
        a = agg[r["task"]]
        if r["outcome"] == "cache":
            a["cache"] += 1
            continue
        a["items"] += 1
        a["in"] += r["tokens_in"]
        a["out"] += r["tokens_out"]
        a["attempts"] += r["attempts"]
        a["ms"] += r["ms"]
    return agg


def main() -> int:
    log = ROOT / "data" / "logs" / "llm_runs.jsonl"
    lines = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
    lines = [r for r in lines if str(r.get("trace", "")).startswith("eval-")]
    rs = runs(lines)
    cal, chk = per_task(rs[0]), per_task(rs[1]) if len(rs) > 1 else {}
    L = ["# Cost per run", "",
         f"Model `gpt-6-luna`: USD {PRICE_IN:.2f} per 1M input tokens, USD {PRICE_OUT:.2f} per 1M output tokens; "
         f"embeddings `text-embedding-3-small`: USD {PRICE_EMBED:.2f} per 1M tokens. Prices read on OpenAI's model "
         "pages on 8 Dec 2026 ([gpt-6-luna](https://developers.openai.com/api/docs/models/gpt-6-luna), "
         "[text-embedding-3-small](https://developers.openai.com/api/docs/models/text-embedding-3-small)). "
         f"RM at {USD_MYR} per USD (assumption).", "",
         "Tokens are measured: every call writes tokens in and out (retries included) to `data/logs/llm_runs.jsonl`.", "",
         "## Measured tokens per item (calibration run)", "",
         "| Task | Items | Tokens in / item | Tokens out / item | Attempts / item | Avg time | USD / item |",
         "|---|---|---|---|---|---|---|"]
    unit = {}
    for t, a in cal.items():
        n = a["items"] or 1
        unit[t] = (a["in"] / n, a["out"] / n)
        L.append(f"| {TASKS.get(t, t)} | {a['items']} | {a['in'] / n:.0f} | {a['out'] / n:.0f} | "
                 f"{a['attempts'] / n:.2f} | {a['ms'] / n / 1000:.1f} s | {usd(*unit[t]):.6f} |")
    if chk:
        L += ["", "## Estimate checked against a second measured run", "",
              "Estimate = items in the second run x USD per item from the calibration run. Measured = the second run's "
              "own logged tokens x price. Cached calls cost nothing and are left out of both.", "",
              "| Task | Items | Estimated USD | Measured USD | Difference |", "|---|---|---|---|---|"]
        te = tm = 0.0
        for t, a in chk.items():
            if not a["items"] or t not in unit:
                continue
            est = a["items"] * usd(*unit[t])
            mea = usd(a["in"], a["out"])
            te, tm = te + est, tm + mea
            L.append(f"| {TASKS.get(t, t)} | {a['items']} | {est:.5f} | {mea:.5f} | {100 * (est - mea) / mea:+.0f}% |")
        L.append(f"| **All** | | {te:.5f} | {tm:.5f} | {100 * (te - tm) / tm:+.0f}% |")

    q_embed = EMBED_QUESTION * PRICE_EMBED / 1e6
    d, r, e = (usd(*unit.get(k, (0, 0))) for k in ("draft", "rag", "explain"))
    L += ["", "## Cost per question and per customer message", "",
          "| What | Cloud calls | USD | RM |", "|---|---|---|---|",
          f"| Customer message, template draft (default, `AGENT_MODEL_WORDING=0`) | none: rules, code and the local "
          f"masking model | 0 | 0 |",
          f"| Customer message, model-worded draft (`AGENT_MODEL_WORDING=1`) | 1 draft_v1 | {d:.6f} | {d * USD_MYR:.5f} |",
          f"| Staff procedure question (chatbot / `ask --model`) | 1 embedding + 1 rag_v1 | {q_embed + r:.6f} | "
          f"{(q_embed + r) * USD_MYR:.5f} |",
          f"| Staff procedure question, search only (no model) | 1 embedding | {q_embed:.7f} | {q_embed * USD_MYR:.6f} |",
          f"| Shipment explanation worded by the model (`explain --model`) | 1 explain_v1 | {e:.6f} | {e * USD_MYR:.5f} |",
          f"| Full index rebuild (procedures + masked closed cases) | ~{INDEX_CHARS // 4:,} embedding tokens | "
          f"{INDEX_CHARS / 4 * PRICE_EMBED / 1e6:.5f} | {INDEX_CHARS / 4 * PRICE_EMBED / 1e6 * USD_MYR:.4f} |", "",
          "## Per day", "",
          "Volume basis: the exports cover 100 jobs from 2 Jun to 20 Nov 2026 (172 days) with 92 customer chasers "
          "by email, about 0.5 a day. That is a sample, so the expected volume is set for a whole branch at peak: "
          "**200 customer messages, 100 staff procedure questions and 50 model-worded explanations a day**, about "
          "400 times the sample rate and above what the load test pushed through in one burst (84 messages). "
          "Every row scales linearly, so other volumes can be read off directly.", "",
          "| Volume a day | Template drafts (default) | Model-worded drafts |", "|---|---|---|"]
    for scale, label in [(0.05, "10 messages, 5 questions, 3 explanations (sample rate x20)"),
                         (1, "200 messages, 100 questions, 50 explanations (expected)"),
                         (10, "2,000 messages, 1,000 questions, 500 explanations")]:
        base = scale * (100 * (q_embed + r) + 50 * e)
        worded = base + scale * 200 * d
        L.append(f"| {label} | USD {base:.3f} (RM {base * USD_MYR:.2f}) | USD {worded:.3f} (RM {worded * USD_MYR:.2f}) |")
    month = 22 * (100 * (q_embed + r) + 50 * e + 200 * d)
    L += ["", f"At the expected volume with every option on, a 22-working-day month costs about USD {month:.2f} "
          f"(RM {month * USD_MYR:.2f}).", "",
          "## How the cost is kept down", "",
          "- The default customer path uses no cloud model at all: cause, D&D and draft come from code and templates; "
          "the model is an optional rewording step.",
          "- Every model call is cached by prompt version and input hash, so a repeated question or a re-opened job "
          "costs nothing (`outcome: cache` in the log).",
          "- The model receives only the structured facts and the few cited extracts, not whole emails or PDFs "
          "(about 300-800 input tokens per call).",
          "- 'No answer' from the RAG model is now a final, cached reply instead of a failed check that was retried "
          "(the calibration run shows those retries: 2 attempts each).",
          "- A daily token budget (`LLM_DAILY_TOKENS`) and a circuit breaker stop runaway spend; over budget the "
          "templates are used.",
          "- Further options not yet used: OpenAI Batch API for overnight explanation refreshes (half price), and "
          "cached-input pricing (USD 0.01 per 1M) once the fixed system prompts are long enough to be cached."]
    text = "\n".join(L) + "\n"
    (ROOT / "eval" / "cost.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
