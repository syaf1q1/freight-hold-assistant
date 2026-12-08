# Time saved per question

One customer question such as "why is my container held?" or "why was I charged D&D?". **Before** minutes are assumptions per step. **After** minutes are measured on the prototype from the ticket log (`python tools/time_saved.py`): the customer message time, when the draft was ready, when a reviewer first opened the ticket, when they approved, and when the reply was sent.

| Step | Before (min) | | After step | After (min) |
|---|---|---|---|---|
| Read the chat, identify the customer, find the job in the legacy job system (by container or B/L) | 3 | | Read the chat, identify the customer, find the job | 0 (linked chat + reference lookup, automatic) |
| Check customs status (K1/K2) on the customs portal | 3 | | Customs, permit, emails, documents, tracker | 0 (events and document checks built in advance) |
| Check permit status with the agency / permit master | 2 | | D&D days, amount, split by cause and payer | 0 (code, TAR-01 / POL-01) |
| Search shipping-line, customs and customer emails for the job | 6 | | Procedure and what to tell the customer | 0 (cited in the draft) |
| Open scanned B/L, invoice, packing list and declaration; compare consignee, weight, quantity | 5 | | Message to draft ready (system, measured) | 0.02 (median of 6; max 0.02) |
| Read the Excel ops tracker remarks | 2 | | Reviewer reads draft and sources, edits if needed, approves (measured) | 1.90 (median of 1; 1.90-1.90) |
| D&D: look up free time and tariff, count days per container, split days by cause and payer | 8 | | Approved to sent (system, measured) | 0.07 |
| Find the procedure (or ask a senior) for what to tell the customer and who pays | 5 | |  |  |
| Write the reply | 4 | |  |  |
| Supervisor check, then send in Telegram | 2 | |  |  |
| **Total** | **40** | | | **2.0** |

Time saved on a drafted question: **38.0 minutes (95%)**.

Queue time (draft ready until someone opens it) is waiting, not work, and is left out of both columns; review reminders keep it under `REVIEW_REMINDER_MINUTES`.

Not every message gets a draft: in the held-out message set 36% of linked-customer messages went to a person (no evidence, conflicts, injection). Assuming 12 minutes for those (the ticket page still shows the timeline, evidence and D&D), the blended time is **5.6 minutes** per question, saving **34.4 minutes (86%)**.

Assumptions: the before steps follow the brief's description of today's work; the executive already knows the systems; one job per question; minutes exclude waiting for customs or carriers. Reviewed tickets counted for review time: 1. The reviewer was one person reading the draft and its sources before approving, so real staff who trust the tool more may be faster.

Left out of the review time: 5 ticket(s) approved less than 30 seconds after opening (#14 4 s, #15 9 s, #16 2 s, #17 4 s, #18 1 s), which is a click-through rather than a read. Their system times (message to draft, approval to send) are still counted above.
