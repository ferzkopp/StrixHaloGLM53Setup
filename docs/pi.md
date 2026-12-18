# Pi agent: local model, Vanta MCP and monitoring skills

These instructions use Pi 1.10's native OpenAI-compatible provider, Streamable HTTP
MCP client and Agent Skills support. No MCP bridge or extension package is needed.
They target native Windows PowerShell; the JSON configuration also works on Linux.

## Prerequisites and endpoints

- Connect the client and server to the same permitted Tailscale network.
- Run this repository's model gateway. For MCP and the Vanta monitor, also enable
  [Vanta integration](vanta.md#setup).
- Replace `<server-tailnet-host>` below with the server's MagicDNS name or Tailscale
  address **in your local files only**. Never commit your live address or credentials.

| Purpose | URL |
|---|---|
| OpenAI-compatible API base | `http://<server-tailnet-host>:8000/v1` |
| Model health | `http://<server-tailnet-host>:8000/health` |
| Vanta MCP (Streamable HTTP) | `http://<server-tailnet-host>:8000/mcp` |
| Grafana | `http://<server-tailnet-host>:8000/grafana/` |
| Vanta monitor | `http://<server-tailnet-host>:8000/vanta/` |

The gateway injects the real upstream credentials. Clients need no model key or Vanta
token. Do not copy the host's token files to the client. HTTP is carried over Tailscale;
do not expose these routes to the public internet.

## 1. Register the model

Create `%USERPROFILE%\.pi\agent\models.json` (`~/.pi/agent/models.json` on Linux).
If it exists, merge the provider into its `providers` object instead of replacing it:

```json
{
  "$schema": "https://pi.dev/schemas/models.schema.json",
  "providers": {
    "strix-halo": {
      "name": "Strix Halo gateway",
      "baseUrl": "http://<server-tailnet-host>:8000/v1",
      "api": "openai-completions",
      "apiKey": "local",
      "authHeader": false,
      "models": [
        {
          "id": "glm-5.3-flash",
          "name": "GLM-5.3-Flash (Strix Halo)",
          "reasoning": true,
          "input": ["text"],
          "cost": {
            "input": 0,
            "output": 0,
            "cacheRead": 0,
            "cacheWrite": 0
          },
          "contextWindow": 262144,
          "maxTokens": 65536,
          "compat": {
            "supportsStore": false,
            "supportsDeveloperRole": false,
            "supportsReasoningEffort": false,
            "maxTokensField": "max_tokens"
          }
        }
      ]
    }
  }
}
```

`local` is a non-secret placeholder for Pi's credential lookup, not a server key.
Use **Chat Completions**, not the Responses API. The custom provider is intentional:
Pi's built-in llama.cpp integration expects llama.cpp's model-management endpoints,
not this semantic gateway. The gateway may advertise only `vllm-sr/auto` in
`/v1/models`; clients can still use the configured alias `glm-5.3-flash`.

The context window matches the repository's default `GLM_CTX=262144`; lower it if your
server uses a smaller context. `maxTokens` is a client output ceiling, not a reservation
of additional context. Input and output must fit in the context together. The model
is text-only here; see [Vision model](vision.md) for the gateway's optional image
description path.

The router chooses low/high/max effort per request, overriding client effort.
`supportsReasoningEffort: false` leaves that choice to the server; changing Pi's
`/thinking` setting does not override this route. See [Gateway](gateway.md#semantic-routing)
for the separate direct route when manual effort control is needed.

## 2. Choose the default and enable PowerShell

Merge these fields into `%USERPROFILE%\.pi\agent\settings.json`, preserving existing
settings:

```json
{
  "defaultProvider": "strix-halo",
  "defaultModel": "glm-5.3-flash",
  "defaultTools": ["+powershell"]
}
```

`+powershell` adds Pi's native PowerShell tool without removing its default tools.
Merge it into an existing `defaultTools` list if you already have one. On Linux, omit
it and use the Bash tool instead. The monitoring skills include PowerShell examples;
on Linux, use equivalent HTTP GET requests or install PowerShell separately.

If a terminal opened before Pi was installed cannot find `pi`, open a new terminal.
For the managed Windows installation, this also works:

```powershell
& "$HOME\.pi\agent\bin\pi.cmd" --version
```

## 3. Connect Vanta MCP

Create `%USERPROFILE%\.pi\agent\mcp.json`, or merge this server into its `mcpServers`:

```json
{
  "$schema": "https://pi.dev/schemas/mcp.schema.json",
  "mcpServers": {
    "vanta-http": {
      "type": "http",
      "url": "http://<server-tailnet-host>:8000/mcp",
      "exposure": "deferred",
      "description": "VantaMCPd cluster inventory, monitoring, node administration and compute modules. Discover tool schemas before calling; request explicit approval for destructive changes."
    }
  }
}
```

Alternatively, run:

```powershell
pi mcp add vanta-http --url "http://<server-tailnet-host>:8000/mcp"
```

The CLI adds a user-level entry with default exposure; set `exposure` to `deferred`
in the file to match the example. Pi discovers deferred tools through `tool_search`
instead of sending every Vanta tool schema on every turn. This does **not** disable
any Vanta tools. Pi names them `mcp__vanta_http__<tool-name>`.

**Full MCP access enables cluster administration.** Pi does not ask for approval
before every tool call. Vanta has confirmation checks for destructive operations,
but a skill's instruction to ask first is not an enforced permission boundary.
Use a restricted service/account or isolation if full access is inappropriate.
Do not assume VS Code's tool approvals also apply to Pi.

## 4. Install the two monitoring skills

From the repository root in PowerShell:

```powershell
$destination = Join-Path $HOME '.pi\agent\skills'
New-Item -ItemType Directory -Force $destination | Out-Null
Copy-Item -Recurse '.\docs\pi-skills\grafana-monitor' $destination
Copy-Item -Recurse '.\docs\pi-skills\vanta-monitor' $destination
```

Review or merge existing directories before copying over a previous installation.
Each skill is a directory containing `SKILL.md` with `name` and `description`
frontmatter. Pi discovers these user-level skills from any project. For project-only
skills, put them in `.pi\skills` instead and grant project trust after reviewing them.

- [grafana-monitor](pi-skills/grafana-monitor/SKILL.md) checks model/gateway health,
  Prometheus metrics and Loki logs through Grafana's read-only datasource proxy.
- [vanta-monitor](pi-skills/vanta-monitor/SKILL.md) checks the Vanta monitor API and
  discovers appropriate read-only MCP tools for cluster health.

Neither file contains a server address: they derive the gateway base from the
`strix-halo` provider in the user's `models.json`. If you rename that provider or
use a non-default Pi agent directory, adjust the lookup in your local skill copies.
The skills take snapshots on request; they are not background alerting services.

## 5. Verify and use

Start from a working project, not `C:\Windows\System32`:

```powershell
Set-Location 'C:\path\to\your\project'
pi --list-models strix-halo
pi mcp list
pi --no-session --no-mcp --no-tools --print "Reply with exactly OK."
pi
```

Inside Pi, use:

```text
/model
/mcp
/skill:grafana-monitor Check the last 15 minutes; do not change anything.
/skill:vanta-monitor Check node health and recent failures; do not change anything.
```

Use `/reload` after editing configuration or skills; restart if the default model
has not changed. `/model` selects the model for an existing session. `/mcp` should
show `vanta-http` connected, and Ctrl+O shows loaded resources at startup.

Useful read-only connectivity checks (substitute the host locally):

```powershell
$base = 'http://<server-tailnet-host>:8000'
Invoke-RestMethod "$base/health"
Invoke-RestMethod "$base/v1/models"
Invoke-RestMethod "$base/grafana/api/health"
Invoke-RestMethod "$base/vanta/api/summary"
```

- **No models:** check the file is `models.json`, not `models-store.json`, and run
  `pi --list-models strix-halo`. `/login` to a cloud provider is not needed.
- **Unreachable/403:** check Tailscale connectivity and ACLs, port 8000, and gateway
  health. Do not publish Prometheus, Loki or the upstream model ports to fix it.
- **MCP 404:** confirm the gateway was installed with `--with-vanta` and Vanta is
  running. Use `/mcp`, not `/sse`, and no client Authorization header.
- **Grafana 401/403:** report that read-only datasource access is unavailable.
  Do not put an admin password in a skill or automatically reset credentials.
- **Long responses:** high/max effort can take minutes. Avoid repeatedly resubmitting
  a request; inspect the dashboard for queued/running work.

Pi's installed documentation under its package's `docs` directory is the reference
for configuration changes in later Pi releases (`models-configuration.md`, `mcp.md`,
`skills.md`, `settings.md` and `windows.md`).
