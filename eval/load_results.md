# Load test

Run 2026-12-08 14:59 with `python tools/load_test.py --per-chat 4 --staff 12 --seconds 45`. Separate app copy (port 5055, own database) against the Telegram simulator; worker inside the server; model wording off.

## What happened

- 84 customer messages from 21 chats, sent 32 at a time.
- The server was **force-killed** after 42 messages; the other 42 were sent while it was down; then it was restarted.
- 12 staff sessions (10 operations, 2 supervisors) used the ticket list, ticket pages, the pending-count API and the chatbot at the same time.
- Every draft waiting for review was approved by **two supervisors at the same moment**.
- All messages became tickets and were processed 58 s after the restart (whole run 79 s).

## Checks

| Check | Result |
|---|---|
| Messages sent / tickets created | 84 / 84 (none lost) |
| Telegram updates stored twice | 0 |
| Drafts approved twice in the race | 0 of 56 (56 approved exactly once) |
| Replies sent twice | 0 |
| Tickets by status at the end | Manual reply needed 28, Sent 56 |

## Response times (ms)

| Request | Count | Errors | p50 | p95 | max |
|---|---|---|---|---|---|
| GET /api/pending | 1620 | 0 | 5 | 19 | 162 |
| GET /tickets | 1620 | 0 | 7 | 29 | 377 |
| GET /tickets/<id> | 13 | 0 | 51 | 116 | 122 |
| POST /chat (ticket question) | 1620 | 0 | 9 | 29 | 1288 |
| POST approve (race) | 112 | 0 | 73 | 112 | 158 |
| customer send (simulator) | 84 | 0 | 88 | 117 | 1111 |

Errors are connection failures or HTTP 5xx; 403/404/409/429 are expected answers (for example a customer send while the server is down is accepted by the simulator and still reaches the bot).
