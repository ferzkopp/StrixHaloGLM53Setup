# Quality benchmark

The optional [Inspect Evals](https://ukgovernmentbeis.github.io/inspect_evals/)
suite is installed in `bench/inspect_evals/.venv`; serving does not require it.
`./bench/setup.sh` installs `uv` if needed, fetches commit
`b4353165b10f40f71aa9b1dbb029cecb0e01389f` and creates pinned Python environments.
HumanEval requires Docker sandboxes:

```bash
sudo -A apt-get install -y docker.io docker-compose-v2
sudo -A systemctl enable --now docker
sudo -A usermod -aG docker "$USER"
# Log out and back in for Docker group membership to take effect.
./bench/setup.sh
```

Docker group membership is effectively root access; use it only on a host where
that is acceptable. Benchmarks execute model-generated code in sandboxes.

```bash
./bench/launch.sh pilot|full [label ...]   # runs as unit glm53-bench
./bench/launch.sh plan plans/<file>.txt    # item ranges / time budgets per test
journalctl -u glm53-bench -f               # progress
cd bench/inspect_evals && .venv/bin/inspect view --log-dir ../logs/<run>
BENCH_MODEL=<inspect model spec> ./bench/launch.sh full   # same suite, other model
```

- **Run summaries:** `bench/logs/<run>/summary.md` lists scores, truncations and
  errors; `bench/reference-scores.md` lists published comparisons.
- **Fixed sample order:** `--sample-shuffle 42` keeps item order consistent across
  models. Time-limited runs retain a prefix; continuations use item ranges.
- **Judge:** `bench/judge.env` selects GitHub Copilot (`claude-sonnet-5.5`) through the localhost adapter `bench/copilot-judge/server.py`.
  - Copy `bench/judge.env.example` to `bench/judge.env`. Save your own fine-grained
    PAT with "Copilot Requests" permission in `bench/copilot-judge/github-token`
    (mode 600). A Copilot entitlement is required; no credentials are included.
  - The judge grades SimpleQA (original paper grader) and WritingBench, and plays the simulated user in tau2.
  - Each call costs Copilot premium requests. Without `judge.env`, GLM grades itself.
- **Runs:** initial and continuation runs used self-judging. Later runs repeated
  judged tests with Copilot, added BFCL multi-turn and tau2, and continued GPQA.
  Claude Haiku 4.5 ran through Copilot in parallel.
- **Merging:** `bench/consolidate.py logs/<run> ...` produces one score per test,
  counting each item once and using only Copilot-judged logs for judged tests.
- **Automatic restarts:** package updates can interrupt runs. Schedule maintenance
  outside benchmark windows; setup leaves automatic-update policy unchanged.
- **Flash-attention check** (WikiText-2, 8K context):
  - FA off / f16: 3.963
  - FA on / f16: 3.960
  - FA on / q8 KV: 3.964
  - All are ±0.052, so FA on and the q8 KV cache cause no measurable loss.
  - To repeat, save the `wikitext-2-raw-v1` test split from
    [WikiText](https://huggingface.co/datasets/Salesforce/wikitext) as
    `bench/fa-check/wiki.test.raw`, then run `./bench/fa-check/run.sh`.
    It uses the first 250,000 bytes, stops inference and restarts it on exit.
    Dataset text and raw logs are not distributed.

**Verification:** all eight GLM scores and sample counts were recomputed from
retained local logs; Haiku scores match its saved summary. Publication involved
no new inference runs. Only aggregate summaries are included in `bench/logs/`,
not samples, prompts, datasets or private adapter state. External scores are
dated research in `bench/reference-scores.md`, not a current leaderboard.

## Effort marker validation

[`bench/plans/effort-marker.txt`](../bench/plans/effort-marker.txt) checks the turn effort
template ([Reasoning effort marker and prompt cache](performance.md#reasoning-effort-marker-and-prompt-cache))
against the model's own template on the same items: IFEval, BFCL single-turn, HumanEval
and GPQA Diamond at low and high effort, and GPQA at max. It needs no judge model and takes
up to about 8.5 hours per run. The benchmark calls llama-server directly with one prompt per
item, so it measures the marker position alone.

```bash
./bench/setup.sh                                   # once, if bench/inspect_evals is missing
./bench/effort-marker-ab.sh                        # both runs, about 17 h
journalctl -u glm53-effort-ab -f
```

[`effort-marker-ab.sh`](../bench/effort-marker-ab.sh) runs the plan with `start`, switches
`server.env` to `turn` and restarts `glm53`, runs it again, and finally restores the
original value. It writes `bench/logs/marker-start-<stamp>/` and
`bench/logs/marker-turn-<stamp>/`. To run the steps by hand instead:

```bash
grep GLM_EFFORT_MARKER /data/glm53/server.env      # start (your install directory)
RUN_ID=marker-start ./bench/launch.sh plan plans/effort-marker.txt
# after it finishes:
sed -i 's/^GLM_EFFORT_MARKER=.*/GLM_EFFORT_MARKER=turn/' /data/glm53/server.env
sudo -A systemctl restart glm53
journalctl -u glm53 | grep 'Chat template'           # "after the last user message"
RUN_ID=marker-turn ./bench/launch.sh plan plans/effort-marker.txt
```

Compare the two `summary.md` files row by row (the `effort` column separates the levels
of one test):

- **Effort still works:** output tokens rise from low to high (and to max for GPQA) in
  the turn run, by ratios similar to the start run.
- **Quality holds:** each score is within sampling noise of the start run. With 40-60
  items, a difference below about 0.10 is noise; repeat a test on more items before
  concluding from a larger one.
- **No new failures:** truncated and errored counts do not rise, and BFCL (tool calls)
  is unchanged.

Keep `turn` if all three hold. Otherwise set `GLM_EFFORT_MARKER=start` again and restart
`glm53`. Avoid other model traffic during the runs: the server has one slot.

## Results

**This setup:** GLM-5.3-Flash `UD-IQ2_XXS`, 128 GB Strix Halo.
`bench/consolidate.py` counts each scored item once (first completed occurrence),
applying the judge/effort filters above. It excludes errored or unscored items
but retains scored truncated answers. Keep different models and generation
settings in separate invocations. Do not add per-run counts: items can overlap
and include earlier self-judged results.

**Haiku 4.5, same harness:** measured through the Copilot adapter with the same
tests, item order, effort and judge.

Other columns use published scores from `bench/reference-scores.md`, with
different harnesses and settings: comparisons are indicative. "–" means no
published score was found.

Model columns:
- **GLM full:** the same model at full precision.
- **16 GB class:** Gemma 4 31B, Qwen3.6-35B-A3B and gpt-oss-20b. Gemma 4 31B is a 30.7B dense model, about 17–18 GB at 4-bit, so it is borderline for 16 GB.
- **gpt-oss-120b:** the same hardware class as this setup.
- **Frontier:** Claude Haiku 4.5, Claude Opus 4.5, Claude Opus 5.5 and GPT-6.2 Astra.

Values are percentages except WritingBench (0–100: the judge's 1–10 score × 10,
matching the official leaderboard scale). "± 95%" is this setup's 95% confidence
interval.

| Test | What it measures | n | This setup | ± 95% | Haiku 4.5, same harness | GLM full | Gemma 4 31B | Qwen3.6-35B-A3B | gpt-oss-20b | gpt-oss-120b | Claude Haiku 4.5 | Claude Opus 4.5 | Claude Opus 5.5 | GPT-6.2 Astra |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| BFCL single-turn | Tool/function selection and arguments for one request (Berkeley Function-Calling Leaderboard) | 150 | **76.7** | 6.8 | – | – | – | – | – | – | 80.6 ¹ | 84.2 ² | – | – |
| BFCL multi-turn | Correct tool use across conversations with changing state | 60 | **71.7** | 11.4 | – | – | – | – | – | – | 41.9 ¹ | 68.4 ² | – | – |
| tau2 retail | Customer service with tools and a simulated customer; final database state must be correct | 46 | **89.1** | 9.0 | – | 78.2 ¹² | 86.4 ³ ⁶ | – | 54.8 ⁹ | 67.8 ⁹ | 83.2 ⁶ | 79.6 ¹³ | – | – |
| IFEval (prompt-strict) | Programmatically checked instructions (e.g. exactly 3 bullets); all must pass | 200 | **83.5** | 5.1 | 83.5 ¹⁴ | – | 91.3 ¹³ | 89.6 | 60.4 | 78.2 | – | – | – | – |
| HumanEval ⁸ | Python functions that must pass hidden unit tests | 55 | **98.2** | 3.5 | 92.5 ¹⁴ | 93.3 ⁴ | 94.5 ¹⁰ | 93.3 ¹⁰ | 73 ¹⁰ | 87 ¹⁰ | 98.2 ¹⁰ | – | – | – |
| GPQA Diamond | Lookup-resistant, PhD-level biology, chemistry and physics questions | 40 | **72.5** | 13.8 | 62.1 ¹⁴ | 90.1 | 75.8 ¹³ | 84.9 ¹³ | 60.8 ¹³ | 75.8 ¹³ | 71.2 ¹³ | 86.0 ¹³ | 90.6 | 96.8 ¹³ |
| SimpleQA Verified | Factual knowledge and abstention rather than fabrication | 144 | **19.4** | 6.5 | 6.0 ¹⁴ | 33.5 ⁵ | 10.4 | – | 6.7 ⁹ | 16.8 ⁹ | 13.2 | 45.7 | 72.2 | 78.5 |
| WritingBench ⁸ | Judge-scored writing against task-specific criteria; here reports, summaries and technical documents | 8 | **64.2** | 14.0 | 47.5 ¹⁴ | – | 64.2 ¹¹ | – | 54.3 ¹¹ | 67.5 ¹¹ | 77.1 ⁷ | 79.8 ⁷ | – | – |

Settings for this setup:

| Test | Reasoning effort | Notes |
|---|---|---|
| BFCL single-turn | high | Categories from V1 and V2 |
| BFCL multi-turn | high | `multi_turn_base` only |
| tau2 retail | high | Claude Sonnet 5.5 (Copilot) played the simulated user. An earlier run with GLM as the user scored 17/20. |
| IFEval | high | Instruction-level strict: 88.8% |
| HumanEval | max | 80 items planned; 55 finished within the time budgets |
| GPQA Diamond | high | 32K-token cap. 7 of 40 answers hit the cap and count as wrong; 29 of the 33 completed answers were correct (87.9%). An earlier max-effort run got 6/6. |
| SimpleQA Verified | high | Graded by Claude Sonnet 5.5 (Copilot) with the original SimpleQA grader; 144 of 200 items finished within the time budget |
| WritingBench | high | Summaries and reports only. Graded by Claude Sonnet 5.5 (Copilot); only 8 of 30 items finished within the time budget, so the interval is wide. |

Sources for the reference columns:
- **GPQA Diamond and SimpleQA Verified:** Epoch AI, independent. Most models were run at max reasoning; the Claude 4.5 models at a 32K thinking budget (Haiku 4.5 SimpleQA without thinking), and gpt-oss-20b at medium effort.
- **IFEval:** a third-party prompt-level strict run (FrozeBench).
- **tau2:** the official leaderboard or vendor reports; both use other user simulators than this setup.
- **Claude 4.5 vendor figures:** Anthropic's launch pages (Haiku 4.5: 15 Oct 2025; Opus 4.5: 24 Nov 2025).

Footnotes:
1. Inspect Evals report, using the same harness as this setup:
   - Single-turn covers categories from V1 and V2, plus the executable ones.
   - Multi-turn covers five V3 categories.
2. Official BFCL leaderboard, FC mode. The leaderboard reports single-turn as two scores, non-live AST and live; the table shows their unweighted mean. Multi-turn covers all V3 categories.
   - **Claude Opus 4.5:** non-live 88.6, live 79.8 (mean 84.2); multi-turn 68.4.
   - **Claude Haiku 4.5** (the table shows the Inspect-harness numbers instead): non-live 86.5, live 78.7; multi-turn 53.6.
3. Gemma 4 technical report (arXiv 2607.02770, Table 5, thinking mode), vendor-reported. The model card instead shows a tau2 average over three domains: 76.9%.
4. HumanEval+ (stricter tests) from an independent run of Z.ai's FP8 API. The same study measured this exact quant at 92.1%.
5. The **base** (pre-instruct) model, from Z.ai's blog; not directly comparable.
6. Vendor-reported. Independent runs often score lower: for Gemma 4 31B, Epoch's GPQA Diamond is 75.8 against 84.3 from the vendor, and FrozeBench's IFEval is 91.3 against 98.9. Where both exist, the table shows the independent score; footnote 13 lists the vendor figures.
7. Official WritingBench leaderboard (about November 2025), with the leaderboard's own critic as judge. This setup used a different judge, so the two are only roughly comparable.
8. Few published numbers, because vendors and independent evaluators have largely stopped reporting these tests:
   - **HumanEval** is saturated (frontier models score 94–99%), and current model cards report LiveCodeBench or SWE-bench instead. The values shown come from community runs and one paper.
   - **WritingBench**'s official leaderboard stopped at about November 2025. Other values come from a third-party paper.
9. Different variant: the **original** τ-bench retail (not τ2) and the **original** SimpleQA (not Verified), from OpenAI's gpt-oss model card (arXiv 2508.10925), high reasoning effort.
10. Base HumanEval pass@1 from community runs or a paper; quantisation, thinking mode and temperature vary, so treat these as rough:
    - **Gemma 4 31B:** 94.5, via the Google AI Studio API (EvalPlus issue #300; HumanEval+ 91.5).
    - **Qwen3.6-35B-A3B:** 93.3, Q4_K_M quant with thinking off (EvalPlus issue #299; HumanEval+ 90.2).
    - **Claude Haiku 4.5:** 98.2, via the Claude API (zenn.dev blog; HumanEval+ 93.3).
    - **gpt-oss-20b / 120b:** 73 / 87, from an independent paper (arXiv 2508.12461); a community run reports much higher scores.
11. WritingBench from a third-party paper (arXiv 2606.21906, greedy decoding), on the 0–100 scale. Its judge model and WritingBench version are not confirmed.
12. Independent run by NVIDIA (NeMo-Gym), published in the NVIDIA Nemotron-3.5-Super model card. The same run gives airline 81.8 and telecom 98.5. Z.ai does not report tau2.
13. An independent value is shown. The vendor's own figure for the same test is usually higher:
    - **GPQA Diamond:** Gemma 4 31B 84.3, Qwen3.6-35B-A3B 86.0, gpt-oss-20b 71.5, gpt-oss-120b 80.1, Claude Haiku 4.5 73.0, Claude Opus 4.5 87.0, GPT-6.2 Astra 97.0.
    - **IFEval:** Gemma 4 31B 98.9.
    - **tau2 retail:** Claude Opus 4.5 88.9; the table shows the official leaderboard's run.
14. Measured here with the same harness, items, effort and judge as this setup, through the Copilot adapter (Copilot does not report whether Haiku's extended thinking is used). Sample sizes: IFEval 200, HumanEval 80, GPQA 198, SimpleQA 200, WritingBench 30. BFCL and tau2 need tool calls, which the adapter does not support yet. The judge (Sonnet 5.5) is stricter than the official WritingBench leaderboard's: Haiku scores 47.5 here and 77.1 there.
