#!/usr/bin/env python3
"""Summarize Inspect logs in one run directory: scores, sample counts, errors, tokens, time."""
import sys
from pathlib import Path

from inspect_ai.log import list_eval_logs, read_eval_log

logdir = Path(sys.argv[1])
rows = []
for info in list_eval_logs(str(logdir)):
    log = read_eval_log(info, header_only=True)
    metrics = []
    for score in (log.results.scores if log.results else []):
        for name, metric in score.metrics.items():
            metrics.append(f"{score.name}/{name}={metric.value:.3f}")
    usage = log.stats.model_usage if log.stats else {}
    out_tokens = sum(u.output_tokens for u in usage.values())
    in_tokens = sum(u.input_tokens for u in usage.values())
    start, end = log.stats.started_at, log.stats.completed_at
    minutes = ""
    if start and end:
        from datetime import datetime
        minutes = f"{(datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() / 60:.1f}"
    done = log.results.completed_samples if log.results else 0
    total = log.results.total_samples if log.results else 0
    # Truncated answers (token cap) and errored samples are scored as failures; report them.
    full = read_eval_log(info)
    truncated = sum(1 for s in full.samples or [] if s.output and s.output.stop_reason == "max_tokens")
    errors = sum(1 for s in full.samples or [] if s.error)
    name = log.eval.task.split("/")[-1]
    if name == "bfcl":
        name += "_multi" if "multi_turn" in str(log.eval.task_args.get("categories")) else "_single"
    effort = getattr(log.eval.model_generate_config, "reasoning_effort", None) or "-"
    rows.append((name, effort, log.status, f"{done}/{total}", truncated, errors,
                 minutes, in_tokens, out_tokens, "; ".join(metrics[:6]) or "-"))

print(f"# Results: {logdir.name}\n")
print("| task | effort | status | samples | truncated | errors | min | input tok | output tok | metrics |")
print("|---|---|---|---|---|---|---|---|---|---|")
for r in sorted(rows):
    print("| " + " | ".join(str(x) for x in r) + " |")
