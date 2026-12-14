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
