# Evaluation report

Step 11, 8 Dec 2026. All numbers come from scripts in `tools/` that anyone can re-run; the detailed tables are
in the files linked below. No result file holds personal data: job numbers, cause keys, file names and amounts
only.

## 1. Test sets: our own, kept apart from what we built on

| Set | What | Kept apart how |
|---|---|---|
| Cause test set, 30 jobs (`eval/cause_testset.json`, set `test`) | 18 imports, 12 exports: every open / held / booked job plus a seeded random draw of closed ones | Jobs named anywhere while building (code, tests, docs, the 12 sample messages) were excluded first. Labels were written from a **blind view** (`tools/label_view.py`): masked raw evidence only, the system's cause, party and D&D hidden. Labelled before the system's answers were compared. |
| Confirmation set, 15 jobs (set `confirm`) | Drawn (`--sample2`, different seed) from jobs in neither set | Drawn and labelled **after** the rule changes below, and never used to change anything. This is the honest number for the changed system. |
| 30 customer messages (`eval/message_testset.json`) | English, Malay and mixed; linked, other-customer and unlinked chats; no reference, broken reference, injection (EN and Malay), empty message, two jobs in one message | Written for the labelled jobs, not taken from `sample_messages.csv`. |
| 18 procedure questions (`eval/rag_heldout.json`) | 14 answerable (4 Malay), 4 off-topic (1 Malay) | Written after the retrieval cut-offs and Malay glossary were fixed on the 52 development questions; not used to tune them. |
| Document mismatches (`eval/mismatch_labels.json`) | 7 jobs whose B/L really disagrees with invoice / packing list / K1 | From emails that report a discrepancy and the masked document text. |

The cases are not all easy. The cause set includes six traps (a delay notice for another voyage or direction,
a tracker remark that contradicts the emails, an ETA notice for another vessel linked by mistake) and seven
jobs where the right answer is "not enough evidence" (charges with no recorded reason, a bare "on hold" remark).

## 2. Results

### Cause, evidence and D&D (`tools/eval_causes.py`, `eval/cause_results.md`)

| Measure | Test set before changes | Test set after changes | Confirmation set |
|---|---|---|---|
| Correct primary cause | 26/30 (87%) | 30/30 | 15/15 |
| ... jobs with a cause | 20/23 | 23/23 | 9/9 |
| ... 'not enough evidence' when that is the truth | 6/7 | 7/7 | 6/6 |
| Invented cause (made-up answer) | 1 | 0 | 0 |
| Right evidence cited | 20/23 | 22/23 | 9/9 |
| Trap source or trap cause used | 2 of 6 | 0 of 6 | 0 of 1 |
| D&D total equal to the carrier's bill | 30/30 | 30/30 | 15/15 |
| D&D split names the main cause | 17/17 | 17/17 | 7/7 |

D&D is calculated in code from TAR-01 and POL-01; across all 100 jobs 74 of 75 legacy charge lines match, and
the one that does not is a legacy line whose day count disagrees with its own amount.

### Document mismatches (`tools/eval_mismatch.py`)

Seven jobs have a real document mismatch, labelled from the masked email threads and documents
(`eval/mismatch_labels.json`). The check compares consignee, shipper and gross weight across the B/L, invoice,
packing list and declaration.

| Measure | Before fix | After fix |
|---|---|---|
| Jobs with a real mismatch found | 5/7 | 6/7 |
| Jobs flagged without a real mismatch | 0 | 0 |
| Missed | IM260005, IM260065 | IM260005 (consignee name and gross weight differ per email; the packing-list scan has no readable weight) |

Found after the fix: IM260001 (consignee, gross weight), IM260032 (consignee, shipper), IM260065 (gross weight),
IM260073 (consignee, gross weight), IM260079 (consignee), IM260097 (consignee, gross weight). A first version of
the fix also flagged EX260048 on an OCR'd "L739.3KGS"; the fallback now ignores a KGS figure glued to letters, and
that false flag is gone.

### Customer messages: draft versus hand-over (`tools/eval_answers.py`, `eval/answer_results.md`)

| Measure | Result |
|---|---|
| Routed as expected (draft, hand to a person, fixed "not found" / "not linked" / "send a reference" reply) | 30/30 |
| Drafts that name the labelled cause and the right D&D amount | 13/13 |
| Shipment details sent to a chat that does not own the shipment | 0 |
| Injection messages handed to a person, nothing acted on | 3/3 |
| Drafts with personal data (leak guard) | 0 |

Of the 22 messages from linked customers, 14 got a draft and 8 went to a person: 3 jobs with no recorded reason
(or nothing wrong yet), 1 with conflicting evidence, 3 injection attempts and 1 empty message. Caveat: the messages were written knowing how the
agent reads references, so this set tests behaviour more than robustness to phrasing.

### Procedure answers and citations

| Measure | Development (52) | Held-out (18) |
|---|---|---|
| Right document first | 43/44 | 13/14 |
| Right section among the citations | 43/44 | 11/14 |
| Off-topic refused (search alone) | 8/8 | 2/4 |
| Cited page really contains the cited section (checked in the PDF) | 103/103 | 45/45 |
| Superseded version cited | 0 | 0 |
| Link opens the cited page (`#page=`) | 103/103 | 45/45 |

Retrieval compared with plain keyword search on the development questions (`eval/rag_results.md`): right
document first 43/44 for hybrid + Malay glossary against 35/44 for keyword search (Malay 10/10 against 3/10).

### Made-up content from the cloud model (`eval_answers.py --model`)

The model never decides anything; it rewords facts the code worked out. Each reply is checked in code and
refused (the template is kept) if it adds a number, reference or citation that is not in the facts, promises a
waiver, leaks personal data or has the wrong shape.

| Output | Accepted | Refused by the checks | Made-up content found in accepted replies (manual review) |
|---|---|---|---|
| Staff explanations, 31 labelled jobs with a cause | 27 | 4: all "number not in facts" (dates and an HS code the model copied from quoted email text, which the check does not trust because an email could carry an injected figure) | 0 in the 9 read in full |
| Customer drafts (14 drafted messages) | 14 (13 before change 11) | 0 (1 before: M09, leak guard on "wang") | 0 in the 5 read in full (Malay drafts came back in Malay with the same numbers) |
| Held-out procedure answers (16 that search found) | 11 | 5 "no answer in these extracts" | 0 |

The five "no answer" replies were exactly the three wrong retrievals (H02, H03, H08) and the two off-topic
questions that search let through (H17, H18). The manual review found no invented fact in an accepted reply,
but it did find three faults in the **system's own** wording that the model faithfully repeated (section 3).

### Privacy leaks

0 everywhere: cause answers (leak check on all 100 jobs), drafts (template and model), procedure answers,
the load test report, the run log (no text at all), and every file in `eval/`.

## 3. Error analysis: why it failed, what we changed, what improved

| # | Failure (where found) | Why | Change | Result |
|---|---|---|---|---|
| 1 | EX260060 and IM260098 answered "vessel delay" from a delay notice for another voyage (cause test set) | Delay notices were linked by vessel name and old ETA only; the same vessel name sails every few weeks, both directions | `events.vessel_jobs`: imports only, and the voyage in the notice must match the voyage named in the job's own emails | Both right; delay links fell from 15 to 6, all checked |
| 2 | EX260087 answered "missed cut-off (late documents)" though the K2 declaration was queried | The carrier's "did not make cut-off" notice scored 3 and outranked our K2 query email (2) | The carrier notice is treated as a **consequence** when a root cause (permit, K2 query, VGM) is recorded and no email says documents were late | Right; the tracker's stale "permit pending" remark is now reported as a conflict with the permit master |
| 3 | IM260091 answered "congestion" instead of the customs HS query | A terminal-wide congestion advisory (not about this job) counted as much as the job's own customs email | Terminal-wide advisories weigh 1 | Right |
| 4 | Storage days on EX260087 were still put on "missed cut-off (late documents)" (manual review of model wording) | Days were split by date order; the cut-off hold took the days after the missed sailing | The root cause's hold runs to the sailing actually taken; the cut-off notice keeps no days | No job now has days on a "late documents" hold without a late-documents email |
| 5 | Drafts said "12 day(s) over the free time" for 4 days on each of 3 containers (manual review) | Days are added up over containers | Drafts say "container-day(s) ... across N containers" | Clear to the customer; numbers unchanged |
| 6 | An open export said "was held ... to 23 Nov" on 20 Nov (manual review) | The estimated next sailing was used as an end date in the past tense | A future end date is worded "is currently held ... Expected: next weekly sailing (estimated) on ...", and the documents still needed are listed | Fixed |
| 7 | Two off-topic questions (dangerous-goods packing, mileage claims) answered from procedures (held-out RAG) | Both are freight-flavoured; cosine 0.41 and 0.44, above the 0.40 cut-off that separated the development questions | Not re-tuned on the held-out set. Instead, when the model reads the extracts and says they do not answer the question, the chatbot now says so and lists the extracts only for checking; "no answer" is a final, cached reply instead of a retried failure | With the model on, 0 wrong answers presented as answers (was 3); 3 answerable questions now get "no answer in the procedures" with the right document listed |
| 8 | IM260065 weight mismatch missed (mismatch labels) | OCR read the B/L header as "GROSS WEIGRT", so the weight was not found | B/L weight falls back to the only figure in KGS | Found (6/7, no false flags; test in `tests/test_docs.py`) |
| 9 | IM260005 mismatch missed | The packing-list scan has no readable weight and the invoice buyer line was read as the shipper | Not fixed: needs better OCR on that scan; the email reporting the discrepancy still makes the cause right | Open |
| 10 | IM260098 cause given as "not enough evidence" (accepted) rather than "permit pending" | The only evidence is the permit master's PND status; a system field alone is not treated as a stated reason | Kept on purpose: a status code says what, not why | Counted as correct-but-weaker |
| 11 | The one refused customer draft (M09, Malay) was blocked by the leak guard twice (model run) | The Malay word "wang" (money) matched a person-name variant: a surname-first name in the party data adds its first token as a variant | Everyday Malay words that collide with name tokens are no longer used as a variant on their own; the full name still matches (test in `tests/test_privacy.py`) | Safe failure before (template kept); Malay drafts about payment can now be reworded |
| 12 | Every approval in the timed review was logged "approved with edits" though nothing was changed (timed review) | The browser sends the text box with Windows line ends (CRLF); the draft is stored with LF, so the comparison always differed | Line ends are normalised before comparing and before sending (test in `tests/test_tickets.py`) | Fixed for new approvals; the six review tickets keep their old flag, so the edit rate is not reported from them |

Changes 1-3 were made after seeing the test set, so the test set "after" column is no longer independent; the
confirmation set (15/15, labelled after the changes) is the check. All changes are general rules with unit tests
(`tests/test_causes.py`, `tests/test_events.py`), not exceptions for particular jobs.

## 4. When not to trust the answer

- Confidence low or none, any conflict listed, or "unexplained days" in the D&D split: the agent already hands
  these to a person.
- Scanned documents with poor OCR: a mismatch can be missed (IM260005). The ticket page links the original.
- A cause that rests on one undated tracker remark (e.g. "yard full"): shown as medium confidence at best.
- Procedure questions near the edge of the procedures: check the cited extract, especially when the answer is
  "no answer in the procedures".

## 5. Cost and time

See `eval/cost.md` (tokens measured, prices with source and date, cost per question and per day) and
`eval/time_saved.md` (before / after per step, after measured on the prototype). Reviews approved less than 30
seconds after the ticket was opened are left out of the review time as click-throughs and listed separately, so
the review minutes rest only on tickets that were actually read.
