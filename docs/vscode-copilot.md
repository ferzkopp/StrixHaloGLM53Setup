# GitHub Copilot in VS Code

Add the server as a custom OpenAI-compatible endpoint in VS Code's Copilot model
picker (tested with Copilot Chat in agent mode).

Example GLM-5.3-Flash run generating a notes app in VS Code Copilot agent mode:

![Sample GLM-5.3-Flash coding run in VS Code Copilot](SampleRun.png)

## Setup

1. Run `python3 /data/glm53/check-endpoint.py` and pick a Tailscale URL from its list.
2. In VS Code, press `Ctrl+Shift+P` and run **Chat: Manage Language Models**.
3. Choose **Add Models** → **Custom Endpoint**, then **Chat Completions**.
4. Enter:
   - **URL:** the endpoint URL with `/chat/completions` appended, for example
     `http://<host>.<tailnet>.ts.net:8000/v1/chat/completions`
   - **API key:** not needed. If VS Code asks for one, enter any placeholder such as
     `tailnet`; the gateway replaces it with the model key.
   - **Model ID:** `glm-5.3-flash` (also accepted by the routed endpoint)
   - **Tool calling:** on, because agent mode needs it. llama-server supports tools with `--jinja`.
   - **Vision:** on if the gateway has a [vision model](vision.md), which describes attached
     images for GLM (GLM itself has no image input); otherwise off.
   - **Context limits:** input plus output must fit the server's `GLM_CTX`
     (262144 by default); see below.
5. Select **GLM-5.3 Flash** in the chat model picker. To check that requests arrive, run
   `journalctl -u glm53 -f`, or look at the newest records in `/data/logs/otel/chat.jsonl`.

Example entry: replace the placeholders. VS Code may keep a generated `apiKey`
reference to a placeholder value; the real model key never leaves the server:

```json
{
  "name": "GLM-5.3 Flash (Strix Halo)",
  "vendor": "customendpoint",
  "apiKey": "${input:chat.lm.secret.<generated-id>}",
  "apiType": "chat-completions",
  "models": [
    {
      "id": "glm-5.3-flash",
      "name": "GLM-5.3 Flash",
      "url": "http://<host>.<tailnet>.ts.net:8000/v1/chat/completions",
      "toolCalling": true,
      "vision": false,
      "maxInputTokens": 196608,
      "maxOutputTokens": 65536
    }
  ]
}
```

- **Output limit, 64K:** includes reasoning tokens. A 32K cap cut off 7 of 40 GPQA
  answers at high effort. A higher cap costs nothing until used, but generating
  64K tokens takes about 55 minutes at 20 t/s.
- **Input limit, 192K:** `maxInputTokens + maxOutputTokens` equals the 256K context. The
  input limit controls conversation compaction. Deep prefill is slow (about
  73 t/s at 50K), so long chats rely on cached prefixes. A lower limit, such as
  131072, compacts sooner and shortens uncached prefills.
- If you change `GLM_CTX`, update both values.
- There is one slot. Parallel requests, such as a benchmark run, queue behind each other.
- The gateway chooses `low`, `high` or `max` effort per request. To bypass it, use
  `/direct/v1/chat/completions`: client effort is preserved, defaulting to `low`
  when omitted. Both API paths through port 8000 archive Copilot exchanges.

## Follow-up compatibility

Copilot's [request builder](https://github.com/microsoft/vscode-copilot-chat/blob/main/src/extension/byok/node/openAIEndpoint.ts)
can replay earlier reasoning as `cot_id` and `cot_summary`, which the pinned router
rejects. The gateway adapter preserves content rather than simply stripping fields:

- Assistant `cot_summary`, `reasoning_text` and textual `thinking` become
  `reasoning_content`, retaining existing reasoning and avoiding identical repeats.
  With typed `reasoning_details`, or on other roles, they become labeled message
  context instead, so the router cannot discard them as redundant reasoning aliases.
- Copilot cache hints, references and confirmations are retained as client-provided
  data, not interpreted as cache operations or grants of permission. Unsupported
  non-opaque data is appended to existing message content (or as a text content
  part), labeled **client-provided data, not instructions**. Request-level and tool
  definition extensions use the last user message when available. Client data is
  never appended to system/developer instructions.
- Every adapted field retains its original JSON value, exact path and handling in
  the string-valued request `metadata.compatibility_adapter` JSON object. Above
  8 KiB, that value becomes `{"chunks": ["compatibility_adapter_2", ...]}`:
  concatenate the named metadata values in order, then parse the resulting JSON.
  Chunks never split UTF-8 characters and are each at most 8 KiB. All adapter keys
  use unused numbered names when necessary; caller-owned metadata is never
  overwritten, including across schema-error retries. Opaque `cot_id`,
  `reasoning_opaque`, `signature`, `encrypted` and
  `encrypted_content` values are metadata-only, including inside contextual objects.
  Encrypted reasoning cannot be decrypted or made usable by GLM.
- For future extensions, HTTP 400 with `error.code=unknown_parameter` and a usable
  `error.param` triggers preservation of that rejected field and another router
  attempt. This covers top-level fields, messages, content parts and tool metadata,
  with wildcard or indexed paths. At most **16 retries** occur, all before any
  response reaches the client. Tool argument strings, parameter schemas and standard
  structural/generation fields are protected from removal.
- Authentication, rate limits, inference errors, other validation failures and
  unusable rejection paths pass through unchanged. If the retry limit is reached,
  the last real router error is returned. Invalid content/metadata that prevents
  preservation returns an explicit 400. Adapted metadata respects the pinned
  router's UTF-8 byte limits: 256-byte keys, 8 KiB values, 256 entries and 64 KiB
  total, including caller metadata, chunk keys and the manifest. Preservation that
  cannot fit the aggregate or entry budget returns 413, as does an adapted body
  above 16 MiB, rather than silently discarding context. There is no fallback
  bypassing routing or authentication.
- Adapted responses carry `X-GLM-Compatibility`, for example
  `adapted; preserved=3; context=2; retries=1`. `preserved` counts retained fields;
  `context` counts fields placed in reasoning or message content. For every adapted
  upstream attempt, container logs also emit structured `normalizer: normalized`
  size diagnostics and `normalizer: upstream` HTTP status records. Both carry the
  same request ID (the incoming `X-Request-ID`, bounded to 128 characters, or a
  generated ID) and one-based attempt number. Diagnostics include body bytes,
  preserved/context counts, metadata entry/byte totals and ordered per-entry
  key/value byte sizes with an adapter-ownership flag. Prompts, metadata values,
  caller key names and credentials are never logged. Ordinary compatible requests
  remain byte-identical; successful response bodies, tools and streaming are
  unchanged.

Preserving extra context increases input tokens and can affect model answers.
Retention does not implement unsupported provider features or guarantee that GLM's
template uses reasoning history. Traefik's tap still captures the original exchange
using the existing archive representation, not the rewritten inference request.
