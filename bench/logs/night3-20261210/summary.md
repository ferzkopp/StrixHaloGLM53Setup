# Results: night3-20261210

| task | status | samples | truncated | errors | min | input tok | output tok | metrics |
|---|---|---|---|---|---|---|---|---|
| bfcl_multi | success | 50/50 | 0 | 0 | 56.2 | 200048 | 51295 | bfcl_scorer/accuracy=0.740; bfcl_scorer/stderr=0.063; bfcl_scorer/multi_turn_base_acc=0.740; bfcl_scorer/all=0.740; bfcl_scorer/multi_turn_base_sterr=0.063; bfcl_scorer/all2=0.063 |
| gpqa_diamond | error | 19/20 | 1 | 1 | 120.1 | 4242 | 128976 | choice/accuracy=0.842; choice/stderr=0.086 |
| simpleqa_verified | error | 144/145 | 3 | 1 | 380.1 | 3772 | 130951 | simpleqa_scorer/correct=0.194; simpleqa_scorer/not_attempted=0.257; simpleqa_scorer/incorrect=0.549; simpleqa_scorer/attempted=0.743; simpleqa_scorer/correct_given_attempted=0.262; simpleqa_scorer/f_score=0.223 |
| tau2_retail | success | 40/40 | 0 | 0 | 56.2 | 128891 | 50671 | retail_scorer/accuracy=0.900; retail_scorer/stderr=0.048 |
| writingbench | error | 8/9 | 1 | 1 | 270.1 | 19407 | 46540 | multi_scorer_wrapper/mean=6.425; multi_scorer_wrapper/Academic & Engineering=7.240; multi_scorer_wrapper/Finance & Business=5.067; multi_scorer_wrapper/domain1_mean=6.425; multi_scorer_wrapper/Technical Documentation=6.400; multi_scorer_wrapper/Internship Report=7.600 |
