# Results: night2-20261210

| task | status | samples | truncated | errors | min | input tok | output tok | metrics |
|---|---|---|---|---|---|---|---|---|
| gpqa_diamond | error | 11/12 | 4 | 1 | 537.9 | 5037 | 166587 | choice/accuracy=0.636; choice/stderr=0.152 |
| gpqa_diamond | error | 21/22 | 5 | 1 | 240.2 | 7765 | 272586 | choice/accuracy=0.619; choice/stderr=0.109 |
| humaneval | error | 10/11 | 1 | 1 | 315.2 | 2114 | 81750 | verify/accuracy=0.900; verify/stderr=0.100 |
| humaneval | error | 28/29 | 0 | 1 | 612.9 | 4936 | 99440 | verify/accuracy=0.964; verify/stderr=0.036 |
| ifeval | success | 117/117 | 0 | 0 | 61.1 | 5857 | 75946 | instruction_following/prompt_strict_acc=0.812; instruction_following/prompt_strict_stderr=0.036; instruction_following/prompt_loose_acc=0.863; instruction_following/prompt_loose_stderr=0.032; instruction_following/inst_strict_acc=0.880; instruction_following/inst_strict_stderr=0.024 |
| ifeval | success | 117/117 | 0 | 0 | 67.1 | 5858 | 83837 | instruction_following/prompt_strict_acc=0.778; instruction_following/prompt_strict_stderr=0.039; instruction_following/prompt_loose_acc=0.846; instruction_following/prompt_loose_stderr=0.033; instruction_following/inst_strict_acc=0.859; instruction_following/inst_strict_stderr=0.024 |
| tau2_retail | success | 12/12 | 0 | 0 | 15.1 | 30679 | 14159 | retail_scorer/accuracy=0.833; retail_scorer/stderr=0.112 |
| tau2_retail | success | 12/12 | 0 | 0 | 46.3 | 385703 | 19152 | retail_scorer/accuracy=0.917; retail_scorer/stderr=0.083 |
