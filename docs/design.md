# Design

## Users and who answers

| Who | Asks or does | Through |
| --- | --- | --- |
| Customer (importer, exporter, their staff) | "Why is my container held?", "Why was I charged D&D?", "What documents do you need?", in English or Malay | Telegram chat with the company bot |
| Operations executive | Reviews the drafted reply with its evidence and citations, edits, approves or rejects, writes manual replies; asks the staff chatbot about procedures, past cases and tickets | Web app (browser) |
| Supervisor | Same as operations for all tickets; watches overdue tickets, reassigns, checks who approved what | Web app |
| Admin | Users and roles, which Telegram chat belongs to which customer, procedure uploads; cannot open or approve tickets | Web app, CLI |

## Flow: one customer question

1. **Message in:** the customer writes in Telegram. The worker receives it (long polling) and stores a ticket:
   text encrypted, masked copy kept, one ticket per update.
2. **Agent (rules, in milliseconds):**
   - detects the language and intent (status, D&D, documents, missed vessel);
   - finds the job, B/L or container references;
   - checks the chat is linked to a customer, and that the jobs are that customer's;
   - checks for injection.
3. **Draft or hand-over:**
   - If the job's evidence names a cause with medium or high confidence and nothing conflicts, the agent builds a
     draft from the precomputed record: cause in plain words, hold dates, D&D days and amount with the split and
     payer, and the documents still needed from the current procedure. Sources are listed for the reviewer.
   - Otherwise the ticket says "Manual reply needed" and why.
   - Unlinked chats, unknown references and other customers' references get fixed replies with no details.
4. **Optional wording:** the cloud model may reword the draft (masked text only). The wording is kept only if
   every fact is unchanged.
5. **Review:** staff see a "pending" badge after sign-in, then open the ticket (draft, sources, timeline, D&D
   calculation, procedure links), edit if needed and approve. A ticket left waiting longer than
   `REVIEW_REMINDER_MINUTES` (120) sends one reminder email.
6. **Send:** the worker sends approved replies once, after checking the chat link again. Every step is in the
   ticket log.

Behind it, a batch pipeline (`fha ingest` → `docs` → `events` → `explain`, then `rag-build`) turns the exports
into linked, masked records. That is where causes and D&D are worked out, in plain code, before anyone asks.

## Architecture

![Architecture](architecture.png)

Source: [architecture.svg](architecture.svg). The red dashed line is the privacy boundary: everything inside runs
on the company machine; only masked text crosses it (red arrows).

## Data linking

| Source | Linked by | Result |
| --- | --- | --- |
| Job list, container list, charges | Job number; container numbers normalised (spaces, dashes, check digit) | One table keyed by job, B/L and container (100 jobs) |
| SE16 customs and permit tables | Job number | Customs status and dates, permit status and dates per job |
| Party master | Party id on the job | Customer of each job (masked as `[PARTY_n]`) |
| Ops tracker (5 sheets, different layouts) | Job number, header names matched by alias | 77 remarks, dated by row |
| Emails (575) | Job number (269), B/L (142), container (80), vessel + customer (22), vessel + voyage + old ETA for delay notices, sender domain + permit job (1); terminal congestion advisories kept terminal-wide; 45 not about shipments | Dated events with their source file |
| Documents (474 PDFs → 500 documents) | Job number, customs form number, permit number, B/L, container, invoice via packing list; OCR damage tolerated | 420 linked; 46 unlinked; 43 poor scans marked unreadable |
| Telegram chats | Admin-set link from chat id to party id | Which jobs a chat may hear about |
| Procedures | Procedure register (current version only) | 226 chunks with section and page |
| Closed cases | Case index | 180 cases, masked, 1,080 chunks |

When two references disagree, both are kept and shown, never guessed. Examples:
- 16 emails whose typed job number disagrees with their containers;
- a permit approved in SE16 while an email still says pending;
- a carrier saying cut-off was missed when the gate-in was before cut-off.

## Why AI versus plain code

AI is used only where wording or language understanding helps and a mistake can be caught:

- **Local model:** finding names in free text, as a second pass after rules.
- **Embeddings:** search in English and Malay.
- **Cloud model:** optional wording.

Everything that must be right is plain code with tests:

- linking;
- event rules;
- cause scoring;
- D&D arithmetic, split and payer;
- routing;
- every check on model output.

The details are in [harness.md](harness.md).

**Automated versus human:**
- Automated: reading, linking, masking, finding the cause, calculating D&D, drafting, reminders.
- Human: approving every reply, answering the cases the agent hands over, re-identifying names when needed,
  linking chats to customers.

## Assumptions

- **Scenario date:** "today" is 20 Nov 2026 (`TODAY`). Open holds are counted to that date.
- **Data access:** the exports and company files are the only data. There is no database access to the legacy
  system.
- **D&D:** follows TAR-01 v3 and POL-01:
  - Import free time runs from the discharge day; the return day is not charged.
  - Export detention runs from empty pickup to gate-in.
  - Port storage applies after 4 days, up to the sailing actually taken. If none is named, the next weekly
    sailing is used and marked as an estimate.
- **Weight differences:** a B/L versus packing-list gross weight difference under 2% is cosmetic. In the data,
  small differences are 0.3-1.4%; the real ones are 10% or more.
- **Evidence weights:** a carrier, customs or customer email weighs 3; our own email, a remark or a document
  weighs 2; a system field weighs 1. A status code says *what*, not *why*, so a field alone is not a stated
  reason.
- **Poor scans:** a scan with OCR confidence under 0.8 is "unreadable". The answer says so rather than guessing.
- **Model:** the cloud model `gpt-6-luna` is used through an OpenAI-compatible API; the local model is
  `qwen3.5:4b` on Ollama.
- **Time saved:** the "before" minutes are our estimates per step (see `eval/time_saved.md`).
