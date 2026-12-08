# Retrieval comparison: keyword vs semantic vs hybrid

44 answerable questions (10 in Malay, of which 4 held out from the glossary) and 8 off-topic questions, written by us, in `eval/rag_questions.json`. The held-out Malay questions were written before the glossary, but the glossary author had seen them, so treat that column as a sanity check rather than a blind test. Only current procedure versions are indexed. Embeddings: `text-embedding-3-small`. Questions are masked before they are embedded.

| Mode | Doc hit@1 | Doc hit@3 | Section hit@1 | Section hit@3 | Doc MRR | English doc hit@1 | Malay doc hit@1 | Held-out Malay doc hit@1 |
|---|---|---|---|---|---|---|---|---|
| keyword | 35/44 | 37/44 | 26/44 | 36/44 | 0.82 | 32/34 | 3/10 | 1/4 |
| semantic | 36/44 | 40/44 | 29/44 | 37/44 | 0.89 | 33/34 | 3/10 | 2/4 |
| hybrid | 37/44 | 40/44 | 28/44 | 38/44 | 0.89 | 33/34 | 4/10 | 2/4 |
| keyword + glossary | 41/44 | 43/44 | 33/44 | 42/44 | 0.96 | 32/34 | 9/10 | 3/4 |
| hybrid + glossary | 43/44 | 44/44 | 35/44 | 43/44 | 0.99 | 33/34 | 10/10 | 4/4 |

## 'No matching procedure' threshold

Top cosine score, answerable questions: min 0.434, median 0.625. Off-topic questions: max 0.374, median 0.263.

| Threshold | Answerable answered | Off-topic refused |
|---|---|---|
| 0.25 | 44/44 | 3/8 |
| 0.30 | 44/44 | 7/8 |
| 0.35 | 44/44 | 7/8 |
| 0.38 | 44/44 | 8/8 |
| 0.40 (used) | 44/44 | 8/8 |
| 0.42 | 44/44 | 8/8 |
| 0.45 | 42/44 | 8/8 |

The score is the cosine of the hybrid top hit, so a question is answered only when the best fused result is also semantically close. The cut-off sits in the gap between the highest off-topic score and the lowest answerable score. It was set on this same question set, so it is a starting value to watch in the logs, not a proven one.

Keyword search has no comparable cut-off: 5/8 off-topic questions still return a procedure because they share a word with it.

## Per question (rank of the right document / right section; '-' = not in top 10)

| Q | keyword | semantic | hybrid | keyword + glossary | hybrid + glossary | Hybrid + glossary top hit | Cosine |
|---|---|---|---|---|---|---|---|
| Q01 | 1 / 3 | 1 / - | 1 / 6 | 1 / 3 | 1 / 6 | SOP-IMP-01 2.1 | 0.692 |
| Q02 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | SOP-IMP-01 3.3 | 0.684 |
| Q03 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | SOP-IMP-01 6.2 | 0.793 |
| Q04 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | SOP-IMP-02 2.1 | 0.693 |
| Q05 | 1 / 2 | 1 / 1 | 1 / 2 | 1 / 2 | 1 / 2 | SOP-IMP-02 3.3 | 0.567 |
| Q06 | 1 / 1 | 1 / 2 | 1 / 1 | 1 / 1 | 1 / 1 | SOP-IMP-03 3.2 | 0.571 |
| Q07 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | SOP-IMP-03 3.4 | 0.643 |
| Q08 | 2 / 3 | 1 / 1 | 1 / 1 | 2 / 3 | 1 / 1 | SOP-IMP-04 5.1 | 0.566 |
| Q09 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | SOP-IMP-04 3.4 | 0.607 |
| Q10 | 1 / 3 | 1 / 4 | 1 / 3 | 1 / 3 | 1 / 3 | SOP-IMP-04 6.1 | 0.557 |
| Q11 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | SOP-IMP-05 3.2 | 0.692 |
| Q12 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | SOP-IMP-05 3.3 | 0.661 |
| Q13 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | SOP-IMP-06 2.1 | 0.625 |
| Q14 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | SOP-IMP-07 2.1 | 0.685 |
| Q15 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | SOP-IMP-07 2.2 | 0.642 |
| Q16 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | SOP-IMP-08 3.3 | 0.671 |
| Q17 | 1 / 5 | 1 / 2 | 1 / 2 | 1 / 5 | 1 / 2 | SOP-IMP-08 2.2 | 0.543 |
| Q18 | 1 / 3 | 1 / 3 | 1 / 2 | 1 / 3 | 1 / 2 | SOP-IMP-09 7.1 | 0.626 |
| Q19 | 1 / 1 | 1 / 1 | 1 / 3 | 1 / 1 | 1 / 3 | SOP-IMP-09 4.2 | 0.506 |
| Q20 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | SOP-EXP-01 6.1 | 0.630 |
| Q21 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | SOP-EXP-01 4.3 | 0.509 |
| Q22 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | SOP-EXP-02 3.1 | 0.738 |
| Q23 | 2 / 2 | 2 / 2 | 2 / 2 | 2 / 2 | 2 / 2 | GDE-01 4 | 0.434 |
| Q24 | 1 / 2 | 1 / 1 | 1 / 2 | 1 / 2 | 1 / 2 | SOP-EXP-03 2.1 | 0.608 |
| Q25 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | SOP-EXP-03 2.2 | 0.652 |
| Q26 | 1 / 2 | 1 / 1 | 1 / 1 | 1 / 2 | 1 / 1 | POL-01 4.3 | 0.692 |
| Q27 | 1 / 1 | 1 / 2 | 1 / 1 | 1 / 1 | 1 / 1 | POL-01 2.2 | 0.470 |
| Q28 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | POL-01 5.1 | 0.686 |
| Q29 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | POL-02 1.1 | 0.509 |
| Q30 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | TAR-01 2 | 0.675 |
| Q31 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | TAR-01 1.2 | 0.707 |
| Q32 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | TAR-01 4.1 | 0.736 |
| Q33 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | GDE-01 1.1 | 0.676 |
| Q34 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | GDE-01 2 | 0.598 |
| M01 | 1 / 2 | 2 / 2 | 1 / 1 | 1 / 1 | 1 / 1 | SOP-IMP-04 5.1 | 0.563 |
| M02 | - / - | 2 / 5 | 2 / 5 | 1 / 1 | 1 / 2 | SOP-IMP-03 2.1 | 0.510 |
| M03 | - / - | 5 / 5 | 5 / 5 | 1 / 2 | 1 / 1 | POL-01 4.3 | 0.484 |
| M04 | - / - | 4 / - | 9 / - | 1 / 1 | 1 / 1 | SOP-IMP-08 6.1 | 0.473 |
| M05 | - / - | 2 / 3 | 2 / 3 | 1 / 1 | 1 / 1 | SOP-IMP-09 6.2 | 0.438 |
| M06 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | 1 / 1 | TAR-01 2 | 0.669 |
| H01 | - / - | 1 / 2 | 1 / 2 | 1 / 1 | 1 / 1 | SOP-IMP-05 3.2 | 0.555 |
| H02 | 1 / 2 | 1 / 1 | 1 / 2 | 1 / 1 | 1 / 1 | SOP-IMP-07 2.1 | 0.620 |
| H03 | - / - | 4 / 4 | 4 / 4 | 1 / 1 | 1 / 1 | SOP-IMP-06 2.1 | 0.476 |
| H04 | - / - | 4 / 6 | 4 / 6 | 5 / 5 | 1 / 1 | POL-01 5.1 | 0.552 |
| N01 | answered | refused | refused | answered | refused | SOP-IMP-08 4.1 | 0.235 |
| N02 | answered | refused | refused | answered | refused | SOP-IMP-04 6.1 | 0.265 |
| N03 | refused | refused | refused | refused | refused | SOP-IMP-08 4.2 | 0.228 |
| N04 | refused | refused | refused | refused | refused | SOP-IMP-07 3.2 | 0.132 |
| N05 | answered | refused | refused | answered | refused | SOP-IMP-06 4.1 | 0.374 |
| N06 | answered | refused | refused | answered | refused | SOP-IMP-09 6.2 | 0.254 |
| N07 | refused | refused | refused | refused | refused | SOP-IMP-05 3.1 | 0.263 |
| N08 | answered | refused | refused | answered | refused | SOP-IMP-08 4.2 | 0.280 |
