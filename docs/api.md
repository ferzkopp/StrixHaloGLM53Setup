# API

| | |
|---|---|
| Endpoint | `http://<host>:8000/v1`, where `<host>` is the Tailscale MagicDNS name or `100.x` address, or `127.0.0.1` on the server (`check-endpoint.py` lists them). `/v1` is routed and `/direct/v1` is not. |
| Model ID | `glm-5.3-flash` (the routed `/v1/models` lists `vllm-sr/auto`; both names work) |
| Authentication | None from clients: being on the tailnet (or on the server) is the access check. Clients that insist on a key can send any value; the gateway replaces it. |
| Model key | `api-key` in the install directory (mode 0600), used only by the gateway, the router and llama-server; never commit or share it |

- `reasoning_effort` accepts `low`, `high` or `max`, top level or in
  `chat_template_kwargs`. Other values (including `medium`) become `max`; omitted
  values default to `low` (`glm53.service`). The router overrides this on `/v1`.
- For plain chat clients, pass `clear_thinking=true` so earlier reasoning isn't kept in the context.

Access control is described in the [Security model](security.md); client setup for VS Code in [GitHub Copilot in VS Code](vscode-copilot.md).

## Local test

On the server, without a key:

```bash
python3 - <<'PY'
import json, urllib.request
data = json.dumps({
    "model": "glm-5.3-flash",
    "messages": [{"role": "user", "content": "What is 17 times 23?"}],
    "max_tokens": 128,
    "reasoning_effort": "low"
}).encode()
request = urllib.request.Request(
    "http://127.0.0.1:8000/direct/v1/chat/completions", data=data,
    headers={"Content-Type": "application/json"})
with urllib.request.urlopen(request, timeout=300) as response:
    print(response.read().decode())
PY
```
