# TODO: Copilot follow-up compatibility

Implement and validate this fix on the remote Strix Halo host. No normalizer
implementation has been added yet.

## Confirmed diagnosis

- Copilot's simple prompt and Dijkstra reasoning prompt both completed.
- The next request, asking for a Markdown/Mermaid summary, failed on every retry:
  `400 unknown_parameter: Unrecognized request argument supplied: messages[].cot_id`.
- Server logs around `2026-12-12 05:15 UTC` identify `semantic-router` as the
  rejecting component: `protocol_request_rejected`, 1-2 ms duration, empty
  upstream host and zero upstream service time. The request never reached
  llama-server. Copilot wrapped the 400 as a 502 after five retries.
- Copilot retained opaque reasoning metadata after the reasoning response.
  The request-field rejection is confirmed; the exact payload should be checked
  locally before implementation, without publishing prompts or credentials.
- The pinned vLLM Semantic Router v0.5.0 rejects unknown message fields.
  Its request-extension allowlist covers top-level fields, not
  `messages[].cot_id`. See
  [vllm-project/semantic-router#5234](https://github.com/vllm-project/semantic-router/issues/5234).

## Agreed fix

- [ ] Add a small, standard-library Python request normalizer before the router:
  `Traefik -> normalizer -> semantic-router -> llama-server`.
- [ ] Bind it to loopback on an unused port (proposed: `127.0.0.1:8091`).
  Run it with the existing pinned Python image, host networking, installation
  owner, read-only filesystem and an explicit memory limit.
- [ ] For chat-completion requests, remove only `cot_id` directly inside each
  message. Preserve message content, reasoning content, tool calls/results,
  generation settings and every other JSON field. Do not recursively strip
  similarly named fields or suppress other router validation errors.
- [ ] Preserve method, path/query, authentication and tracing headers, routing
  response headers, upstream status and error bodies. Handle HTTP framing
  correctly and stream SSE immediately rather than buffering the answer.
  Bound request-body size; report malformed input and upstream failures explicitly.
- [ ] Keep other API requests unchanged. Keep `/direct/v1` and `/health` on their
  existing direct llama-server paths, and leave `--no-gateway` unchanged.
- [ ] Keep Traefik's chat tap in place on both API paths so the archive retains
  the original exchange and routing decision.
- [ ] Add the service/dependencies and routed destination in
  [gateway/compose.yaml](gateway/compose.yaml) and
  [gateway/traefik-dynamic.yaml](gateway/traefik-dynamic.yaml).
- [ ] Add the normalizer to `GATEWAY_FILES` in [setup.sh](setup.sh), so installs
  and reruns copy it into the installation's gateway directory.
- [ ] Update [check-endpoint.py](check-endpoint.py) to exercise an assistant
  message carrying `cot_id` on its existing gateway completion check, without
  adding another inference run.
- [ ] Update the [README](README.md) diagram, gateway table and Copilot
  compatibility/deployment instructions.

## Validation and deployment

- [ ] Add focused HTTP regression tests with a strict mock router:
  metadata removal, unchanged ordinary/other API requests, authentication and
  routing-header preservation, upstream errors, malformed/oversized input and
  incremental SSE delivery before the response finishes.
- [ ] Validate Python syntax/tests and Docker Compose configuration.
- [ ] Copy the changed gateway files to the actual install directory (not just
  the clone). Recreate the gateway containers so Compose picks up the new service;
  do not restart the loaded inference model unnecessarily.
- [ ] Run the endpoint checker and repeat a reasoning prompt followed by a
  request using that conversation history through `/v1/chat/completions`.
- [ ] Confirm a successful response, a recorded routing decision, an archived
  exchange, and no `messages[].cot_id` rejection in gateway logs.
- [ ] Confirm direct access, health checks and unauthenticated rejection still work.

Until the fix is deployed, `/direct/v1/chat/completions` can be tried as a
temporary router bypass; Copilot follow-up compatibility on that path has not
yet been verified.
