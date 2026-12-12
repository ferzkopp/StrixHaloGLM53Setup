# Results: frontier-claude-haiku-4.5

| task | status | samples | truncated | errors | min | input tok | output tok | metrics |
|---|---|---|---|---|---|---|---|---|
| gpqa_diamond | success | 198/198 | 0 | 0 | 9.7 | 0 | 0 | choice/accuracy=0.621; choice/stderr=0.035 |
| humaneval | success | 80/80 | 0 | 0 | 3.4 | 0 | 0 | verify/accuracy=0.925; verify/stderr=0.030 |
| ifeval | success | 200/200 | 0 | 0 | 6.6 | 0 | 0 | instruction_following/prompt_strict_acc=0.835; instruction_following/prompt_strict_stderr=0.026; instruction_following/prompt_loose_acc=0.900; instruction_following/prompt_loose_stderr=0.021; instruction_following/inst_strict_acc=0.894; instruction_following/inst_strict_stderr=0.017 |
| simpleqa_verified | success | 200/200 | 0 | 0 | 5.1 | 0 | 0 | simpleqa_scorer/correct=0.060; simpleqa_scorer/not_attempted=0.715; simpleqa_scorer/incorrect=0.225; simpleqa_scorer/attempted=0.285; simpleqa_scorer/correct_given_attempted=0.211; simpleqa_scorer/f_score=0.093 |
| writingbench | success | 30/30 | 0 | 0 | 16.4 | 0 | 0 | multi_scorer_wrapper/mean=4.747; multi_scorer_wrapper/Finance & Business=4.800; multi_scorer_wrapper/Academic & Engineering=4.847; multi_scorer_wrapper/Politics & Law=3.800; multi_scorer_wrapper/Education=4.600; multi_scorer_wrapper/domain1_mean=4.747 |
