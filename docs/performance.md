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
- `GLM_EFFORT_MARKER` places GLM's reasoning effort marker: `start` (the model's own
  template, default) or `turn` (see below).
- Historical reference numbers are not a performance guarantee for this release.

## Reasoning effort marker and prompt cache

llama-server keeps the computed prompt (its KV cache) and reuses it for the longest common
prefix of the next request. Each cached token depends on every token before it, so a
change near the start invalidates everything after it. GLM's own chat template opens the
prompt with the effort, `<|system|>Reasoning Effort: Low|High|Max`, followed by the
tools, the system prompt and the conversation. When the router picks another effort for
the next user turn, the prompt differs from the fourth token on, and llama-server
processes the whole conversation again: about 8-10 minutes at 77K tokens, where a cache
hit starts in seconds. Requests with the same effort as the previous one, such as an
agent's tool steps within one turn, keep the cache.

`GLM_EFFORT_MARKER=turn` keeps per-request effort without that cost:

1. Before llama-server starts, [`chat-template.py`](../chat-template.py) reads the template
   from the model file and writes `/run/glm53/chat-template.jinja` with the marker after
   the request's last user message instead of at the start. If the template does not
   have the expected form (for example after a model update), it writes the model's
   template unchanged and logs a warning.
2. The request normalizer sees the turn template in llama-server's `/props` and gives
   every earlier turn the marker of the effort it ran with. The router decides from the
   user messages up to a turn, so the normalizer recomputes that decision with the
   router's routing preview (about 35 ms once per turn, then cached in memory) and maps it
   to an effort with the router's configuration. Nothing is stored; after a restart the
   decisions are recomputed. The router itself still sees and routes only the new turn.

Each request then extends the previous one: rendering a four-request agent conversation
with efforts high, high, low and max through the real template and normalizer, every
prompt was a prefix of the next, while the start template shared only the first 40
characters after an effort change. Measured on the raw completion API with an agent
system prompt of 4.7K tokens:

| Second turn after a High turn | Start marker | Marker after the user message, kept per turn |
|---|---|---|
| Low effort: tokens reused / processed | 0 / 4,917 (22.5 s) | 4,842 / 22 (0.5 s) |
| Max effort in a third turn | – | 4,876 / 20 (0.5 s) |

Effort still steered reasoning with the marker after the user message: with the agent
system prompt, low, high and max produced 154, 203 and 384 reasoning tokens for the same
problem (single runs, temperature 0). The model was trained with the marker at the start,
so validate answer quality with [`bench/plans/effort-marker.txt`](../bench/plans/effort-marker.txt)
before keeping `turn` (see [Benchmarks](benchmarks.md#effort-marker-validation)).

- Requests on `/direct/v1` bypass the normalizer: their last turn gets the marker from
  the template, earlier turns none. A multi-turn `/direct` conversation then reprocesses
  about one micro-batch (`GLM_UBATCH`, 1,024 tokens) per request, still far less than a
  full prompt. Single requests, such as the benchmarks, are unaffected.
- The first request of each conversation after switching modes or restarting llama-server
  processes its prompt once, as before.
- To switch, set the value in `server.env` and run `sudo -A systemctl restart glm53`; the
  normalizer follows within a minute. `journalctl -u glm53 | grep 'Chat template'` shows
  the active position, and the normalizer logs `effort-markers` lines with the number of
  markers added (`docker compose --env-file gateway.env logs request-normalizer`).
- `glm53` allows two starts in ten minutes. After quick successive switches, systemd
  refuses the next start ("start of the service was attempted too often"); run
  `sudo -A systemctl reset-failed glm53` and start it again.
