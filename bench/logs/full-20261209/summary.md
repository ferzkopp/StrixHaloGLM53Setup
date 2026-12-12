# Results: full-20261209

| task | status | samples | truncated | errors | min | input tok | output tok | metrics |
|---|---|---|---|---|---|---|---|---|
| bfcl_multi | success | 10/10 | 0 | 0 | 11.6 | 40976 | 10546 | bfcl_scorer/accuracy=0.600; bfcl_scorer/stderr=0.163; bfcl_scorer/multi_turn_base_acc=0.600; bfcl_scorer/all=0.600; bfcl_scorer/multi_turn_base_sterr=0.163; bfcl_scorer/all2=0.163 |
| bfcl_single | success | 150/150 | 0 | 0 | 20.6 | 86814 | 18442 | bfcl_scorer/accuracy=0.767; bfcl_scorer/stderr=0.035; bfcl_scorer/simple_python_acc=0.895; bfcl_scorer/live_irrelevance_acc=0.724; bfcl_scorer/live_multiple_acc=0.763; bfcl_scorer/irrelevance_acc=0.800 |
| gpqa_diamond | error | 6/7 | 0 | 1 | 777.9 | 1627 | 135651 | choice/accuracy=1.000; choice/stderr=0.000 |
| humaneval | error | 27/28 | 0 | 1 | 867.8 | 4769 | 122844 | verify/accuracy=1.000; verify/stderr=0.000 |
| ifeval | error | 83/84 | 0 | 1 | 1068.7 | 4297 | 55139 | instruction_following/prompt_strict_acc=0.867; instruction_following/prompt_strict_stderr=0.037; instruction_following/prompt_loose_acc=0.904; instruction_following/prompt_loose_stderr=0.033; instruction_following/inst_strict_acc=0.901; instruction_following/inst_strict_stderr=0.028 |
| simpleqa_verified | error | 38/39 | 1 | 1 | 991.5 | 74294 | 35451 | schema_tool_graded_scorer/accuracy=0.237; schema_tool_graded_scorer/stderr=0.070 |
| tau2_retail | success | 8/8 | 0 | 0 | 28.6 | 242730 | 10972 | retail_scorer/accuracy=0.750; retail_scorer/stderr=0.164 |
| writingbench | error | 7/8 | 1 | 1 | 927.8 | 243724 | 50950 | multi_scorer_wrapper/mean=7.371; multi_scorer_wrapper/Academic & Engineering=8.350; multi_scorer_wrapper/Finance & Business=6.067; multi_scorer_wrapper/domain1_mean=7.371; multi_scorer_wrapper/Internship Report=8.200; multi_scorer_wrapper/Test Report=8.500 |
