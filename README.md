# Freight Hold Assistant

Helps the operations team at a Port Klang freight forwarder answer "why is my container held?" and "why was I
charged D&D?". Each answer comes with evidence, procedure citations and a Telegram reply that a person approves.
Personal data stays on the company machine.

- Author: Mohamad Syafiq Syazwan Bin Mohamad Salim
- Capstone 2, "Why is my container held?" (sea freight, Port Klang)

**Languages.** Almost all of the code is **Python**: reading the exports, emails and documents, masking personal
data, finding the cause and evidence, search with citations, the model calls, tickets, the Telegram worker,
reminders, the Flask web server and the tests. **HTML** is the page templates in `src/fha/templates/`,
**CSS** is the interface design (`src/fha/static/app.css`), and a little **JavaScript** (`src/fha/static/app.js`)
refreshes the pending-ticket count and filters the ticket list. The browser only shows pages; all the work and all
personal data stay on the server.

## Problem

Customers (importers and exporters) ask in Telegram why their container is held, or why they were charged
demurrage and detention (D&D). Today an operations executive answers by opening, one by one:
- the legacy job system;
- the customs portal and the permit status;
- the shipping-line and customs emails;
- the scanned B/L, invoice and packing list;
- the Excel ops tracker.

They then count D&D days by hand and look up the procedure. This takes about 40 minutes per question (our
estimate, `eval/time_saved.md`). The legacy system stores only a status code such as `HLD`, never *why*, so the
answers are often wrong or late.

## What it does

**Built and working**
- **Read and link** the legacy exports, 575 emails, 474 PDFs (text, scans, bundles; OCR runs locally), the Excel
  tracker, procedures and 180 closed cases. Everything is keyed by job, B/L and container.
- **Privacy gateway:**
  - Every name, identity number, phone, email and address is replaced by a token before any model, index or log
    sees it.
  - ID card pages are dropped, and signatures are blacked out.
  - A local model (Ollama) does a second pass for names; a leak guard runs on everything that leaves.
- **Cause, timeline and D&D** for every job:
  - The most likely cause comes with its evidence (email, remark, document or field), the timeline, conflicts and
    "not enough evidence" when that is true.
  - D&D days and amounts are calculated in code, split by cause and payer.
  - Document mismatches are found across the B/L, invoice, packing list and declaration.
- **Procedures and closed cases (RAG):**
  - Answers come from the current procedure versions with document, section and page links.
  - Similar closed cases are shown as history only, with warnings for bad practice.
  - Search is hybrid keyword + embeddings + a Malay glossary.
- **Telegram tickets:**
  - Every message becomes a ticket, and the agent drafts a reply from checked facts or hands it to a person.
  - Nothing is sent without approval.
  - Details go only to the customer linked to that chat.
- **Web app** with sign-in and three roles (operations, supervisor, admin):
  - ticket review with sources;
  - pending badge after sign-in;
  - overdue view;
  - one reminder email after 2 hours (adjustable, survives restarts);
  - staff chatbot;
  - masked evidence pages with audited "Show real names";
  - an append-only audit log.
- **Optional cloud model wording** (`gpt-6-luna`) of masked, already-checked facts, with versioned prompts. The
  output is validated and falls back to the template; the run log has no text.
- **Load handling:** no lost or double messages, rate limits, caching, retries, a circuit breaker, a token
  budget and graceful degradation, shown by a load test.
- **Evaluation, cost and time-saved reports** on our own held-out test sets.

**Designed only (not built)**
- Automated retention purge (the retention table is in [docs/privacy.md](docs/privacy.md)).
- Disk encryption and a key store for `VAULT_KEY` in production.
- A supervisor dashboard of response times and common causes. The ticket log already records the times.
- Webhook mode for Telegram (long polling is used).

## Demo video

https://github.com/user-attachments/assets/fb570f18-e0f6-43e2-9ea3-f2347ce16bfa


It shows a customer message on Telegram, the fixed reply to an unlinked chat, the ticket queue, a drafted reply
with its sources, a citation opening the procedure at the cited page, the hard case with no draft, approval,
the staff assistant, a reminder email and the audit log. All data in it is test data; the shot list is in
[docs/video_script.md](docs/video_script.md).

### Screenshots

The ticket queue: waiting, open and overdue counts, then the tickets the signed-in person may review.

![Ticket queue](docs/screenshots/ticket_queue.png)

A ticket: the masked message, why it has this status, the proposed reply, and every source it was built from.

![Ticket with a drafted reply and its sources](docs/screenshots/ticket_draft.png)

The staff assistant: an answer with the procedure, section and page, and similar closed cases marked as history only.

![Staff assistant answer with citations](docs/screenshots/assistant.png)

## Architecture

The data flow: the sources, the privacy boundary (red dashed line), what crosses it (masked text only, red
arrows) and what is new (blue and green).

![Architecture](docs/architecture.png)

Design document (users, flow, data linking, why AI versus plain code, what is automated and what is human,
assumptions): [docs/design.md](docs/design.md).

## How to run

1. **Prerequisites:** Windows 10/11 or Linux, Python 3.12, Docker Desktop (for the legacy system and its test
   tools), [Ollama](https://ollama.com) with the local model (`ollama pull qwen3.5:4b`). An OpenAI API key is
   optional: without it, answers use templates and keyword search.
2. **Install:**

   ```powershell
   python -m venv .venv
   ```

   ```powershell
   .venv\Scripts\python -m pip install -r requirements-dev.txt
   ```

   ```powershell
   .venv\Scripts\python -m pip install -e .
   ```

3. **Settings:** copy `.env.example` to `.env` and fill in your own values. Create the vault key with
   `.venv\Scripts\python -m fha newkey`. `TELEGRAM_API_BASE=http://127.0.0.1:8082` targets the simulator; point
   it at `https://api.telegram.org` for a real bot.
4. **Data (not in this repository):** start the legacy system from the course folder (`system_start.bat`, or
   `docker compose up`). Point `EXPORTS_DIR` at its `exports/` folder (job, container and charge lists, SE16
   tables, `Ops_Tracker.xlsx`, `emails/`, `documents/`, `REF_*.csv`). Point `COMPANY_DIR` at `company_files/`
   (`procedures/`, `closed_cases/`, `telegram_contacts.csv`). The tool writes only to `DATA_DIR` (`data/`, ignored
   by git).
5. **Build the masked data and the index** (first time; OCR of the scans takes about 15 minutes, then it is
   cached):

   ```powershell
   .venv\Scripts\python -m fha ingest
   ```

   ```powershell
   .venv\Scripts\python -m fha docs
   ```

   ```powershell
   .venv\Scripts\python -m fha events
   ```

   ```powershell
   .venv\Scripts\python -m fha explain
   ```

   ```powershell
   .venv\Scripts\python -m fha rag-build
   ```

6. **Users:** there are no default passwords. Create the first admin (only possible while no admin exists); the
   password is typed in:

   ```powershell
   .venv\Scripts\python -m fha create-admin admin1
   ```

   Then sign in as the admin and create the operations and supervisor users under **Users**. Each gets a
   one-time password and must change it at first sign-in. Link Telegram chats to customers under **Telegram
   chats**, or import the simulator's contacts:

   ```powershell
   .venv\Scripts\python -m fha link-chats --user admin1 --role admin
   ```

7. **Start** the web app and the background worker (Telegram polling, sending approved replies, reminders):

   ```powershell
   .venv\Scripts\python -m fha serve
   ```

   Open http://127.0.0.1:5000. Send a customer message from the simulator at http://localhost:8082, and the
   draft appears under **Tickets**.

Other commands:
- `fha explain --job IM260073` and `fha events --job IM260073` show one job's answer and timeline.
- `fha ask "question" [--model]` asks a procedure question.
- `fha poll --once` runs the worker once.
- `fha tickets` lists tickets.
- Tests: `.venv\Scripts\python -m pytest` (225 tests).

## Example

Question from the customer's chat: "why was IM260073 held and why RM1200?" The stored answer, as staff see it in
the masked view (`fha explain --job IM260073`):

```text
IM260073: most likely cause: Document mismatch: B/L does not match invoice / packing list (SOP-IMP-07),
from 23 Oct 2026 to 30 Oct 2026 (release / D/O email, 7 days). Confidence high.
Evidence: 20261023_0455.eml, 20261024_0461.eml, BL_PLCN26049358.pdf#p1-1, INV_SI-26-1546.pdf#p1-1,
K1_IM260073.pdf#p1-1, Ops_Tracker.xlsx!SEP-OCT 26!R15, PL_SI-26-1546.pdf#p1-1.
Also recorded: Port / yard congestion (26 Oct 2026).
D&D: 12 chargeable container-day(s), RM 1,200.00.
- 12 day(s), RM 1,200.00: Document mismatch: B/L does not match invoice / packing list.
  Paid by: Billed to consignee; recoverable from shipper.
```

Timeline excerpt (`fha events --job IM260073`; names are tokens):

```text
2026-10-18T16:22  milestone ETA_NOTICE       carrier   [email: 20261018_0435.eml] free_days=5, eta=2026-10-23
2026-10-23T13:25  cause     DOC_DISCREPANCY  shipper   [email: 20261023_0455.eml]
                  Dear [PERSON_32], While preparing the K1 we found the B/L details do not match the invoice /
                  packing list (consignee name and gross weight). ...
2026-10-24T00:00  milestone DISCHARGED       terminal  [field: LEGACY_CONTAINER_LIST.csv:line 151]
2026-10-24T11:32  cause     AMENDMENT_WAIT   shipper   [email: 20261024_0461.eml]
2026-10-30T15:40  milestone RELEASED         customs   [email: 20261030_0488.eml] free_time_ends=2026-10-29
2026-10-31T00:00  milestone GATE_OUT         haulier   [field: LEGACY_CONTAINER_LIST.csv:line 151]
2026-11-04T00:00  milestone EMPTY_RETURNED   haulier   [field: LEGACY_CONTAINER_LIST.csv:line 151]
undated           cause     DOC_MISMATCH     shipper   [document: BL_PLCN26049358.pdf, PL_SI-26-1546.pdf]
                  gross_weight: PACKING_LIST says 400.9, BL says 450.0
```

The drafted Telegram reply states the cause in plain words, the hold dates, the 12 container-days and RM 1,200.00,
and who pays according to POL-01; for a hold that is still open, it also lists the documents still needed. The
ticket screen shows the sources and
procedure links. A person approves it before it is sent.

## Roles

| Role | Can |
| --- | --- |
| Operations executive | Pending and open tickets that are unassigned or theirs; take a ticket; approve, edit or reject drafts; write manual replies; masked evidence pages ("Show real names" is audited); staff chatbot |
| Supervisor | All of that for every ticket; overdue view; reassign; who approved what; ticket audit |
| Admin | Users and roles, Telegram chat links, procedure uploads, full audit log. Cannot open or approve tickets |

Authority is checked on the server for every request, not only hidden on screen. See
[docs/security.md](docs/security.md).

## Procedures, cases and citations

- **Procedures:** only the current versions in `PROCEDURE_REGISTER.csv` are indexed (superseded versions are
  skipped). That gives 226 chunks, one per numbered item, each with document, version, section and page.
- **Closed cases:** masked before chunking (1,080 chunks). Those flagged as bad practice or incomplete carry
  warnings, and cases are always shown as "history only, not rules and not evidence".
- **Search:** BM25 plus `text-embedding-3-small`, fused by rank, plus a Malay-to-English freight glossary.
  - Citations link to `/docs/procedures/<file>#page=N`.
  - A question with no close match gets "No matching procedure".
- **Comparison on our 52 questions** (`eval/rag_results.md`): right document first, of 44 answerable questions.

| Method | Right document first |
| --- | --- |
| Keyword | 35 |
| Embeddings | 36 |
| Hybrid | 37 |
| Hybrid + glossary | 43 |

  The glossary took Malay questions from 4/10 to 10/10. Off-topic questions were refused 8/8; keyword search
  cannot refuse.
- **Held-out set** (18 questions, `eval/answer_results.md`): right document 13/14. Every cited page was checked
  in the PDF.

## Privacy and PDPA

- **What is masked:** every name (people and companies), identity number, phone, email and address, in
  structured fields, emails, remarks, OCR text, closed cases and customer messages. ID card pages are dropped,
  and signatures and handwriting are blacked out.
- **What the AI never sees:** real identities, ID card images or identity numbers.
- **What leaves the machine:** only masked text, to OpenAI (USA): optional wording and embeddings. Telegram
  carries only approved replies to the linked customer. A transfer impact assessment is in the note.
- **Leak test:** 61 model calls in the evaluation, 183 texts (system prompts, everything sent, every reply), **0
  leaks** ([logs/leak_test.md](logs/leak_test.md)). Redacted page images re-read with OCR: 198 pages, 0 with
  personal data. The run log holds no text ([logs/llm_runs.jsonl](logs/llm_runs.jsonl)), and
  [logs/masked_examples.md](logs/masked_examples.md) shows exactly what the model received.

See the [Privacy Design Note and DPIA](docs/privacy.md): data map, gateway, cross-border transfer and TIA,
re-identification, retention, breach plan and sources.

## Security, load and AI harness

- **Security** ([docs/security.md](docs/security.md)):
  - scrypt passwords, lockout, server-side role checks, CSRF and CSP;
  - injection attempts are handed to a person, and the model cannot act;
  - secrets only in `.env`;
  - checked PDF uploads;
  - an append-only audit log.
- **Load** ([docs/load.md](docs/load.md)):
  - the Telegram offset is saved with the ticket, so no message is lost or doubled;
  - one worker at a time;
  - rate limits, caching, retries and a circuit breaker; templates are used when the model is down.
  - Load test: 84 messages with the server killed mid-run, 12 staff sessions, two supervisors approving the same
    drafts. Result: 0 lost, 0 duplicates, 0 double sends, 0 errors (`eval/load_results.md`).
- **Harness** ([docs/harness.md](docs/harness.md)):
  - versioned prompts ([prompts/](prompts/));
  - JSON output checks; numbers and citations must come from the facts;
  - template fallback;
  - a text-free run log with trace ids.

## Time saved

For one drafted question, the "after" time is measured on the prototype from the ticket log
([eval/time_saved.md](eval/time_saved.md)).

| Step | Before (minutes) | After (minutes) |
| --- | --- | --- |
| Read the chat, identify the customer, find the job | 3 | 0 (automatic) |
| Customs status, permit status | 5 | 0 (built in advance) |
| Search emails for the job | 6 | 0 |
| Open the scanned documents and compare them | 5 | 0 (mismatch check) |
| Read the tracker remarks | 2 | 0 |
| D&D: free time, tariff, days per container, split by cause and payer | 8 | 0 (code) |
| Find the procedure and who pays | 5 | 0 (cited in the draft) |
| Write the reply | 4 | 0.02 (draft ready, measured) |
| Supervisor check and send | 2 | 1.90 review (measured) + 0.07 send (measured) |
| **Total** | **40** | **2.0** |

Time saved on a drafted question: **38 minutes (95%)**. About a third of linked customers' messages in our
held-out set are handed to a person (no evidence, conflicts, injection). At an assumed 12 minutes each for those,
the average is **5.6 minutes per question, saving 34.4 minutes (86%)**.

**Assumptions:**
- The "before" minutes are estimates per step from the brief's description of today's work.
- One job per question.
- Waiting for customs or carriers is excluded.
- The review time comes from one timed review in which the reviewer read the draft and its sources. Five more
  approvals took under 10 seconds; they are left out as click-throughs, so this figure needs more reviews to be
  firm.

## Cost estimate

**Prices** (read on OpenAI's model pages, 8 Dec 2026):
- `gpt-6-luna`: USD 0.10 per 1M input tokens and USD 0.50 per 1M output tokens.
- `text-embedding-3-small`: USD 0.02 per 1M tokens.

**Measured cost per item** ([eval/cost.md](eval/cost.md)):
- Model-worded customer draft: 308 tokens in and 202 out, USD 0.000132.
- Procedure answer: USD 0.000105.
- Shipment explanation: USD 0.000347.
- A template draft (the default) costs nothing.

**Volume and check:** at 200 messages, 100 procedure questions and 50 explanations a day, the cost is about
USD 0.05 a day, or **USD 1.19 (RM 5.01) a month** with every option on. The estimate was within 13% of a second
measured run.

**Kept down by:** the template path by default, caching by input hash, short masked inputs, a daily token budget
and a circuit breaker. Next options: the Batch API and cached-input pricing.

## Evaluation

The full report is [eval/EVALUATION.md](eval/EVALUATION.md).
- **Test sets:**
  - Cause: 30 test jobs labelled blind from masked evidence, plus 15 confirmation jobs labelled after the fixes.
    Development jobs are excluded.
  - Messages and questions: 30 held-out customer messages and 18 held-out procedure questions.
- **Cause:** primary cause 26/30 before the fixes, 30/30 after; confirmation set 15/15.
  - "Not enough evidence" was correct on all 13 such jobs, and 0 causes were invented.
  - Right evidence cited: 22/23 and 9/9. Traps (wrong voyage, stale remarks) hit: 0.
- **D&D:** 45/45 jobs equal to the carrier bill.
- **Documents:** mismatches found 5/7 before the fixes, 6/7 after, with 0 false flags.
- **Messages:** routing (draft or hand-over) 30/30; no details to the wrong chat; 3/3 injections handed over.
- **Model:** explanations 27/31 accepted (refusals were numbers not in the facts); drafts 14/14 reworded; no
  made-up content found in the accepted replies we read.
- **Error analysis:** 12 failures, each with why, what changed and the result, for example:
  - delay notices linked by vessel name only, now matched on the voyage;
  - a carrier's cut-off notice outranking the real root cause;
  - an OCR-damaged weight header;
  - a Malay word taken for a name;
  - browser line endings logged as edits.

## Assumptions, risks and limits

**Assumptions:** see [docs/design.md](docs/design.md#assumptions).
- "Today" is 20 Nov 2026.
- D&D follows TAR-01 v3 and POL-01.
- Weight differences under 2% are cosmetic.
- The exports are the only data source.

**Risks:**
- **Masking is not perfect:** it uses rules plus a small local model. A name in an unseen spelling could pass
  into a masked quote. It is guarded by the leak check, and the leak tests found no leak.
- **Scans:** poor scans can hide a mismatch (IM260005 is missed).
- **Messy records:** the system can only be as good as what staff, carriers and customers write down.
- **Prototype security:** `VAULT_KEY` sits in `.env` on the machine; production needs a key store and disk
  encryption.

**When not to trust the answer:**
- confidence is low or none;
- a conflict is listed;
- the D&D split shows "unexplained days";
- the cause rests on a single undated tracker remark;
- a cited document is marked "unreadable" or "check original";
- a procedure answer is near the edge of the procedures (check the cited extract).

The agent already hands the first three to a person.

## Improvement plan

If I had more time, these are the changes I would make, in this order. The biggest gains do not come from a
better model. They come from changing how the company records information in the first place.

### 1. Change how the company works (biggest win)

Today the assistant spends most of its effort *guessing* why a container is held, by reading emails and
free-text remarks. If the reason were written down when the hold happens, there would be nothing to guess.

- **Pick a reason with every status change.** When staff set a job to `HLD` or `QRY`, they choose a reason from
  a short list (customs query, permit, D/O, document mismatch, ...) and a date. This is a small change to the
  job system and a new habit for the operations team. The cause becomes a recorded fact instead of an
  inference, so every answer becomes more reliable.
- **Check documents at booking, not after arrival.** Run the same mismatch check the assistant already uses
  (B/L against invoice and packing list: consignee and weight) before the vessel arrives. A mismatch found early
  is fixed early, and the hold never happens.
- **Stop receiving ID cards by email or chat.** Customers upload identity documents through one secure form that
  is kept away from the shipment record. This removes the most sensitive personal data at the source.
- **Ask the main carriers for structured status messages** (EDI or API) instead of free-text emails. This takes
  longer because each carrier must agree, but it gives cleaner data and less personal data in the stream.

### 2. Improve the prototype

| What | Why | Effort |
|---|---|---|
| **Supervisor dashboard**: response times and the most common hold causes, from the ticket log | Shows managers where holds come from, which is the real business value | About 3 days |
| **One week of shadow use**: staff answer real questions with the tool while the ticket log measures review time and how often drafts are edited | My "after" time is based on one timed review; a week of real use gives a trustworthy number | Small, but needs the operations team's time |
| **Retention and key safety**: build the automatic deletion of old data, move `VAULT_KEY` into a key store, encrypt the disk | Required before the tool touches real customer data | About 3-5 days, with IT |
| **Better scan reading**: a second OCR engine, or a document-AI service hosted in Malaysia, for the 43 pages that cannot be read today, with the same masking checks | Fewer "evidence is weak" cases that need a person | About 1 week, plus running cost |

### What comes first, and why

1. **Reason codes and the dashboard.** They are cheap, and they make every later answer more reliable.
2. **Shadow use.** It proves the time saving with real numbers before anyone pays for more.
3. **Retention and keys.** These must be done before real data is used.
4. **Carrier data feeds.** Start the talks early, because they take the longest.

### Risks and how I would handle them

- **Staff skip the reason code when they are busy.** Keep the list short, and let the dashboard show which jobs
  have no reason, so supervisors can follow up.
- **Carriers do not cooperate.** The tool keeps working from emails, as it does today; feeds are a bonus, not a
  requirement.
- **Staff trust the drafts too much.** The review screen always shows the sources, nothing is sent without
  approval, and weak or risky cases are handed to a person with no draft at all.

## AI assistance

The code and documents were written with the help of Claude Code (an AI coding assistant, a cloud model). To
respect the privacy rules, the assistant was not shown raw files that hold personal data (party master, Telegram
contacts, emails, closed cases, ID card scans). Local scripts printed masked summaries (column names, counts,
masked samples) for it to work from, and the scenario's web pages listing customer names were not opened. I
reviewed and tested every change and can explain the code and the choices.

## License

MIT. See [LICENSE](LICENSE).
