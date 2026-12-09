# Demo video: shot list (3 minutes at most)

The brief asks the video to show:
- a customer message;
- the drafted reply with its citations;
- approval;
- the sent reply;
- a reminder email;
- the staff chatbot;
- one hard case.

It must show **no personal data** on screen.

## Before recording

1. In `.env`, set `REVIEW_REMINDER_MINUTES=1` so a reminder arrives during the take. Set it back to 120 after
   recording.
2. Start the legacy system and its test tools, then `python -m fha serve`.
3. Sign in as a **supervisor** test user in one browser window, and prepare the messages (below).
4. Close every other tab. Turn off notifications. Do not have `.env`, `data/` or the exports open anywhere.
5. Use a screen recorder that captures one window only (for example the Xbox Game Bar, `Win+G`, records the
   active window).

## Never on screen

- The simulator's customer pages that list customer or company names, and its "Show real names" button. Use the
  command below to send messages instead.
- **Show real names** on a job page.
- `.env`, the vault, `data/`, raw emails, PDFs, the Excel tracker or the party master.
- Admin pages with chat links. The **Users** page shows test usernames only, which is fine, but skip it to save
  time.
- Terminal output other than the commands below.

## Messages

Post the customer messages from a terminal. Nothing personal appears on screen.

```powershell
.venv\Scripts\python tools\time_saved.py --send 2
```

This posts two held-out owner messages that should get drafts. For the hard case, open a ticket already in
**All open** with status "Manual reply needed" (an injection attempt or conflicting evidence). Check its
reason line before recording.

## Final video (9 Dec 2026, new design)

2 min 41 s, 720p, no sound; captions on screen. The web screens were recorded in a clean browser with the test
accounts (ops, admin, supervisor); the Telegram and mailbox shots are from the first recording. All frames were
checked for personal data, tokens and private browser content before publishing.

| Start | Shot | Shows (brief item) |
| --- | --- | --- |
| 0:00 | Title card | - |
| 0:05 | Architecture diagram: the privacy boundary | The cloud model only sees masked text |
| 0:13 | Phone: a customer asks on Telegram | Customer message |
| 0:25 | Phone: fixed reply to an unlinked chat | Sent reply; no shipment data for an unlinked chat |
| 0:33 | Ticket queue (counts, tabs, list) | Tickets waiting for review |
| 0:42 | Ticket 4: masked message, notes, proposed reply, sources | Drafted reply with its citations |
| 0:55 | The cited SOP opens at the cited page | Citation check |
| 1:03 | Ticket 7: weak evidence, no draft | Hard case |
| 1:15 | Ticket 20: approve, then the Approved status | Approval |
| 1:27 | Assistant: a D&D question answered with SOP pages and similar closed cases | Staff chatbot |
| 1:52 | Admin: procedure documents and versions | Procedures the assistant cites |
| 2:03 | Test mailbox: reminder emails | Reminder email |
| 2:12 | Supervisor: overdue tickets | Overdue view |
| 2:20 | Audit log: who approved what, and the action log | Audit trail |
| 2:35 | End card with the repository link | - |

The plan below was written before recording.

## Shots

| Time | Shot | Say |
| --- | --- | --- |
| 0:00-0:15 | The architecture diagram (`docs/architecture.png`), with the privacy boundary highlighted | "Customers ask on Telegram why their container is held. Everything personal stays inside this red line; the cloud model only sees masked text." |
| 0:15-0:30 | Terminal: run the send command. Then the browser: **Tickets** with the pending badge | "A customer message arrives. Within a second it is a ticket with a drafted reply, and the badge shows it waiting." |
| 0:30-1:15 | Open the ticket. Show the drafted reply, then scroll through sources, timeline, D&D calculation and procedure citations. Click one citation: the procedure PDF opens at the cited page | "The cause, dates, days and amount are worked out in code from the emails, documents and system fields. Every claim has a source, and the procedure link opens the exact page." |
| 1:15-1:35 | Edit one word, then **Approve**. Show the status move to Sent, and the ticket log (received, drafted, opened, approved, sent) | "Nothing goes to the customer until a person approves. Edits are recorded." |
| 1:35-1:50 | The sent reply as the customer sees it. Either your own BotFather bot in Telegram with a made-up job, or the simulator chat view, zoomed so only the message text shows | "The customer gets the approved reply, and only for their own shipment." |
| 1:50-2:15 | Hard case: open the "Manual reply needed" ticket (injection attempt, or conflicting permit evidence). Show the reason line | "When a message tries to instruct the system, or the evidence conflicts, there is no draft: it goes to a person with the reason." |
| 2:15-2:30 | The test mailbox at `localhost:8082`, showing only the reminder email: ticket number, waiting time, link | "A ticket left waiting gets one reminder email, which survives restarts. It has no customer data." |
| 2:30-2:55 | **Assistant** (staff chatbot). Ask "dokumen apa perlu untuk query HS code?", then "which tickets are overdue?" | "Staff can ask about procedures in English or Malay, with citations, and about tickets within their role." |
| 2:55-3:00 | README on GitHub | "Evaluation, privacy note and cost are in the repository." |

## After recording

- Watch the whole video frame by frame for names, phone numbers, emails or ID cards. Re-record if any appear.
- Upload it, either:
  - by dragging the MP4 into a GitHub issue or README edit box, which creates a `user-images` link that plays
    inline; or
  - by adding the MP4 to the repository (under 100 MB).
- Put the link on its own line in the README under **Demo video**.
- Set `REVIEW_REMINDER_MINUTES` back to 120.
