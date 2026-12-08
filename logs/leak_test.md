# Leak test: texts sent to and received from the cloud model

`python tools/export_run_log.py`: 61 model calls recorded during the evaluation run; every system prompt, every text sent and every reply was checked by the leak guard (names and aliases from the party master, tracker and Telegram contacts; identity card, passport, phone, email and address patterns).

| Task | Direction | Texts checked | Leaks |
|---|---|---|---|
| draft | prompt | 14 | 0 |
| draft | received | 14 | 0 |
| draft | sent | 14 | 0 |
| explain | prompt | 31 | 0 |
| explain | received | 31 | 0 |
| explain | sent | 31 | 0 |
| rag | prompt | 16 | 0 |
| rag | received | 16 | 0 |
| rag | sent | 16 | 0 |

**Total: 183 texts, 0 leaks.**
