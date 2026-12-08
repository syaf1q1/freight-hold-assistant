# Privacy Design Note and DPIA

Freight Hold Assistant, Selat Bestari Logistics (Port Klang). Author: Mohamad Syafiq Syazwan Bin Mohamad Salim.
Written 8 Dec 2026. This is a teaching exercise, not legal advice.

**Summary.** Everything that holds personal data is read and processed on the company machine in Malaysia.
The cloud services (OpenAI, overseas) receive only **masked** text: names, identity numbers, phones, emails and
addresses are replaced by tokens such as `[PARTY_3]` or `[PERSON_15]` before any text leaves, and a leak guard
blocks anything that still looks personal. Identity card images and identity numbers never leave and are never
indexed. Only staff, through the token vault on the company machine, can turn tokens back into names. Every
customer reply is approved by a person before it is sent.

## 1. Personal data map

Where personal data appears in what we are given, and what the system does with it. "Token" means replaced by a
stable token from the vault (same value, same token); "drop" means never copied into anything the model, the
index or the logs can see.

| Source | Personal data in it | Handling |
| --- | --- | --- |
| `SE16_PTYMST.txt` (party master, 44 parties) | `NAME` (companies and sole proprietors, who carry a person's name), `ADDR`, `REGNO`, `NRIC`, `CONTACT`, `PHONE`, `EMAIL` | Field policy (`gateway.PARTY_POLICY`): name, address, registration no., contact, phone and email are tokens; **`NRIC` is dropped**; party id, type and country are kept. The unmasked party master never goes to a model. Its values feed the masking dictionary |
| `LEGACY_JOB_LIST.txt` | customer name per job | Token (`[PARTY_n]`) via the party id |
| `LEGACY_CONTAINER_LIST.csv`, `LEGACY_CHARGES.csv`, `SE16_CUSREF.txt`, `SE16_PRMMST.txt`, `REF_*.csv` | none found (jobs, containers, dates, amounts, form and permit numbers) | Kept: business data needed to explain a hold |
| `Ops_Tracker.xlsx` (5 sheets) | `PIC` (staff name), `Cust Contact` (customer contact), free-text `Remarks` (EN/Malay; names, phones) | PIC is a token; customer contact column is dropped (not needed); remarks are masked as free text (rules, dictionary, local model) |
| `emails/` (575 `.eml`) | From/To/Cc names and addresses, greetings and signatures, phone numbers, possibly IC numbers in the body | Header names go into the dictionary so greetings and signatures are masked; each whole email address becomes one token; bodies masked as free text with the local-model pass; IC patterns become `[NRIC_n]` and the leak guard refuses any IC pattern on the way out |
| `documents/` (474 PDFs, 500 documents) | Shipper, consignee and notify-party names and addresses, phones, signatures and handwriting (images), **34 ID card pages** | Text layer or local OCR (RapidOCR); **ID card pages are recognised and dropped before OCR text is cached**; OCR text masked like free text; for staff viewing, page images are redacted (personal-data lines and ink such as signatures and handwriting blacked out). Proof: `tools/redaction_check.py` re-reads 198 redacted scanned pages with OCR: 0 still show personal data |
| `company_files/closed_cases/` (180 PDFs) | Names, phones and emails of customers, staff and carriers in the narrative | Masked by the gateway (local-model pass on) before chunking and indexing; 180 redacted case PDFs (850 areas removed and re-checked) so case links show no personal data |
| `company_files/procedures/` | none (company procedures and tariffs) | Indexed as they are (current versions only) |
| `company_files/telegram_contacts.csv` | chat id, company, contact name, phone | An admin imports it as chat links (`link-chats`); names and phones go into the masking dictionary |
| Customer messages (Telegram) | The sender's chat id, any names, phones, IC numbers they type | Text stored **encrypted** (Fernet, `VAULT_KEY`) plus a masked copy; only the masked copy is used by search, logs and the model; customer words are never copied into a draft |
| What we create: `data/app.db` | Chat ids (plain, needed to reply), encrypted customer text, staff usernames, display names, emails, scrypt password hashes, audit log with IP addresses | Local only; never committed; role-based access; audit log is append-only |
| What we create: `data/vault/` | The real values behind every token | Values encrypted with `VAULT_KEY`; lookup by keyed HMAC, so the file is useless without the key |
| What we create: `data/ocr_cache/` | Raw OCR text of scanned documents (ID card pages excluded) | Local only, never committed; deleted with the source documents |
| What we create: `data/clean/`, `data/index/`, `data/cache/llm/`, `data/logs/` | Masked text only; the run log holds no text at all | Checked by the leak guard when written |

## 2. Privacy gateway

The gateway (`src/fha/privacy/`) is the only way text reaches a model, the search index or a log.

1. **Structured fields** are masked per field with an explicit policy (keep / token / drop / free text). A field
   not listed in the policy is dropped, so a new column cannot leak by accident.
2. **Free text** (email bodies, remarks, OCR text, closed cases, customer messages) goes through, in order:
   the dictionary of known names, addresses, phones and emails (party master, tracker, Telegram contacts, email
   headers, with variants and OCR-damaged forms); patterns for Malaysian IC numbers, passports, phones, emails
   and addresses; then the **local model** (Ollama `qwen3.5:4b`, on this machine) as a second pass for names the
   rules missed. The model only proposes; code accepts a proposal only if the exact text occurs in the input,
   is not a business identifier and looks like a name. If Ollama is down, masking still runs on the rules and
   the result records that the local pass did not run.
3. **OCR output and images:** ID card pages are detected and dropped before their text is stored; signatures,
   handwriting and other unreadable ink are blacked out in the page images that staff see; OCR text is masked
   like any free text.
4. **Tokens** come from the vault: the same value always gives the same token, so the model can tell that two
   emails are from the same person without knowing who. IC numbers in structured records are dropped, not
   tokenised: nothing ever needs them.
5. **Leak guard** (`PrivacyGateway.leaks` / `guard`): before any text leaves (model prompt, embedding input,
   stored answer, draft), it is checked again for dictionary names and personal-data patterns. A hit blocks the
   call and the template answer is used. Model replies are checked the same way before use.

Tests: `tests/test_privacy.py` (46 tests: field policies, patterns, OCR-damaged names, Malay words that look like
names, vault, leak guard).

## 3. What the AI must never see, and how we prove it

The cloud model and the embedding service must never see: real names (people or companies), identity card or
passport numbers, ID card images, phone numbers, email addresses, street addresses, signatures, or the unmasked
party master. They also never see raw documents or emails, only short masked extracts chosen by code.

Evidence (all reruns are commands in this repository):

| Check | Result |
| --- | --- |
| Every text sent to and received from the cloud model during the evaluation: system prompts, user messages, replies (`python tools/export_run_log.py`, `logs/leak_test.md`) | **183 texts, 0 leaks** (61 calls: explanations, procedure answers, customer drafts) |
| Masked shipments, events, documents and answers written to `data/clean` (`fha ingest/docs/events/explain`) | 0 leaks |
| Search index: procedure chunks and masked closed-case chunks (`fha rag-build`) | 0 leaks |
| Customer drafts in the held-out message test (`eval/answer_results.md`) | 0 drafts with personal data |
| Redacted page images re-read with OCR (`tools/redaction_check.py`) | 198 pages, 0 with personal data |
| Stored ticket text (masked copies) | 0 leaks |
| Run log `logs/llm_runs.jsonl` | holds no text by design: time, model, prompt id and hash, tokens, outcome |
| Repository files (`eval/`, `tools/`, `docs/`) scanned with the same leak guard before publishing | 0 leaks |

`logs/masked_examples.md` shows one complete request and reply per task exactly as the model saw them.

## 4. Data minimisation

- The model rewords facts that code has already worked out; it is not asked to find them. It receives one masked
  record for one job (cause, dates, D&D split, short masked evidence quotes), or the numbered procedure extracts
  for one question, or one draft reply. It never receives the whole dataset, a whole email or a document.
- The tracker's customer contact column, the party master's IC number and ID card pages are dropped entirely.
- The model is optional (`AGENT_MODEL_WORDING=0` and no `--model` flag gives template answers). With it off,
  nothing but embeddings leaves the machine, and keyword search still works if embeddings are off too.
- Closed cases are matched on the question, what happened and the cause only.

## 5. Cross-border transfer and transfer impact assessment

Section 129 of the PDPA, as amended by the Personal Data Protection (Amendment) Act 2024, allows a transfer of
personal data outside Malaysia when the destination has a law substantially similar to the PDPA or ensures an
adequate level of protection, or when one of the conditions in section 129(3) applies. The Commissioner's
Cross Border Personal Data Transfer Guideline (April 2025) describes how to assess this, including a transfer
impact assessment (TIA) and record keeping.

**What leaves Malaysia**

| Recipient | What is sent | Personal data? |
| --- | --- | --- |
| OpenAI API (`gpt-6-luna`), USA | Masked job records, masked procedure questions with procedure extracts, masked draft replies | Pseudonymised: tokens instead of identifiers. Only the company can re-identify them, so we treat them as personal data and apply the safeguards below |
| OpenAI API (`text-embedding-3-small`), USA | Procedure text; masked closed-case chunks; masked staff questions | Procedure text: none. Cases and questions: pseudonymised as above |
| Telegram, overseas | Customer messages (sent by the customer) and approved replies; chat ids | Yes: the customer's own chat and the reply about their own shipment |
| Company mail server (SMTP) | Reminder emails to staff: ticket number, waiting time, sign-in link | Staff email addresses only; no customer data |

**Transfer impact assessment (short form)**

| Question | Answer |
| --- | --- |
| Why transfer at all? | Better wording and better search (Malay and English) for little cost. Not essential: the system works with both off |
| Could it be done without personal data? | Yes, and it is: only masked text leaves. Re-identification needs the vault and `VAULT_KEY`, which never leave the company machine |
| Recipient safeguards | Business API terms with a data processing addendum; API data not used for training by default; deletion after a short retention window (check the current OpenAI terms before go-live; ask for zero data retention) |
| Our safeguards | Masking, leak guard on every call, data minimisation, model optional, text-free logs, daily token budget, encrypted API key in `.env` only |
| Risk if the provider is breached or compelled to disclose | Low: the attacker gets tokens, job numbers, dates and amounts, not names, IC numbers or contacts. Residual risk: a masked quote could still describe a situation specific enough to guess the company. Mitigation: short quotes only, local-model second pass |
| Telegram | The customer chose Telegram and starts the chat; replies are needed to answer them (a transfer the data subject asked for, in the sense of section 129(3)). We send only approved replies, only to the chat linked to that customer, with no other customer's data; unlinked chats get a fixed reply with no shipment details. Staff are told not to ask customers to send IC copies over Telegram |
| Record kept | This note plus `logs/llm_runs.jsonl` (each call: time, model, prompt, tokens) |
| Review | When the model, provider or data changes, and at least every year |

**Honest remaining risk:** masking is rules plus a small local model, not perfect. A name spelled in a way the
dictionary and the local model both miss would leave the machine inside a masked quote. The leak guard catches
known names in any spelling it has seen, and the tests and evaluation found no leak, but this is evidence on our
data, not a guarantee.

## 6. Re-identification by staff only

Staff open the evidence screen for a job (`/jobs/<job>`), which shows the masked view. The **Show real names**
button re-identifies tokens through the vault on the server, for operations and supervisors only, and writes the
reveal (who, when, which job) to the append-only audit log. The model never sees the vault, and the vault is
useless without `VAULT_KEY`. Admins cannot open tickets or evidence.

## 7. Access control, logs, retention and deletion

- **Access:** sign-in with scrypt-hashed passwords, roles checked on the server for every route (operations,
  supervisor, admin; see `docs/security.md`). The data folder, vault and `.env` are on the company machine only.
- **Logs:** the model run log holds no text. The audit log holds ids and masked text only. Web server logs do
  not include message text. Nothing in `logs/` in this repository holds personal data.
- **Retention (designed, not automated in the prototype):**

| Data | Keep | Then |
| --- | --- | --- |
| Customer message text (encrypted) and its masked copy | 12 months after the ticket closes | Delete the text; keep the ticket row, decision and audit entries |
| Tickets, approvals, audit log | 7 years (commercial records) | Delete |
| OCR cache, masked copies, index, model cache | Rebuildable; as long as the source documents are kept | Rebuild after a source is deleted |
| Vault entries | As long as any source holds the value | Delete the entry; its token then cannot be re-identified |
| Model provider | Provider's API retention window (zero data retention requested) | Provider deletes |

- **Deletion request:** find the party's tokens in the vault, delete the source records the company is not
  obliged to keep, delete the vault entries and rebuild `data/clean` and the index.

## 8. Human review

- No reply reaches a customer without a person approving it (operations or supervisor; admin cannot). The text
  is re-checked against the chat link when it is sent.
- When evidence is missing, weak or conflicting, or the message looks like an attempt to give the system
  instructions, the agent writes no draft: the ticket says "Manual reply needed" and why.
- Edits are stored as a diff with who made them; the approver sees the sources, timeline and D&D calculation.
- The system decides nothing about a person (no scoring, no profiling); it explains shipment holds. Payers are
  taken from the company's own policy POL-01, and the draft never promises a waiver.

## 9. Telegram: what customers may be sent, and how a chat is verified

- A chat is linked to a customer only by an admin (from the company's `telegram_contacts.csv`, or by hand), and
  the link is audited.
- Shipment details are sent only for jobs that belong to the linked customer. Another customer's or an unknown
  reference gets the same "not found" reply, so the reply does not reveal whether the job exists. Unlinked chats
  get a fixed reply with no details.
- Replies contain the job, container and B/L numbers, dates, the reason in plain words, days and amounts, and the
  documents needed. Never other customers, staff names, internal remarks or identity numbers.
- Telegram is an overseas service (section 5). The bot token is a secret in `.env` and never appears in logs.

## 10. Search index

Procedures are public company documents and are indexed as they are. Closed cases are masked by the gateway
(local-model pass on) **before** chunking, so the keyword index, the vectors and the chatbot answers only ever
hold tokens. Staff questions are masked before they are embedded or logged. Links to closed cases open the
redacted PDFs only.

## 11. Breach response plan (short)

1. **Contain (hour 0-4):** revoke and rotate the affected secret (`LLM_API_KEY`, `TELEGRAM_BOT_TOKEN`,
   `VAULT_KEY`, `APP_SECRET_KEY`), disable affected accounts, stop the worker if replies are at risk.
2. **Assess (by hour 24):** what data, how many people, whether real values or only tokens were exposed (the run
   log, audit log and ticket log show who did what and what was sent).
3. **Notify:** if it is a notifiable breach (likely significant harm, or more than 1,000 people), notify the
   Personal Data Protection Commissioner as soon as practicable and within **72 hours**, and the affected people
   without unnecessary delay (the Data Breach Notification Guideline, in force 1 June 2025, sets 7 days after
   notifying the Commissioner). The DPO leads; management is informed.
4. **Recover and learn:** fix the cause, add a test, record the breach in the breach register (kept at least
   2 years), update this note.

A token leak alone (masked text) is low risk; a vault plus `VAULT_KEY` leak is treated as a breach of all
personal data.

## 12. Data protection impact assessment (DPIA)

Following the structure of the Commissioner's DPIA Guideline (April 2026).

| Item | Assessment |
| --- | --- |
| Processing | Answer customers' and staff's questions about container holds and D&D charges using shipment records, emails, documents, procedures and closed cases; draft Telegram replies for staff approval |
| Necessity and proportionality | Answering a customer about their own shipment is part of the service contract. The system uses less personal data than today's manual process (staff now see masked views first; identity data is dropped) |
| Data subjects | Customers' contact persons, sole proprietors, consignees and shippers, carrier and agency staff, our own staff |
| Personal data | Names, addresses, phones, emails, registration and identity numbers, ID card images, signatures; no sensitive personal data is needed and none is processed on purpose |

| Risk | Likelihood | Impact | Controls | Residual |
| --- | --- | --- | --- | --- |
| Personal data sent to the overseas model | Low | Medium | Gateway, local-model second pass, leak guard on every call, evaluation leak test 0 of 183 | Low |
| ID card image or IC number exposed | Low | High | ID pages dropped before OCR cache; NRIC dropped from records; IC pattern always blocked; redacted images re-checked | Low |
| Shipment details sent to the wrong customer | Low | High | Admin-only chat links; ownership check when drafting and again when sending; same reply for unknown and other customers' references; tests | Low |
| Reply sent without review, or with invented facts | Low | Medium | Approval required (server-side), model only rewords checked facts, numbers and citations checked, template fallback | Low |
| Prompt injection in a message, email or document | Medium | Medium | Injection patterns send the ticket to a person; quoted text is data in every prompt; the model cannot act, only word text | Low |
| Staff misuse (browsing names) | Low | Medium | Masked views by default; reveals audited; role-based access; append-only audit | Low |
| Theft of the laptop or data folder | Low | High | Customer text and vault values encrypted; key in `.env` (production: a secrets manager and disk encryption) | Medium until disk encryption and a key store are in place |
| Retention longer than needed | Medium | Low | Retention table above | Medium until the purge job is built |

**Decision:** proceed with the controls above; before production, add disk encryption, a key store, the
automated retention purge, a signed data processing agreement with the model provider, and appoint (or confirm)
the DPO.

## Sources (checked 8 Dec 2026)

- Personal Data Protection Act 2010 (Act 709), and the Personal Data Protection (Amendment) Act 2024 (Act A1727):
  section 129 (cross-border transfer), section 12A (data protection officer), section 12B (breach notification).
- Personal Data Protection Commissioner, *Cross Border Personal Data Transfer Guideline* (29 April 2025).
  Summary: [Mayer Brown, July 2025](https://www.mayerbrown.com/en/insights/publications/2025/07/from-legislative-reform-to-practical-guidance-key-amendments-to-malaysias-pdpa-and-the-launch-of-cross-border-transfer-guidelines),
  [CMS](https://cms.law/en/int/legal-updates/malaysian-guidelines-on-cross-border-data-transfers).
- Personal Data Protection Commissioner, *Data Breach Notification Guideline* and *Data Protection Officer
  Guideline* (issued 25 Feb 2025, in force 1 June 2025). Summary:
  [DLA Piper](https://privacymatters.dlapiper.com/2025/03/malaysia-guidelines-issued-on-data-breach-notification-and-data-protection-officer-appointment/).
- Personal Data Protection Commissioner, *Data Protection Impact Assessment Guideline*, *Data Protection by
  Design Guideline* and *Automated Decision-Making and Profiling Guideline* (30 April 2026). Summary:
  [Allen & Gledhill](https://www.allenandgledhill.com/perspectives/publications/bulletins-malaysia/2026/pdp-commissioner-launches-guidelines-on-data-protection-impact-assessment-automated-decision-making-and-profiling-and-data-protection-by-design/).
- Draft *Artificial Intelligence and Personal Data Protection Framework* (public consultation 5-23 Oct 2026; not
  yet issued as far as we found):
  [Baker McKenzie](https://www.bakermckenzie.com/en/insight/publications/2026/10/malaysia-consultation-on-proposed-ai-and-personal-data-protection-framework).
- The official texts are on the Personal Data Protection Department site (pdp.gov.my); the summaries above
  were used to find them. Check them again before relying on this note.
