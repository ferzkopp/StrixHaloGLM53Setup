# Server configuration and performance

- **Context:** 262144 (256K), one slot, q8 KV cache, batch 2048 / ubatch 1024 (`GLM_CTX` and `GLM_UBATCH` in `server.env`).
  - Only 12 of 46 layers keep a KV cache (about 14 KiB per token).
  - 512K was validated too but isn't used: deep prefill is slow, so filling 256K already takes hours.
  - Parallel slots do not raise total throughput on this hardware.
- **MTP:** enabled with `GLM_SPEC_TYPE=draft-mtp`, `GLM_DRAFT_MAX=3` and p-min 0.75.

## Performance with 256K context and MTP draft length 3

- **Memory:** GTT 101.6 GiB after load and 102.4 GiB after the benchmark; `MemAvailable` stayed at or above 13.8 GiB.
- **MTP memory cost:** without MTP, 256K used 97.4 GiB of GTT, so MTP adds about 4.2 GiB.
- **Prefill** at a 14K prompt: about 190 t/s, unchanged by MTP.

Decode speed in t/s for 512 tokens at `reasoning_effort` low (average of 2 runs):

| Config | Code | Prose | Reasoning | At 14K depth | Draft accept |
|---|---|---|---|---|---|
| No MTP | 17.1 | 17.1 | 17.2 | 15.6 | – |
| MTP n=2 | 26.3 | 19.1 | 22.9 | 20.8 | 82% |
| **MTP n=3 (selected)** | **27.7** | **19.4** | **23.6** | **19.9** | **78%** |
| MTP n=4 | 26.1 | 18.7 | 21.3 | 19.4 | 77% |
| MTP n=5 | 25.8 | 18.5 | 21.3 | 19.0 | 74% |
| MTP n=6 | 24.7 | 18.8 | 21.4 | 18.7 | 72% |

## Long-context test with 512K context, ubatch 1024, no MTP

- **Memory:**
  - Load took about 75 s, using 102.5 GiB of GTT. `MemAvailable` stayed at or above 13.4 GiB.
  - Server anonymous RAM was about 1.3 GiB after a 55K prompt.
  - Context checkpoints take about 0.15 GiB each, with at most 32, so budget about 5 GiB more.
- **Decode:** 17 t/s on short prompts, 12.7 t/s at 55K depth.
- **Prefill:**
  - About 470 t/s for the first 2K tokens, about 240 t/s averaged over 8K, and about 73 t/s at 50K depth.
  - A 55K prompt took 9 minutes, and filling 256K or 512K would take hours.
- **Recall:** a 55K needle test passed. A follow-up with the same prefix reused 53.8K cached tokens and took 15 s.

## Tuning

Edit `server.env` in the install directory, then run `sudo -A systemctl restart glm53`.
Rerunning setup keeps your edits, except that it sets `GLM_HOST` and `GLM_PORT`.

- `GLM_HOST` and `GLM_PORT` are llama-server's listen address, `127.0.0.1:8001` behind
  the gateway.
- `GLM_SPEC_TYPE=none` disables MTP. It saves about 4.2 GiB, but decode is about 27% slower.
- `GLM_DRAFT_MAX=3` was the measured optimum; n=2 is slightly better at depth.
- `GLM_CTX=524288` was validated without MTP (GTT 102.5 GiB), but not with MTP.
- Historical reference numbers are not a performance guarantee for this release.

## Reasoning effort and prompt cache

llama-server keeps the computed prompt (its KV cache) and reuses it for the longest common
prefix of the next request. Each cached token depends on every token before it, so a
change near the start invalidates everything after it. GLM's chat template opens the
prompt with the effort, `<|system|>Reasoning Effort: Low|High|Max`, followed by the
tools, the system prompt and the conversation. A request with a different effort than
the previous one therefore differs from the fourth token on, and llama-server processes
the whole conversation again: about 8-10 minutes at 77K tokens, where a cache hit starts
in seconds. Agent tool steps within one turn keep their turn's decision and the cache.

The gateway therefore lets effort only rise within a conversation:

1. The request normalizer computes the highest effort of the conversation's earlier
   turns. The router decides from the user messages up to a turn, so the normalizer
   recomputes each earlier decision with the router's routing preview (about 35 ms once
   per turn, then cached in memory; it stops at the first `max`). Nothing is stored;
   after a restart the decisions are recomputed.
2. It sends that effort as request metadata `glm_effort_floor` (`high` or `max`; none for
   `low`, and a client-supplied value is replaced).
3. The router's `metadata` signals match the floor, and `hard-max-effort` and
   `medium-high-effort` match *their complexity label or their floor*. The higher-priority
   decision wins, so a request runs at the higher of its own decision and the floor.

A conversation that starts easy runs at low and upgrades at most twice (low to high, high
to max), processing its prompt again only at those two points. A conversation that starts
with a hard request stays at max. Measured through the gateway with an agent system
prompt and tools of 6K tokens:

| Turn | Own decision | Effort used | Tokens reused / prompt | Time |
|---|---|---|---|---|
| 1 | low | low | – (first request) | 29 s |
| 2 | high | high (upgrade) | 0 / 6,094 | 36.6 s |
| 3 | low | high (floor) | 6,242 / 6,261 | 1.3 s |
| 4 | max | max (upgrade) | 0 / 6,295 | 33.6 s |
| 5 | low | max (floor) | 6,362 / 6,379 | 1.0 s |

- The routing log and `x-vsr-selected-decision` show the decision that ran, including
  floored ones. The normalizer logs one `effort-floor` line per multi-turn request with
  the floor, the number of earlier turns and previews, and one `effort` line per routed
  chat request: `kind` (`start` for a conversation's first user turn, `turn` for a later
  one, `step` for an agent tool step), the floor, the decision and effort, and `change`
  (`start`, `promotion` with `from`, `same`, `step` or `unknown`)
  (`docker compose --env-file gateway.env logs request-normalizer`). The **Effort per
  conversation** row of the Grafana dashboard charts them ([Monitoring](monitoring.md)).
- If the routing preview is unavailable, requests run without a floor (as before).
- Only `POST /v1/chat/completions` gets a floor. `/direct/v1` keeps the client's effort.
- A conversation is identified by its messages, not by a session ID: an edited or
  shortened history is a different conversation and gets its own floor.

### Rejected: effort marker after the user message

Moving the marker from the start of the prompt to after the last user message (and
giving each earlier turn its marker) kept the cache across every effort change, but the
model largely stopped following the effort. On the same items (40-60 per test), mean
output tokens from low to high changed by ×0.96 on IFEval (×1.44 with the marker at the
start) and ×0.91 on HumanEval (×1.88), so low-effort answers became slower, and HumanEval
at low dropped from 0.95 to 0.825. GLM was trained with the marker at the start; the
template is left unchanged.

- `glm53` allows two starts in ten minutes. After quick successive restarts, systemd
  refuses the next start ("start of the service was attempted too often"); run
  `sudo -A systemctl reset-failed glm53` and start it again.