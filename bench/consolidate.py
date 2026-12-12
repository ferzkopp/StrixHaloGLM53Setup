#!/usr/bin/env python3
"""Merge Inspect logs from several runs into one score per test.

Each item (sample id) counts once: the first run that completed it wins (runs are
ordered by start time). Only logs matching the stated conditions are used, so all
items of a test share the same settings (effort, judge, simulated user).

Usage: consolidate.py <run-dir> [<run-dir> ...]   (prints a Markdown table)
"""
import math
import sys
from collections import OrderedDict
from pathlib import Path

from inspect_ai.log import list_eval_logs, read_eval_log

JUDGE = "cpj/"  # Copilot judge / simulated user


def effort(log):
    cfg = getattr(log.eval, "model_generate_config", None)
    return getattr(cfg, "reasoning_effort", None) if cfg else None


def roles(log):
    return {k: getattr(v, "model", str(v)) for k, v in (getattr(log.eval, "model_roles", None) or {}).items()}


def label(log):
    task = log.eval.task.split("/")[-1]
    if task == "bfcl":
        return "bfcl_multi" if "multi_turn" in str(log.eval.task_args.get("categories")) else "bfcl_single"
    return task


def accept(lab, log):
    """Conditions that make items comparable across runs."""
    if lab == "tau2_retail":
        return JUDGE in roles(log).get("user", "")
    if lab == "simpleqa_verified":
        return JUDGE in roles(log).get("grader", "") and log.eval.task_args.get("scorer") == "original"
    if lab == "writingbench":
        return JUDGE in str(log.eval.task_args.get("judge_model", ""))
    if lab == "gpqa_diamond":
        return effort(log) == "high"
    return True


def value(lab, score):
    v = score.value
    if lab == "ifeval":
        return 1.0 if v["prompt_level_strict"] else 0.0
    if lab == "simpleqa_verified":
        return float(v["correct"]) if isinstance(v, dict) else (1.0 if v == "C" else 0.0)
    if lab == "writingbench":
        return float(v) * 10  # 1-10 judge score -> 0-100 leaderboard scale
    if isinstance(v, str):
        return 1.0 if v == "C" else 0.0
    return float(v)


def main(dirs):
    logs = []
    for d in dirs:
        for info in list_eval_logs(str(d)):
            log = read_eval_log(info)
            logs.append(log)
    logs.sort(key=lambda log: log.eval.created)
    items = {}
    for log in logs:
        lab = label(log)
        if not accept(lab, log):
            continue
        bucket = items.setdefault(lab, OrderedDict())
        for s in log.samples or []:
            if s.error or not s.scores or s.id in bucket:
                continue
            bucket[s.id] = value(lab, next(iter(s.scores.values())))
    print("| test | n | score | ± 95% |")
    print("|---|---|---|---|")
    for lab, bucket in sorted(items.items()):
        vals = list(bucket.values())
        n = len(vals)
        mean = sum(vals) / n
        if lab == "writingbench":
            sd = math.sqrt(sum((x - mean) ** 2 for x in vals) / (n - 1)) if n > 1 else 0
            ci = 1.96 * sd / math.sqrt(n)
            print(f"| {lab} | {n} | {mean:.1f} | {ci:.1f} |")
        else:
            ci = 196 * math.sqrt(mean * (1 - mean) / n)
            print(f"| {lab} | {n} | {mean * 100:.1f} | {ci:.1f} |")


if __name__ == "__main__":
    main([Path(d) for d in sys.argv[1:]])
