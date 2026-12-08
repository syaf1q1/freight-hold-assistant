# Load management notes

## No message lost, none answered twice

- **Telegram intake:** messages arrive by long polling (`getUpdates`). Each update becomes one ticket, and
  `update_id` is unique in the database. The new offset is saved in the same transaction as the ticket, so:
  - a crash before the commit means Telegram resends the update;
  - a crash after the commit means it is already stored.
- **Sending a reply:**
  - Only an Approved ticket is sent.
  - The ticket moves to Sending before the call.
  - A timeout leaves the ticket for a person, so a reply is never sent twice.
  - At send time, the shipment details are checked again against the chat link.
- **One worker at a time:** only the holder of a database lease polls, sends and reminds. The lease is released
  on exit and expires after 60 s if a worker dies. Two copies of the app never poll or send twice.
- **Reminders survive restarts:**
  - A reminder email is claimed (`reminded_at`) before it is sent, so a restart never sends it again.
  - An SMTP failure releases the claim for the next round.
  - A ticket that returns to review starts a new clock.

## Rate limits, queue and caching

- **Rate limits:**
  - Staff chatbot: 20 questions a minute per user.
  - Sign-in failures: 20 per IP per 15 minutes.
  - A chat sending more than 6 messages in 10 minutes gets a manual reply instead of more drafts.
- **Model calls:**
  - At most 4 at once.
  - A daily token budget (`LLM_DAILY_TOKENS`) that survives restarts, because it is counted from the run log.
- **Caching:**
  - Model replies are cached by input hash, so repeated work costs nothing (see the `cache` outcomes in
    `logs/llm_runs.jsonl`).
  - Embeddings are cached by text hash, so a rebuild only sends new text.
  - OCR results are cached per page.
- **Database:** SQLite in WAL mode, one connection per thread, with a 10 s busy timeout.

## Timeouts, retries and degradation

- **Model calls:**
  - Timeout, then retry with back-off on timeouts, 429 and 5xx.
  - A circuit breaker opens after 3 failures for 120 s.
  - When the model is slow, down or over budget, the **template answer is used**. It is built from the same
    checked facts, so answers stay correct; only the wording is plainer.
- **Embeddings down:** search falls back to keyword (BM25) plus the Malay glossary, and the answer is marked
  "degraded".
- **Local model (Ollama) down:** masking runs on the rules and dictionary, and the result records that the
  local pass did not run.
- **Telegram outages:** polling backs off. Each worker step catches its own errors, so one failure does not stop
  the others.

## Load test (`python tools/load_test.py`, result `eval/load_results.md`)

The test runs a separate data folder and port:
- 84 customer messages from 21 chats;
- the server **force-killed mid-run** and restarted;
- 12 staff sessions browsing at once;
- two supervisors approving the same 56 drafts at the same time.

**Result:** 84/84 tickets, 0 duplicates, 0 double approvals or sends, 0 errors, p95 under 120 ms.

The first run found staff being signed out under load: one SQLite connection was shared by all threads. Fixed
with one connection per thread, plus a test (`tests/test_harness.py`).
