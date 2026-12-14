# External reference scores for a local GLM-5.3-Flash UD-IQ2_XXS run on the Inspect Evals suite (status: 9 Dec 2026)

**Result in brief:** Z.ai has published none of the eight benchmarks for GLM-5.3-Flash, so the tables lean on independent data and third-party quant studies. The GLM-5.3-Flash model card, Hugging Face (HF) eval-results metadata and the Z.ai blog report only coding, agentic and vision scores. Nothing was estimated, and every gap is marked "—" or "not found".

## Comparability caveats (read first)

1. **GLM-5.3-Flash vendor data does not cover this suite.** Z.ai reports Terminal-Bench 2.1 84.3, DeepSWE 63.4, Toolathlon 78.4, HLE with tools 55.3 and similar [S1][S2][S22]. The only on-suite vendor number is a SimpleQA score of 33.5 for the **base** model [S2].
2. **No official leaderboard covers the newest models.**
   - The BFCL leaderboard CSV's newest models date from about Dec 2025, although the file was modified Oct 2026 [S11].
   - The BigCodeBench leaderboard was last modified Apr 2025 [S16].
   - The EvalPlus leaderboard was last modified Dec 2024 [S17].
   - The WritingBench leaderboard's newest rows date from about Nov 2025 [S18].
   - The tau2 leaderboard no longer gets retail/airline/telecom submissions for new models; new entries are banking-only [S12].
3. **Benchmark versions and aggregates differ from the Inspect ports.**
   - **BFCL:** the official overall score is the V4 formula (40% agentic, 30% multi-turn, 10% live, 10% non-live, 10% irrelevance), not the Inspect V1+V2+V3 mean [S11].
   - **BFCL Inspect run:** it excludes `rest` and includes the exec categories. Official FC and Prompt scores come from different harnesses.
   - **BFCL category averaging:** official category scores are unweighted means over sub-languages [S8].
   - **tau2 retail:** the tau3 audit of Feb 2026 fixed more than 50 airline and retail tasks, and tau2-bench 1.0.1 changed grading, so older v0.1.3 entries are not directly comparable [S12].
   - **tau2 Inspect run:** the Inspect page says it uses 1 try and an infinite message limit, whereas the leaderboard uses 4 tries and a limit of 100 [S8].
   - **BigCodeBench:** Inspect runs the **full 1,140-task set with the "complete" prompt only**, v0.1.2 [S8]. It does not run hard or instruct.
   - **BigCodeBench Inspect baseline:** Inspect measured gpt-4o-mini at 55.4% against 57.4% officially [S8].
   - **GPQA:** the Inspect page's own results (Dec 2025) predate a Sep 2026 change that fixed the choice-shuffle seed, which Inspect flags as a comparability break [S8]. Epoch also uses a strict `ANSWER: X` parse [S9].
   - **WritingBench:** Inspect scores on a 1–10 scale with a default judge of claude-3-5-haiku [S8]. The leaderboard uses a 0–100 scale and a Claude judge that changed over time [S18].
4. **Several benchmarks are saturated or abandoned.**
   - **IFEval:** it is largely replaced by IFBench in vendor cards [S19], and most 2026 vendors no longer report it.
   - **HumanEval:** frontier vendors do not report it. Modern numbers are HumanEval+ from community runs, and the DeepSeek V4.1 Flash figures are base-model numbers.
   - **tau2 retail:** retail is saturated at about 80–92.
5. **Token caps and truncation dominate quant studies of this model.** In the only paired study, 28–37% of GPQA items for FP8 and 2-bit GLM-5.3-Flash ended at the 8,192-token cap and were scored as failures [S4]. Your local run should record `finish_reason=length` and set a generous cap. The default effort is `max` [S1].
6. **Source types.** "Epoch" rows are independent but reach me through the llmrun.dev aggregator, which labels some rows "Lab-reported" [S9]. Rows from FrozeBench, LLMBoard, Village Atlas and serenitiesai are aggregators and are flagged as such.
7. **Epoch and vendor numbers can diverge a lot.** For Gemma 4 31B, Epoch has 75.8 against a vendor figure of 84.3 on GPQA.

## Group A: GLM-5.3-Flash quant fidelity (context for all tables)

| Quant / config | Metric | Value | Source and notes |
|---|---|---|---|
| Unsloth UD-IQ2_XXS (101.84 GB) | Top-1 agreement with BF16 / mean KLD / 99.9% KLD | 76.30% / 0.450 / 7.58 | [S3]. Unsloth's own eval set; vendor-reported by the quantizer. |
| Unsloth UD-Q2_K_XL (108.7 GB) | Same metrics | 78.34% / 0.380 / 6.84 | [S3] |
| Unsloth UD-IQ3_XXS / UD-Q4_K_XL | Same metrics | 81.63% (KLD 0.284) / 92.22% (KLD 0.049) | [S3] |
| UD-IQ2_XXS (94.84 GiB) vs FP8 API | Top-1 agreement / top-32 KL / ΔNLL on 243k held-out tokens | 86.05% / 0.452 / +0.085 | [S4]. Independent; a different corpus from Unsloth's, so the numbers are not comparable to the row above. |
| UD-Q2_K_XL (101.24 GiB) vs FP8 API | Same metrics | 87.25% / 0.393 / +0.075 | [S4] |
| UD-IQ2_XXS, task-level | Pass counts, paired with the FP8 API | HumanEval+ 151/164 (FP8: 153); IFBench-strict 57/100 (56); MMLU-Pro 79/100 (84); GPQA-D 66/100 (65); AIME-2026 13/30 (17) | [S4]. T=1.0, top_p 0.95, seed 0, effort high (AIME max), caps 8,192 / 16,384 / 4,096 / 4,096 / 8,192. No UD-IQ2_XXS vs FP8 difference was significant (McNemar p ≥ 0.22). Many AIME and GPQA items truncated. |
| Community strix-halo repo (target hardware) | Quality numbers | none yet | [S7]. Its Terminal-Bench-Mini-20 plan was still open as of 2026-09-05. It reports speed only: UD-IQ2_XXS with MTP gives 15.5 tok/s at 8k depth. |

## 1. BFCL

The Inspect run uses categories from V1, V2 and V3 and excludes `rest`, while the official score is the V4 aggregate. Compare per category, not on the overall score.

| Model | Group | Score | Metric / variant | Mode | Source | Date | Notes |
|---|---|---|---|---|---|---|---|
| GLM-5.3-Flash | A | — | not found | — | [S11] | — | Not on the official leaderboard and not published by Z.ai. |
| GLM-4.6 (FC thinking) | A proxy | 72.38 overall; non-live AST 87.56; live 80.90; multi-turn 68.00 | Official V4 | FC, thinking | [S11] | leaderboard CSV (≈Dec 2025 vintage) | Predecessor family only, not GLM-5. |
| Claude Opus 4.5 (FC) | B | 77.47; 88.58 / 79.79 / 68.38 | Official V4 (overall; non-live / live / multi-turn) | FC | [S11] | same | Top of the official board. |
| Claude Sonnet 4.5 (FC) | B | 73.24; 88.65 / 81.13 / 61.37 | Official V4 | FC | [S11] | same | — |
| Gemini-3-Pro-Preview (Prompt) | B | 72.51; 90.65 / 83.12 / 60.75 | Official V4 | Prompt | [S11] | same | The FC variant scores 68.14. |
| GPT-5.2 (FC) | B | 55.87; 81.85 / 70.39 / 28.12 | Official V4 | FC | [S11] | same | The Prompt variant scores 45.27. |
| Kimi-K2-Instruct (FC) | B (open) | 59.06; 81.60 / 78.68 / 50.63 | Official V4 | FC | [S11] | same | — |
| Qwen3-32B (FC) | C | 48.71; 88.77 / 82.01 / 47.87 | Official V4 | FC | [S11] | same | The Prompt variant scores 46.78. |
| Qwen3-30B-A3B-Instruct-2507 (FC) | C | 41.39; 85.77 / 77.94 / 30.00 | Official V4 | FC | [S11] | same | — |
| Qwen3-14B (FC) | C | 41.03; 84.94 / 80.01 / 34.75 | Official V4 | FC | [S11] | same | — |
| Gemma-3-27b-it (Prompt) | C | 29.47; 87.17 / 74.54 / 10.75 | Official V4 | Prompt | [S11] | same | Gemma 4, Qwen3.6/3.8 and gpt-oss are not on the board. |
| claude-haiku-4-5 | D | 0.806 (3,981 samples); multi-turn 0.419 (5 categories); V3 overall excluding composite 0.520 vs official FC 0.536 | Inspect V1+V2+exec, and V3 | FC | [S8] | single-turn 2026-03-06; multi-turn 2026-03-24 | The 0.806 run was single-turn only; V3 numbers come from a different run. |
| gpt-4.1-mini | D | 0.788 | Inspect V1+V2+exec | FC | [S8] | 2026-03-06 | — |
| gpt-5.1 | D | multi-turn 0.273 | Inspect V3, 10% sample (n=150) | FC | [S8] | 2026-03-24 | Per-category n is about 22–39, so it is noisy. |

The Inspect page also gives per-category tables against the official FC and Prompt columns for haiku-4-5 and gpt-4.1-mini [S8]. For example, haiku-4-5 live_simple is 0.767 in Inspect against 0.837 FC and 0.667 Prompt.

## 2. tau2-bench retail (airline noted where retail is missing)

Metric is pass^1 in percent unless noted.

| Model | Group | Score | Metric / variant | Mode | Source | Date | Notes |
|---|---|---|---|---|---|---|---|
| GLM-5.3-Flash | A | — retail not found; airline 75.3 (unverified) | pass^1, airline | — | [S20][S21] | 2026-09 | An aggregator cites an OpenRouter measurement, and the OpenRouter page shows anonymized rows, so I could not verify it. Vendor: none. |
| GLM-5 (think) | A proxy | retail 73.7; airline 82.5; telecom 86.8 | Official board | thinking | [S12] | 2026-03-02 | Vendor-submitted via Sierra; user simulator gpt-5.2; tau2 v1.0.1. |
| Gemini 3 Pro | B | retail 85.3; airline 73.0; telecom 98.0 | Official board (Google submission) | thinking | [S12] | 2025-11-18 | v0.1.3, user simulator Gemini-3.0-Pro, pre-task-fix. |
| GPT-5.2 | B | retail 81.6; airline 83.0; telecom 89.7 | Official board | high | [S12] | 2026-02-26 | Sierra-run, tau2 v1.0.1, user simulator gpt-5.2. |
| Claude Opus 4.5 | B | retail 79.6; airline 84.0; telecom 92.3 | Official board | high | [S12] | 2026-02-26 | Same setup. |
| Claude Opus 4.6 / Sonnet 4.6 | B | retail 91.9 / 91.7 | Vendor-reported | max | [S13] (sourced from Gemini 3.1 Pro model card) | 2026-02 | Different harness from the board. Newest retail figures I found; retail for Opus 5, GPT-6.x and Gemini 4 is not found. |
| DeepSeek-V3.2 | B (open) | retail 81.1; airline 63.8 | Official board | — | [S12] | 2025-12-01 | v0.1.3. |
| Qwen3.5-397B-A17B (think) | B (open) | retail 84.4; airline 81.5; telecom 97.8 | Official board | thinking | [S12] | 2026-03-02 | — |
| Gemma 4 31B IT | C | retail 86.4 (airline 75.0, telecom 69.3) | Vendor technical report, Table 5 (arXiv 2607.02770); verified 2026-12-10 | thinking | [S13][S24] | 2026 | The model card instead gives "Tau2 (average over 3)": 76.9 (31B), 68.2 (26B-A4B), probably an average over three domains [S19]. |
| Gemma 4 26B A4B IT | C | retail 85.5 | Tech report via Atlas | thinking | [S13] | 2026 | Aggregator citing a report. |
| RAFT-30B-A3B | C | retail 82.5 | Official board | — | [S12] | 2026-04-30 | Third-party fine-tune; user simulator Claude Sonnet 4.5. |
| Nemotron-Orchestrator-8B | C (small) | retail 84.2; airline 56.0 | Official board | — | [S12] | 2025-12-18 | User simulator gpt-5; v0.1.3. |
| GPT-5 (agent) with gpt-4.1 user | D | retail 82.5 ±3.6; airline 58.0; telecom 93.9 | Inspect, pass^1, 1 epoch | — | [S8] | 2026 | Leaderboard values are 81.6 / 62.5 / 95.8 (4 tries, v0.1.3). |

## 3. IFEval (prompt-level strict preferred)

| Model | Group | Score | Metric / variant | Mode | Source | Date | Notes |
|---|---|---|---|---|---|---|---|
| GLM-5.3-Flash | A | — IFEval not found | — | — | — | — | Proxy: IFBench strict 56/100 on the FP8 API and 57/100 on UD-IQ2_XXS [S4]. That is a different benchmark. |
| GLM-4.5-Air-FP8 | A proxy | 76.7 ±1.8 | Prompt-level strict | — | [S14] | 2025-10 | Reproducible third-party run; predecessor family. |
| Gemma-4-31B-it | C | 91.3 ±1.2 (vendor 98.9) | Prompt-level strict | default | [S14][S24] | 2026-05 | FrozeBench third-party. The harness is not stated on the page. The vendor technical report gives 98.9 (Table 5, thinking mode). |
| Qwen3.6-35B-A3B | C | 89.6 ±1.3 | Prompt-level strict | default | [S14] | 2026-05 | — |
| Gemma-4-26B-A4B-it | C | 89.5 ±1.3 | Prompt-level strict | default | [S14] | 2026-05 | — |
| Qwen3.6-27B | C | 88.9 ±1.4 | Prompt-level strict | default | [S14] | 2026-05 | — |
| gpt-oss-120b / 20b | C | 78.2 ±1.8 / 60.4 ±2.1 | Prompt-level strict | default | [S14] | 2025-10 | — |
| Qwen3-14B / Qwen3-32B | C | 80.2 / 79.5 | Prompt-level strict | — | [S14] | 2025-10 | — |
| Qwen3.7 Max / Qwen3.6 Plus (API) | B | 94.3 / 94.3 | Metric unspecified | — | [S15] | 2026-11-22 | LLMBoard marks the evidence grade C. Do not mix with strict scores. |
| Kimi K2 Instruct | B (open) | 89.8 | Metric unspecified | — | [S15] | 2026-11-22 | Same caution. |
| GPT, Claude and Gemini frontier | B | — not found | — | — | — | — | Vendors stopped reporting IFEval. |
| D (Inspect page) | D | no results table on the page | — | — | [S8] | — | The page defines all four IFEval variants and reports the mean as "final accuracy". Report prompt-strict separately from that mean. |

## 4. HumanEval pass@1 / HumanEval+ (EvalPlus)

| Model | Group | Score | Metric / variant | Mode | Source | Date | Notes |
|---|---|---|---|---|---|---|---|
| GLM-5.3-Flash FP8 (Z.ai API) | A | 153/164 = 93.3% | HumanEval+, 1 sample | effort high, T=1.0, cap 8,192 | [S4][S5] | 2026-11 | Independent community run, EvalPlus-style. |
| UD-IQ2_XXS | A (quant) | 151/164 = 92.1% | HumanEval+, 1 sample | same | [S4] | 2026-11 | Direct comparator for your run. |
| UD-Q2_K_XL | A (quant) | 148/164 = 90.2% | HumanEval+ | same | [S4] | 2026-11 | A second source, run on a different harness and on a DGX Spark, gives 155/164 HumanEval and 148/164 HumanEval+ Mini at low effort, T=0, 768-token cap [S6]. It also reports the Spark-Q2XL-MTP community quant at 159/164 and 153/164. The 148 and 153 counts match the first source's coincidentally, so treat the two as separate sources. |
| Q2_0 community quant | A (quant) | 93.3% on 30 problems (runs 90–96.7) | HumanEval | — | [S23] | 2026 | Tiny sample, ignore for precision. |
| Qwen2.5-Coder-32B-Instruct | C | 92.1 / 87.2 | HumanEval / HumanEval+ | greedy | [S17] | 2024 | EvalPlus leaderboard, stale. |
| DeepSeek-V3 (Nov 2024) | B (open) | 91.5 / 86.6 | HumanEval / HumanEval+ | — | [S17] | 2024-12 | Stale. |
| DeepSeek-V4.1-Flash-**Base** | B (open) | 79.4 | HumanEval, 0-shot, pass@1 | **base model** | [S19] | 2026 | Vendor-reported; V4-Pro-Base 76.8; V4-Flash-Base 69.5. Not comparable to instruct or thinking models. |
| Frontier GPT, Claude, Gemini, Qwen3.8, Gemma 4 | B/C | — not found | — | — | — | — | Not reported by vendors. |
| D | D | no results table on the Inspect page | pass@{1,2,5} with n=5 | — | [S8] | — | Default is n=5 samples; code extraction changed in 3-A (2026-09-23). |

## 5. BigCodeBench

The Inspect version is full / complete only. Official scores below are complete (C) and instruct (I) pass@1, and the official leaderboard stops at Apr 2025.

| Model | Group | Score | Metric / variant | Mode | Source | Date | Notes |
|---|---|---|---|---|---|---|---|
| GLM-5.3-Flash | A | — not found | — | — | — | — | — |
| DeepSeek-V4.1-Flash-**Base** | A/B | 60.6 | Pass@1, 3-shot | base | [S19] | 2026 | Vendor-reported; the subset is unspecified; V4-Pro-Base 59.2, V4-Flash-Base 56.8. |
| DeepSeek-V3 | B (open) | full C 62.2 / I 50.0; hard C 40.5 / I 28.4 | Official | — | [S16] | 2024-12 | Hard figures come from the separate hard results file. |
| Llama-4-Maverick | B (open) | full C 61.4 / I 49.7; hard C 29.1 / I 27.7 | Official | — | [S16] | 2025-04 | — |
| Claude-3.7-Sonnet (reasoning 3,200) | B | hard C 39.2 / I 32.4 | Official hard | thinking | [S16] | 2025-02 | Latest Anthropic entry; full not populated. |
| o3-mini (medium) | B | hard C 37.8 / I 33.1 | Official hard | reasoning | [S16] | 2025-01 | Newest OpenAI entry present. |
| Qwen2.5-Coder-32B-Instruct | C | full C 58.0 / I 49.0; hard C 33.8 / I 27.7 | Official | — | [S16] | 2024-09 | — |
| Mistral-Small-24B-Instruct-2501 | C | full C 50.4 / I 45.3; hard C 19.6 / I 21.6 | Official | — | [S16] | 2025-01 | — |
| Gemma-3-27B-Instruct | C | hard C 27.0 / I 25.0 | Official hard | — | [S16] | 2025-03 | Full score not populated in the data file. |
| gpt-4o-mini | D | 55.4 | Inspect, full, complete | one pass | [S8] | 2024-11-25 | Official 57.4 (full C) / 46.1 (I) [S16]. The Inspect run used a slightly different instruction prompt. |

## 6. GPQA Diamond

Epoch rows use the simple-evals prompt with strict `ANSWER:` parsing, and Epoch's logs are Inspect logs [S9].

| Model | Group | Score | Metric / variant | Mode | Source | Date | Notes |
|---|---|---|---|---|---|---|---|
| GLM-5.3-Flash | A | 90.1% | Epoch, GPQA-D (198) | not documented, likely max | [S9][S20] | 2026-08 | Independent. |
| GLM-5.3-Flash, FP8 API | A | 65/100 | First 100 items, 1 sample | effort high, 8,192-token cap | [S4] | 2026-11 | 30 items truncated; 94.4% accuracy on completed items [S5]. |
| GLM-5.3-Flash UD-IQ2_XXS | A (quant) | 66/100 | same | same | [S4] | 2026-11 | 33 truncated. |
| GLM-5.3-Flash UD-Q2_K_XL | A (quant) | 59/100 | same | same | [S4] | 2026-11 | 37 truncated. |
| GLM-5.3-Flash (aggregator) | A | 85.8% | Metric unspecified | — | [S20] | 2026-09 | serenitiesai, source unclear; ignore if it conflicts with Epoch. |
| GPT 6.2 Astra (Max) | B | 96.8% | Epoch | max | [S9] | 2026-12 | Gemini 4 Hydrogen (xhigh) also 96.8. |
| Claude Fable 5.2 (Max) | B | 93.9% | Epoch | max | [S9] | 2026-12 | The "Fallback Max" variant scores 96.0. |
| Claude Opus 5.5 (Max) | B | 90.6% | Epoch | max | [S9] | 2026-12 | Fallback Max 94.1; Opus 4.8 Max 91.0. |
| Kimi K3.1 Pro | B (open) | 94.2% | Epoch | — | [S9] | 2026-12 | Vendor card for Kimi K3: 93.5 at max, T=1.0 [S19]. |
| DeepSeek V4.1 Flash 1017 | B (open) | 93.2% | Epoch | — | [S9] | 2026-12 | Vendor: 90.9 at reasoning_effort 100 [S19]. |
| GLM 5.3 (754B) | B (open) | 90.9% | Epoch | — | [S9] | 2026-12 | A third-party card lists 88.1 [S19]. |
| Qwen3.8-27B | C | 89.2% | Epoch | — | [S9] | 2026-12 | Equals the vendor number [S19]; Epoch may be mirroring vendor data. About 17 GB at Q4 by llmrun's estimate, borderline for 16 GB. |
| Inkling 2 Mini (26.4B) | C | 86.8% | Epoch | — | [S9] | 2026-12 | About 16 GB at Q4. |
| Qwen3.6-35B-A3B | C | 84.9% | Epoch | — | [S9] | 2026-12 | Vendor 86.0 [S19]. |
| Gemma 4 31B IT / 26B-A4B IT | C | 75.8% / 73.2% | Epoch | — | [S9] | 2026-12 | Vendor card: 84.3 / 82.3 [S19]. |
| gpt-oss-20b / 120b | C | 60.8% / 75.8% | Epoch | — | [S9] | 2026-12 | — |
| claude-sonnet-4-5 | D | 71.7 ±3.2 | Inspect, 198 samples, 1 epoch | — | [S8] | 2025-12 | Pre-shuffle-fix version. |
| gemini-3-pro-preview | D | 92.9 ±1.8 | Same | — | [S8] | 2025-12 | Completed 197/198 samples. |
| gpt-5.1 | D | 65.2 ±3.4 | Same | — | [S8] | 2025-12 | The low value likely reflects low reasoning effort; this is my inference. Human expert baseline is 69.7%. |

## 7. SimpleQA Verified (and original SimpleQA)

The Epoch hub scores SimpleQA Verified as simple accuracy, with an anti-abstention prompt added on 2026-08-27 [S10]. The llmrun board is titled just "SimpleQA", so it is probably the Epoch Verified run, but the label is unconfirmed.

| Model | Group | Score | Metric / variant | Mode | Source | Date | Notes |
|---|---|---|---|---|---|---|---|
| GLM-5.3-Flash | A | — not found | — | — | — | — | Not in the llmrun/Epoch list. |
| GLM-5.3-Flash-**Base** | A | 33.5 | SimpleQA, base model | base | [S2] | 2026-08 | Z.ai blog table. Original versus Verified is not stated. DeepSeek-V4-Flash-Base measured 31.2 on Z.ai's internal framework. |
| GLM 5.3 (754B) / GLM 5.2 | A-family | 41.0% / 34.2% | Epoch (likely Verified) | — | [S10] | 2026-12 | Larger sibling, for scale. |
| Claude Fable 5.2 (Max) | B | 94.0% | Epoch (likely Verified) | max | [S10] | 2026-12 | A large outlier; the next-best score is 78.5. Treat with caution. |
| GPT 6.2 Astra (Max) | B | 78.5% | Same | max | [S10] | 2026-12 | — |
| Gemini 4 Carbon (high) | B | 77.7% | Same | high | [S10] | 2026-12 | Gemini 3.1 Pro Preview (high) 73.5%. |
| Claude Opus 5.5 (Max) | B | 72.2% | Same | max | [S10] | 2026-12 | Opus 5 Max 59.9%. |
| Kimi K3.1 Pro / DeepSeek V4 Pro 0813 | B (open) | 62.2% / 52.9% | Same | — | [S10] | 2026-12 | — |
| DeepSeek-V4.1-Flash 1017 | B (open) | 42.5% | Same | — | [S10] | 2026-12 | The base model scores 42.3 EM, 25-shot, on SimpleQA-Verified [S19]. |
| Gemma 4 31B IT / Qwen3.8-27B | C | 10.4% / 9.7% | Same | — | [S10] | 2026-12 | Small models have very low factual recall on this benchmark. |
| gpt-5-nano | D | 11.0 (tool scorer) / 10.8 (original) | Inspect simpleqa_verified, accuracy | max 128k tokens | [S8] | 2026-03-23 and 2025-09-22 | Paper: 10.2. The other Inspect fields are F1 15.2 and accuracy given attempted 25.6 (paper 14.4 and 24.2). |

## 8. WritingBench

Official scores are 0–100 (the Inspect eval uses 1–10), and generation uses T=0.7, top_p 0.8, top_k 20 [S18].

| Model | Group | Score | Metric / variant | Mode | Source | Date | Notes |
|---|---|---|---|---|---|---|---|
| GLM-5.3-Flash | A | — not found | — | — | — | — | Not on the leaderboard. |
| gpt-5-2025-08-07 | B | 83.87 | Overall, 1,000 queries | — | [S18] | ~2025-11 | Top row in the sheet. |
| qwen3-235b-a22b-thinking-2507 | B (open) | 82.34 | Overall | thinking | [S18] | 2025 | — |
| kimi-k2-instruct | B (open) | 81.26 | Overall | — | [S18] | 2025 | — |
| claude-sonnet-4-5 / opus-4-5 | B | 80.71 / 79.78 | Overall | — | [S18] | 2025 | Gemini 3 Pro Preview scores 78.50. |
| deepseek-r1-0528 | B (open) | 78.92 | Overall | thinking | [S18] | 2025 | — |
| nanbeige4-3b-thinking-2511 | C | 79.03 | Overall | thinking | [S18] | 2025-11 | Only strong small-model row. |
| qwen-2.5-7b / qwen3-0.6b (thinking) | C | 49.46 / 45.08 | Overall | — | [S18] | 2025 | Qwen3.6/3.8, Gemma 4 and gpt-oss are absent. |
| claude-3-7-sonnet (generator and judge) | D | 7.40 (1–10 scale) vs leaderboard 7.848 | 200-sample subset | judge claude-3-7-sonnet | [S8] | 2025 | Subscores: academic 7.31, finance 7.41, politics/law 7.32, literature 7.68. |

## Sources

- S1 `https://huggingface.co/zai-org/GLM-5.3-Flash` (model card; revision-dated 2026-08).
- S2 `https://z.ai/blog/glm-5.3-flash` (benchmark data read from the page bundle `https://z.ai/blog/assets/glm-5.3-flash-B4nPhtK4.js`).
- S3 `https://unsloth.ai/docs/models/glm-5.3-flash`.
- S4 `https://huggingface.co/patrickbdevaney/GLM-5.3-Flash-prune-vs-quant-matched-bytes`.
- S5 `https://huggingface.co/patrickbdevaney/GLM-5.3-Flash-REAP50-GGUF`.
- S6 `https://huggingface.co/sayyidfareed/GLM-5.3-Flash-Spark-Q2XL-MTP`.
- S7 `https://github.com/kksoftwareag/strix-halo-glm-5.3-flash` and `https://kksoftwareag.github.io/strix-halo-glm-5.3-flash/benchmarks.html`.
- S8 Inspect Evals pages:
  - `https://ukgovernmentbeis.github.io/inspect_evals/evals/bfcl/index.html`
  - `https://ukgovernmentbeis.github.io/inspect_evals/evals/tau2/index.html`
  - `https://ukgovernmentbeis.github.io/inspect_evals/evals/ifeval/index.html`
  - `https://ukgovernmentbeis.github.io/inspect_evals/evals/humaneval/index.html`
  - `https://ukgovernmentbeis.github.io/inspect_evals/evals/bigcodebench/index.html`
  - `https://ukgovernmentbeis.github.io/inspect_evals/evals/gpqa/index.html`
  - `https://ukgovernmentbeis.github.io/inspect_evals/evals/simpleqa/index.html`
  - `https://ukgovernmentbeis.github.io/inspect_evals/evals/writingbench/index.html`
- S9 `https://llmrun.dev/benchmark/gpqa-diamond?show=all` (aggregating Epoch AI), with methodology at `https://epoch.ai/benchmarks/gpqa-diamond`.
- S10 `https://llmrun.dev/benchmark/simpleqa?show=all`, with Epoch methodology at `https://epoch.ai/benchmarks/simple-qa-verified`.
- S11 `https://gorilla.cs.berkeley.edu/data_overall.csv` (official BFCL leaderboard data; leaderboard page `https://gorilla.cs.berkeley.edu/leaderboard.html`; changelog `https://github.com/ShishirPatil/gorilla/blob/main/berkeley-function-call-leaderboard/CHANGELOG.md`).
- S12 `https://github.com/sierra-research/tau2-bench/tree/main/web/leaderboard/public/submissions` (per-model `submission.json`, the data behind `https://taubench.com/`).
- S13 `https://atlas.village.dev/benchmarks/tau2-bench-retail` (aggregator citing vendor documents).
- S14 `https://www.frozebench.com/benchmarks/ifeval`.
- S24 `https://arxiv.org/abs/2607.02770` (Gemma 4 technical report, Table 5) and `https://huggingface.co/google/gemma-4-31B-it` (model card: GPQA Diamond 84.3, tau2 average over 3 domains 76.9).
- S15 `https://www.llmboard.ai/benchmarks/ifeval-270`.
- S16 `https://bigcode-bench.github.io/results.json` and `https://bigcode-bench.github.io/results-hard.json`.
- S17 `https://evalplus.github.io/results.json`.
- S18 `https://huggingface.co/spaces/WritingBench/WritingBench/resolve/main/score.xlsx` (README: `https://github.com/X-PLUG/WritingBench`).
- S19 Vendor cards on Hugging Face:
  - `https://huggingface.co/google/gemma-4-31B-it`
  - `https://huggingface.co/Qwen/Qwen3.8-27B`
  - `https://huggingface.co/Qwen/Qwen3.6-35B-A3B`
  - `https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash`
  - `https://huggingface.co/moonshotai/Kimi-K3`
  - `https://huggingface.co/zai-org/GLM-5.2`
- S20 `https://llmrun.dev/model/zai-org-glm-5-3-flash/benchmarks`, `https://serenitiesai.com/benchmark/models/glm-5-3-flash`, `https://artificialanalysis.ai/models/glm-5-3-flash`.
- S21 `https://openrouter.ai/benchmarks/tau2-bench-airline`.
- S22 HF eval-results metadata for GLM-5.3-Flash: `https://huggingface.co/api/models/zai-org/GLM-5.3-Flash?expand[]=evalResults`.
- S23 `https://huggingface.co/izagami/GLM-5.3-Flash-FP4-Q2-GGUF`.

## Gaps and uncertainties

- **GLM-5.3-Flash on the eight benchmarks:** no vendor number exists for any of them. Independent GPQA-D (Epoch 90.1) is the only like-for-like full-precision anchor. HumanEval+ (153/164), IFBench, MMLU-Pro and GPQA also exist from the community matched-bytes study, with their truncation caveat.
- **Quant fidelity:** the UD-IQ2_XXS vs FP8 results are paired but small (n=100 for most suites, 164 for HumanEval+). Differences of a few items are noise.
- **No SimpleQA, BFCL, tau2 or BigCodeBench for the Flash model:** none of these exist for the 2-bit quant either, so your local run would be the first data point.
- **Frontier gaps:** frontier GPT-6.x, Gemini 4 and Claude Fable/Opus 5.x have no BFCL, BigCodeBench, WritingBench, HumanEval or IFEval values that I could find. tau2 retail and BFCL scores exist only for models up to roughly Feb 2026.
- **Aggregator rows are indicative only.** The FrozeBench, LLMBoard, Village Atlas and llmrun rows were not independently reproduced.
- **Possible follow-ups:**
  - Check the Hugging Face discussions for GLM-5.3-Flash (#79, #81) for newer eval runs.
  - Check Epoch's benchmark hub for GLM-5.3-Flash on SimpleQA Verified.
  - Look for a refreshed BFCL leaderboard export.
## Additions from a second research pass (2026-12-10)

These values were added to the results table in docs/benchmarks.md. V = vendor, I = independent, C = community. Every URL was opened by the research agent unless noted.

| Model | Benchmark | Value | Variant / mode | Type | Source |
|---|---|---|---|---|---|
| GLM-5.3-Flash | tau2 retail | 78.2 (airline 81.8, telecom 98.5) | NeMo-Gym, T=1.0, top_p 0.95 | I (NVIDIA) | https://huggingface.co/nvidia/NVIDIA-Nemotron-3.5-Super-VL-120B-A12B-BF16 |
| GLM-5.3-Flash | GPQA Diamond | 91.2 (NVIDIA), 92.17 (BF16 baseline) | NeMo-Gym | I | same as above; https://huggingface.co/nvidia/GLM-5.3-Flash-NVFP4 |
| Claude Haiku 4.5 | BFCL (official v4, FC) | 86.50 non-live / 78.68 live / 53.62 multi-turn | FC | I (leaderboard) | https://gorilla.cs.berkeley.edu/data_overall.csv |
| Claude Haiku 4.5 | tau2 retail | 83.2 | launch table | V | https://www.anthropic.com/news/claude-haiku-4-5 |
| Claude Haiku 4.5 | GPQA Diamond | 73.0 (V); 71.2 (Epoch, 32K thinking), 60.5 (no thinking) | | V / I | Anthropic page; https://epoch.ai/data/benchmark_data.zip |
| Claude Haiku 4.5 | SimpleQA Verified | 13.2 (no thinking), 12.6 (32K) | Epoch | I | https://epoch.ai/data/benchmark_data.zip |
| Claude Haiku 4.5 | WritingBench | 77.086 | official leaderboard, overall | I | https://huggingface.co/spaces/WritingBench/WritingBench/resolve/main/score.xlsx |
| Claude Haiku 4.5 | HumanEval / HumanEval+ | 98.2 / 93.3 | EvalPlus greedy, Claude API | C | https://zenn.dev/76hata/articles/llm-humaneval-coding-score-tier-2026?locale=en |
| Claude Opus 4.5 | tau2 retail | 88.9 (V) vs 79.6 (official board, Sierra-run, tau2 v1.0.1) | | V / I | https://www.anthropic.com/news/claude-opus-4-5 |
| Claude Opus 4.5 | GPQA Diamond | 87.0 (V); 86.0 (Epoch, 32K), 85.5 (16K), 80.7 (none) | | V / I | Anthropic page; Epoch zip |
| Claude Opus 4.5 | SimpleQA Verified | 45.7 | Epoch, 32K thinking | I | Epoch zip |
| GPT-6.2 Astra | GPQA Diamond | 97.0 (V) vs 96.8 (Epoch) | no tools | V | https://deploymentsafety.openai.com/gpt-6-2-astra-sol |
| gpt-oss-120b / 20b | GPQA Diamond | 80.1 / 71.5 | high, no tools | V | https://arxiv.org/html/2508.10925 (Table 3) |
| gpt-oss-120b / 20b | tau-bench retail (original, not tau2) | 67.8 / 54.8 | high | V | same, Table 3 |
| gpt-oss-120b / 20b | SimpleQA (original, not Verified) | 16.8 / 6.7 | | V | same, Table 9 |
| gpt-oss-120b / 20b | HumanEval | 87 / 73 | unquantised, zero-shot | I (paper) | https://arxiv.org/html/2508.12461 |
| gpt-oss-120b / 20b | WritingBench | 67.5 / 54.3 | greedy baseline; judge not confirmed | I (paper) | https://arxiv.org/html/2606.21906 (Table 1) |
| Gemma 4 31B | WritingBench | 64.2 | same paper; "-it" not confirmed | I (paper) | https://arxiv.org/html/2606.21906 |
| Gemma 4 31B | GPQA Diamond | 76.8 | same paper, greedy | I (paper) | https://arxiv.org/html/2606.21906 |
| Gemma 4 31B-it | HumanEval / HumanEval+ | 94.5 / 91.5 | EvalPlus, Google AI Studio API, T=0.2 | C | https://github.com/evalplus/evalplus/issues/300 |
| Qwen3.6-35B-A3B | HumanEval / HumanEval+ | 93.3 / 90.2 | EvalPlus, Q4_K_M, thinking off | C | https://github.com/evalplus/evalplus/issues/299 |

Not used (no provenance, different model, or derivative): open-llm-radar BFCL values for GLM-5.3-Flash (82.34) and Qwen3.6 (68.45); aggregator IFEval values for Claude Opus 4.5 and Opus 5.5; the theaggregate.ai SimpleQA value for Qwen3.6 (snippet only); community results for modified GLM derivatives (BoldingBuilds "Uncensored" IQ2_XXS, AZ-Focus EXL3, E224 expert-pruned NVFP4).

Still not found: WritingBench for GLM-5.3-Flash, Qwen3.6-35B-A3B, Opus 5.5 and GPT-6.2 Astra; HumanEval for Opus 4.5/5.5 and GPT-6.2 Astra; BFCL for GLM, Gemma, Qwen, gpt-oss, Opus 5.5 and GPT-6.2; tau2 retail for Qwen3.6, Opus 5.5 and GPT-6.2; IFEval for GLM, Haiku 4.5, Opus 4.5/5.5 and GPT-6.2.
