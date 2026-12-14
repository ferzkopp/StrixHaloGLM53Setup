# Repository contents

This repository contains only scripts, configuration, benchmark plans and
documentation; the original installation is not required. Model weights,
binaries, third-party checkouts, datasets, environments, credentials, raw logs
and original installation history are excluded. `.gitignore` keeps generated
and private content out of git:

| Not in git | How to recreate |
|---|---|
| `runtime/` (about 706 MB) and `downloads/` | `./setup.sh` downloads the pinned archive into the install directory, checks SHA256, and extracts it. |
| `models/` (95 GB) | `./setup.sh` (or `python3 download-model.py` in the install directory): pinned revision, checks size and SHA256 per shard. |
| `api-key` | `./setup.sh` generates a fresh model key with mode 0600 in the install directory; only the gateway and backends use it. |
| `grafana-admin-password` | `./setup.sh` generates it with mode 0600 in the install directory. |
| `vision-api-key` | Optional: copied from the vision node with VantaMCPd's `cluster_download` (mode 0600) for `./setup.sh --vision`; see [Vision model](vision.md). |
| `install-dir` | `./setup.sh` records the install directory in the clone for the benchmark scripts. |
| `gateway/gateway.env`, `gateway/router/`, `gateway/state/` (router model cache, about 1.2 GB; Prometheus, Loki, Grafana and Alloy data) | `./setup.sh` writes the env file and router configuration; the router downloads its model on first start, and the monitoring stack rebuilds its data. |
| `logs/` and the log directory | Written by the gateway at runtime; contains full prompts and answers. |
| `bench/inspect_evals/` and the virtual environments | `bench/setup.sh` (Inspect Evals at a pinned commit, Copilot SDK adapter). |
| `bench/judge.env`, `bench/copilot-judge/github-token` | Copy `bench/judge.env.example`; create a fine-grained PAT with "Copilot Requests" (mode 600). |
| Raw benchmark logs (`*.eval`) | Not published: they contain benchmark questions (GPQA asks that its items stay offline). Only `bench/logs/*/summary.md` is included. |
| Flash-attention dataset and logs | Supply WikiText-2 as described in [Benchmarks](benchmarks.md#quality-benchmark); rerun `bench/fa-check/run.sh`. |

The three systemd units are templates. `./install-services.sh --print` previews
rendered units without changing the system. Setup renders them for the install
directory, reloads systemd and enables `glm53` and `glm53-gateway` without starting
them before reboot. To move an installation, rerun `./setup.sh --dir <new directory>`.
Base system changes are the GTT drop-in (`/etc/default/grub.d/99-glm53-gtt.cfg`,
then `update-grub`) and `glm53` ufw rules if ufw is active.
**Review the scripts before granting sudo access.**

When copying to a new clone, use **this folder's contents**, including `.gitignore`,
not the running installation. Scripts never initialize or push a repository.
Check `git status --short` and the staged diff before publishing. Third-party
downloads are fetched upstream, not redistributed, and retain their own licenses
and access terms.
