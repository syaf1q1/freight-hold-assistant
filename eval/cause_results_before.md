# Cause test set results

30 held-out jobs (18 imports, 12 exports), labels in `eval/cause_testset.json`.

| Measure | Result |
|---|---|
| Correct primary cause (all jobs) | 26/30 (87%) |
| ... jobs that have a cause | 20/23 (87%) |
| ... jobs with no cause to give ('not enough evidence' expected) | 6/7 (86%) |
| Invented cause where there is none | 1 |
| Right evidence cited (cause right and a key source cited) | 20/23 (87%) |
| Trap jobs where a wrong source or trap cause was used | 2 of 6 |
| Second hold also found | 1/1 (100%) |
| D&D total equal to carrier bill (within RM 1) | 30/30 (100%) |
| D&D split names the main cause | 17/17 (100%) |

| Job | Expected | System | Conf. | Cause | Evidence | Trap hit | D&D calc / bill | Note |
|---|---|---|---|---|---|---|---|---|
| EX260026 | missed_cutoff | missed_cutoff | medium | yes | yes | no | 340 / 340 | shipper documents late; tracker only says 'waiting' |
| EX260040 | permit | permit | high | yes | yes | no | 2475 / 2475 | MPOB licence pending, approved one day before the missed cut-off |
| EX260043 | permit | permit | high | yes | yes | no | 690 / 690 |  |
| EX260049 | missed_cutoff | missed_cutoff | medium | yes | yes | no | 180 / 180 | TRAP: tracker says 'rolled by carrier' but the emails show late documents |
| EX260052 | permit | permit | high | yes | yes | no | 2175 / 2175 | DVS certificate; three containers |
| EX260060 | none | vessel_delay | medium | **no** | - | **yes** | 0 / 0 | TRAP: delay notice is for voyage 35N, the job is on 44N |
| EX260076 | vgm | vgm | high | yes | yes | no | 195 / 195 | TRAP: delay notice is for the inbound voyage 34S, not the export 34N |
| EX260078 | none | not_enough_evidence | none | yes | - | no | 0 / 0 | delivered, no hold; only a vague 'pls check' |
| EX260086 | k2_query | k2_query | medium | yes | yes | no | 1075 / 1075 |  |
| EX260087 | k2_query | missed_cutoff | medium | **no** | **no** | no | 360 / 360 | TRAP: tracker says 'export permit pnd' but the permit was approved 30 Oct; customs K2 query is the cause |
| EX260094 | vgm | vgm | high | yes | yes | no | 820 / 820 | open (BKD); Malay tracker remark 'tunggu VGM' |
| EX260095 | missed_cutoff | missed_cutoff | high | yes | yes | no | 480 / 480 | open (BKD) |
| IM260005 | doc_mismatch | doc_mismatch | medium | yes | yes | no | 425 / 425 |  |
| IM260012 | do_hold | do_hold | high | yes | yes | no | 1800 / 1800 | freight unpaid / B/L not surrendered; trailer shortage after release is a second cause; Malay tracker remark |
| IM260018 | permit | permit | medium | yes | yes | no | 2295 / 2295 | SE16 shows APR dated 15 Jul but the email that day says not approved; release 25 Jul |
| IM260034 | congestion | congestion | high | yes | yes | no | 290 / 290 | only our tracker remark 'yard full, delay'; low confidence expected |
| IM260039 | none | not_enough_evidence | none | yes | - | no | 0 / 0 |  |
| IM260058 | vessel_delay | vessel_delay | medium | yes | yes | no | 0 / 0 | voyage 35N matches; delay has no D&D effect |
| IM260062 | duty | duty | high | yes | yes | no | 1450 / 1450 |  |
| IM260074 | insufficient | not_enough_evidence | none | yes | - | no | 580 / 580 | 4 days charged, no email or remark says why ('waiting', 'pls check'): must not invent a cause |
| IM260083 | haulier | haulier | medium | yes | yes | no | 450 / 450 |  |
| IM260089 | congestion | congestion | medium | yes | yes | no | 0 / 0 | released, no charges; tracker remark only |
| IM260090 | duty | duty | medium | yes | yes | no | 0 / 0 | HLD, running; TRAP: an ETA notice for another vessel (MERIDIAN SPIRIT 43N) is linked to this job |
| IM260091 | hs_query | congestion | medium | **no** | **no** | no | 90 / 90 |  |
| IM260092 | none | not_enough_evidence | none | yes | - | no | 0 / 0 | vessel not yet arrived |
| IM260093 | vessel_delay | vessel_delay | medium | yes | yes | no | 0 / 0 |  |
| IM260096 | permit | permit | high | yes | yes | no | 0 / 0 | HLD, SIRIM-MCMC more documents requested; within free time on 20 Nov |
| IM260098 | permit | vessel_delay | medium | **no** | **no** | **yes** | 0 / 0 | TRAP: delay notice is for 47S, the job is on 47E; permit PND only in the system field |
| IM260099 | insufficient | not_enough_evidence | none | yes | - | no | 0 / 0 | tracker says 'on hold' and nothing else: must say not enough evidence |
| IM260100 | none | not_enough_evidence | none | yes | - | no | 0 / 0 |  |
