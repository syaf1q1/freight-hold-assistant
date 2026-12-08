# AI harness notes

## Who does what

| Step | Done by | Why |
| --- | --- | --- |
| Parse, clean and link exports, emails, documents | Plain code | Exact and testable |
| Sort emails and remarks into events (customs query, permit, delay ...) | Rules | Explainable, with the source line; no cost |
| Find names the rules missed in free text | Local model (Ollama `qwen3.5:4b`), checked by code | Personal data must not leave the machine |
| Cause scoring, hold dates, conflicts | Plain code | Every cause must point to its evidence; "not enough evidence" must be possible |
| D&D days, amounts, split by cause and payer | Plain code (TAR-01, POL-01) | The brief requires it; arithmetic must be exact |
| Find procedures and similar cases | Search (BM25 + embeddings + Malay glossary) | Retrieval; citations come from the index, not the model |
| Word explanations, procedure answers, customer drafts | Cloud model `gpt-6-luna` (optional), on masked facts | Readability (EN and Malay); a template is always ready |
| Decide what is sent | A person | Approval required |

## Prompts and versioning

- **Prompt registry:** the prompts are kept in `src/fha/prompts.py` (`explain_v1`, `rag_v1`, `draft_v1`) and
  `src/fha/privacy/local_ner.py` (`local_ner_v1`), and exported to `prompts/`.
- **Versioning:** each prompt has a name and a version. Every run-log line stores the prompt id and a hash of its
  text, so a change without a version bump still shows up.

## Structured outputs and validation

- **Format:** every reply must be JSON with the expected keys. Otherwise it is retried once, then the template is
  used.
- **Explanations (`explain_v1`):**
  - Only sources given in the record may be cited.
  - Every number must appear in the structured facts. Numbers that appear only in quoted email text are refused,
    because an email could carry an injected figure.
  - It must admit missing evidence.
- **Procedure answers (`rag_v1`):**
  - Every sentence must end with a citation number that exists.
  - `NO_ANSWER` is allowed and shown as "no answer in the procedures".
  - Otherwise the extractive answer (the cited procedure text) is used.
- **Customer drafts (`draft_v1`):** `check_polish` keeps the model's wording only if all of these hold:
  - the same job, container and B/L numbers, dates, days, amounts and payer;
  - no new references;
  - no promises (waiver, refund, release date);
  - no personal data.
- **Every reply:** checked by the leak guard.
- **Citations:**
  - Built by code from the index (document, version, section, page, link `/docs/procedures/<file>#page=N`).
  - In the evaluation, each cited page was checked to contain that section in the PDF, and to be the current
    version.

## Guardrails and fallbacks

- **Before the model:** the privacy gateway and leak guard.
- **After the model:** the checks above. Any failure means the template answer, with the reason logged.
- **Reliability:** retries with back-off, a circuit breaker, a daily token budget and 4 parallel calls at most.
  Responses are cached by input hash.
- **The agent never lets the model decide routing.** No cause, weak evidence, conflicts or an injection attempt
  mean "Manual reply needed".
- **Results** (`eval/EVALUATION.md`):
  - Explanations: 27 of 31 accepted; 4 refused for numbers not in the facts.
  - Procedure answers: 5 "no answer", each on a wrong retrieval or an off-topic question.
  - Customer drafts: 14 of 14 reworded.
  - No made-up content was found in the accepted replies that were read by hand.

## Tracing

- **Run log:** `data/logs/llm_runs.jsonl` (copied to `logs/llm_runs.jsonl`) has one line per call:
  - time, model, prompt id and hash, task, reference (job or message id), trace id;
  - outcome (`ok` / `cache` / `fallback`) and the reason;
  - tokens in and out, ms, attempts.
- **No text in the run log:** it holds no message or document text, so it is safe to keep and publish.
- **Trace ids:** these link a run to its ticket or evaluation item.
- **Masked request and reply:** `python tools/export_run_log.py` records the full masked request and reply for
  the evaluation run (`logs/masked_examples.md`) and leak-checks all of them (`logs/leak_test.md`).
