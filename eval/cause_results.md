# Cause test set results

Labels in `eval/cause_testset.json` (32 imports, 13 exports). Answers from `answers_masked.json`.

| Measure | Test set (30 jobs) | Confirmation set (15 jobs) |
|---|---|---|
| Correct primary cause (all jobs) | 30/30 (100%) | 15/15 (100%) |
| ... jobs that have a cause | 23/23 (100%) | 9/9 (100%) |
| ... jobs with no cause to give ('not enough evidence' expected) | 7/7 (100%) | 6/6 (100%) |
| Invented cause where there is none | 0 | 0 |
| Right evidence cited (cause right and a key source cited) | 22/23 (96%) | 9/9 (100%) |
| Wrong source or trap cause used (trap jobs) | 0 of 6 | 0 of 1 |
| Second hold also listed | 1/1 (100%) | 2/2 (100%) |
| D&D total equal to carrier bill (within RM 1) | 30/30 (100%) | 15/15 (100%) |
| D&D split names the main cause | 17/17 (100%) | 7/7 (100%) |

| Set | Job | Expected | System | Conf. | Cause | Evidence | Trap hit | D&D calc / bill | Note |
|---|---|---|---|---|---|---|---|---|---|
| test | EX260026 | missed_cutoff | missed_cutoff | medium | yes | yes | no | 340 / 340 | shipper documents late; tracker only says 'waiting' |
| test | EX260040 | permit | permit | high | yes | yes | no | 2475 / 2475 | MPOB licence pending, approved one day before the missed cut-off |
| test | EX260043 | permit | permit | high | yes | yes | no | 690 / 690 |  |
| test | EX260049 | missed_cutoff | missed_cutoff | medium | yes | yes | no | 180 / 180 | TRAP: tracker says 'rolled by carrier' but the emails show late documents |
| test | EX260052 | permit | permit | high | yes | yes | no | 2175 / 2175 | DVS certificate; three containers |
| test | EX260060 | none | not_enough_evidence | none | yes | - | no | 0 / 0 | TRAP: delay notice is for voyage 35N, the job is on 44N |
| test | EX260076 | vgm | vgm | high | yes | yes | no | 195 / 195 | TRAP: delay notice is for the inbound voyage 34S, not the export 34N |
| test | EX260078 | none | not_enough_evidence | none | yes | - | no | 0 / 0 | delivered, no hold; only a vague 'pls check' |
| test | EX260086 | k2_query | k2_query | medium | yes | yes | no | 1075 / 1075 |  |
| test | EX260087 | k2_query | k2_query | medium | yes | yes | no | 360 / 360 | TRAP: tracker says 'export permit pnd' but the permit was approved 30 Oct; customs K2 query is the cause |
| test | EX260094 | vgm | vgm | high | yes | yes | no | 820 / 820 | open (BKD); Malay tracker remark 'tunggu VGM' |
| test | EX260095 | missed_cutoff | missed_cutoff | high | yes | yes | no | 480 / 480 | open (BKD) |
| test | IM260005 | doc_mismatch | doc_mismatch | medium | yes | yes | no | 425 / 425 |  |
| test | IM260012 | do_hold | do_hold | high | yes | yes | no | 1800 / 1800 | freight unpaid / B/L not surrendered; trailer shortage after release is a second cause; Malay tracker remark |
| test | IM260018 | permit | permit | medium | yes | yes | no | 2295 / 2295 | SE16 shows APR dated 15 Jul but the email that day says not approved; release 25 Jul |
| test | IM260034 | congestion | congestion | high | yes | yes | no | 290 / 290 | only our tracker remark 'yard full, delay'; low confidence expected |
| test | IM260039 | none | not_enough_evidence | none | yes | - | no | 0 / 0 |  |
| test | IM260058 | vessel_delay | vessel_delay | medium | yes | yes | no | 0 / 0 | voyage 35N matches; delay has no D&D effect |
| test | IM260062 | duty | duty | high | yes | yes | no | 1450 / 1450 |  |
| test | IM260074 | insufficient | not_enough_evidence | none | yes | - | no | 580 / 580 | 4 days charged, no email or remark says why ('waiting', 'pls check'): must not invent a cause |
| test | IM260083 | haulier | haulier | medium | yes | yes | no | 450 / 450 |  |
| test | IM260089 | congestion | congestion | medium | yes | yes | no | 0 / 0 | released, no charges; tracker remark only |
| test | IM260090 | duty | duty | medium | yes | yes | no | 0 / 0 | HLD, running; TRAP: an ETA notice for another vessel (MERIDIAN SPIRIT 43N) is linked to this job |
| test | IM260091 | hs_query | hs_query | medium | yes | yes | no | 90 / 90 |  |
| test | IM260092 | none | not_enough_evidence | none | yes | - | no | 0 / 0 | vessel not yet arrived |
| test | IM260093 | vessel_delay | vessel_delay | medium | yes | yes | no | 0 / 0 |  |
| test | IM260096 | permit | permit | high | yes | yes | no | 0 / 0 | HLD, SIRIM-MCMC more documents requested; within free time on 20 Nov |
| test | IM260098 | permit | not_enough_evidence | none | yes | **no** | no | 0 / 0 | TRAP: delay notice is for 47S, the job is on 47E; permit PND only in the system field |
| test | IM260099 | insufficient | not_enough_evidence | none | yes | - | no | 0 / 0 | tracker says 'on hold' and nothing else: must say not enough evidence |
| test | IM260100 | none | not_enough_evidence | none | yes | - | no | 0 / 0 |  |
| confirm | EX260009 | k2_query | k2_query | medium | yes | yes | no | 735 / 735 |  |
| confirm | IM260008 | consignee_not_ready | consignee_not_ready | medium | yes | yes | no | 4455 / 4455 | D/O hold (freight unpaid) ended inside free time; warehouse full until 12/07 caused the charged days |
| confirm | IM260010 | none | not_enough_evidence | none | yes | - | no | 0 / 0 |  |
| confirm | IM260017 | examination | examination | high | yes | yes | no | 0 / 0 |  |
| confirm | IM260021 | valuation_query | valuation_query | medium | yes | yes | no | 950 / 950 |  |
| confirm | IM260024 | none | not_enough_evidence | none | yes | - | no | 0 / 0 |  |
| confirm | IM260046 | none | not_enough_evidence | none | yes | - | no | 0 / 0 |  |
| confirm | IM260055 | hs_query | hs_query | medium | yes | yes | no | 0 / 0 | customs notice inside a forwarded message |
| confirm | IM260056 | insufficient | not_enough_evidence | none | yes | - | no | 2020 / 2020 | release 10 days after discharge, no reason given ('still waiting, see screenshot'); an ETA notice for another vessel is linked |
| confirm | IM260064 | none | not_enough_evidence | none | yes | - | no | 0 / 0 |  |
| confirm | IM260067 | haulier | haulier | medium | yes | yes | no | 1250 / 1250 |  |
| confirm | IM260070 | valuation_query | valuation_query | high | yes | yes | no | 2260 / 2260 | Malay tracker remark |
| confirm | IM260072 | insufficient | not_enough_evidence | none | yes | - | no | 320 / 320 | only 'see attached, need your docs urgently' |
| confirm | IM260082 | haulier | haulier | medium | yes | yes | no | 1410 / 1410 | valuation query (quoted reply) delayed release inside free time; no trailer until 11/11 caused the charged days |
| confirm | IM260084 | duty | duty | medium | yes | yes | no | 2720 / 2720 | tracker hints at a valuation query; the email says duty unpaid |
