# Cost per run

Model `gpt-6-luna`: USD 0.10 per 1M input tokens, USD 0.50 per 1M output tokens; embeddings `text-embedding-3-small`: USD 0.02 per 1M tokens. Prices read on OpenAI's model pages on 8 Dec 2026 ([gpt-6-luna](https://developers.openai.com/api/docs/models/gpt-6-luna), [text-embedding-3-small](https://developers.openai.com/api/docs/models/text-embedding-3-small)). RM at 4.2 per USD (assumption).

Tokens are measured: every call writes tokens in and out (retries included) to `data/logs/llm_runs.jsonl`.

## Measured tokens per item (calibration run)

| Task | Items | Tokens in / item | Tokens out / item | Attempts / item | Avg time | USD / item |
|---|---|---|---|---|---|---|
| customer draft wording (draft_v1) | 14 | 308 | 202 | 1.07 | 2.6 s | 0.000132 |
| procedure answer (rag_v1) | 16 | 425 | 123 | 1.38 | 2.6 s | 0.000104 |
| staff explanation (explain_v1) | 31 | 791 | 536 | 1.19 | 4.9 s | 0.000347 |

## Estimate checked against a second measured run

Estimate = items in the second run x USD per item from the calibration run. Measured = the second run's own logged tokens x price. Cached calls cost nothing and are left out of both.

| Task | Items | Estimated USD | Measured USD | Difference |
|---|---|---|---|---|
| customer draft wording (draft_v1) | 6 | 0.00079 | 0.00098 | -20% |
| procedure answer (rag_v1) | 5 | 0.00052 | 0.00070 | -25% |
| staff explanation (explain_v1) | 13 | 0.00451 | 0.00500 | -10% |
| **All** | | 0.00582 | 0.00668 | -13% |

## Cost per question and per customer message

| What | Cloud calls | USD | RM |
|---|---|---|---|
| Customer message, template draft (default, `AGENT_MODEL_WORDING=0`) | none: rules, code and the local masking model | 0 | 0 |
| Customer message, model-worded draft (`AGENT_MODEL_WORDING=1`) | 1 draft_v1 | 0.000132 | 0.00055 |
| Staff procedure question (chatbot / `ask --model`) | 1 embedding + 1 rag_v1 | 0.000105 | 0.00044 |
| Staff procedure question, search only (no model) | 1 embedding | 0.0000008 | 0.000003 |
| Shipment explanation worded by the model (`explain --model`) | 1 explain_v1 | 0.000347 | 0.00146 |
| Full index rebuild (procedures + masked closed cases) | ~30,603 embedding tokens | 0.00061 | 0.0026 |

## Per day

Volume basis: the exports cover 100 jobs from 2 Jun to 20 Nov 2026 (172 days) with 92 customer chasers by email, about 0.5 a day. That is a sample, so the expected volume is set for a whole branch at peak: **200 customer messages, 100 staff procedure questions and 50 model-worded explanations a day**, about 400 times the sample rate and above what the load test pushed through in one burst (84 messages). Every row scales linearly, so other volumes can be read off directly.

| Volume a day | Template drafts (default) | Model-worded drafts |
|---|---|---|
| 10 messages, 5 questions, 3 explanations (sample rate x20) | USD 0.001 (RM 0.01) | USD 0.003 (RM 0.01) |
| 200 messages, 100 questions, 50 explanations (expected) | USD 0.028 (RM 0.12) | USD 0.054 (RM 0.23) |
| 2,000 messages, 1,000 questions, 500 explanations | USD 0.278 (RM 1.17) | USD 0.542 (RM 2.28) |

At the expected volume with every option on, a 22-working-day month costs about USD 1.19 (RM 5.01).

## How the cost is kept down

- The default customer path uses no cloud model at all: cause, D&D and draft come from code and templates; the model is an optional rewording step.
- Every model call is cached by prompt version and input hash, so a repeated question or a re-opened job costs nothing (`outcome: cache` in the log).
- The model receives only the structured facts and the few cited extracts, not whole emails or PDFs (about 300-800 input tokens per call).
- 'No answer' from the RAG model is now a final, cached reply instead of a failed check that was retried (the calibration run shows those retries: 2 attempts each).
- A daily token budget (`LLM_DAILY_TOKENS`) and a circuit breaker stop runaway spend; over budget the templates are used.
- Further options not yet used: OpenAI Batch API for overnight explanation refreshes (half price), and cached-input pricing (USD 0.01 per 1M) once the fixed system prompts are long enough to be cached.
