# Pi agent: local model, Vanta MCP, skills and prompt-cache warm-up

These instructions use Pi 1.10's native OpenAI-compatible provider, Streamable HTTP
MCP client and Agent Skills support. No MCP bridge is needed; one small optional
extension warms GLM's prompt cache when Pi starts. The instructions target native
Windows PowerShell; the JSON configuration also works on Linux.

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
            "supportsMidConvoSystemMessages": true,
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

`supportsMidConvoSystemMessages: true` lets Pi send later prompt updates (for example
MCP server summaries) as system messages in place. Without it, Pi folds them into the
leading system message, which changes the start of the prompt and discards GLM's
prompt cache (see [Prompt cache and response time](#prompt-cache-and-response-time)).
GLM's chat template renders system messages at any position.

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
      "toolExposure": {
        "cluster_call_module_tool": "direct",
        "cluster_list_module_tools": "direct",
        "cluster_list_nodes": "direct",
        "cluster_status": "direct",
        "cluster_monitor": "direct",
        "cluster_list_jobs": "direct",
        "cluster_get_job": "direct",
        "cluster_get_job_log": "direct"
      },
      "description": "VantaMCPd cluster: module workloads (corpus search, Python compute, text tools, web retrieval, OCR, images, vision), node health, jobs and administration. Use the vanta-modules skill for module operation names; request explicit approval for destructive changes."
    }
  }
}
```

Alternatively, run:

```powershell
pi mcp add vanta-http --url "http://<server-tailnet-host>:8000/mcp"
```

The CLI adds a user-level entry with default exposure; add `exposure` and
`toolExposure` in the file to match the example. Pi names the tools
`mcp__vanta_http__<tool-name>`.

- The eight `direct` tools are declared from the first request: module calls, module
  schema lookup, nodes, status, the monitor link and jobs (about 5K tokens, prefilled
  once per session and then cached).
- The other 30 tools (administration, files, packages, sources, …) stay `deferred`:
  the model loads them with `tool_search` when needed. This does **not** disable any
  Vanta tool.
- Loading a deferred tool changes the tool declarations, which GLM renders at the start
  of the prompt, so the next request prefills the whole conversation again (33.5K
  tokens, 258 s in one measured session). Declaring the commonly used tools up front
  avoids this; add a tool to `toolExposure` if you use it often.

**Full MCP access enables cluster administration.** Pi does not ask for approval
before every tool call. Vanta has confirmation checks for destructive operations,
but a skill's instruction to ask first is not an enforced permission boundary.
Use a restricted service/account or isolation if full access is inappropriate.
Do not assume VS Code's tool approvals also apply to Pi.

## 4. Install the skills and the module catalog

From the repository root in PowerShell:

```powershell
$destination = Join-Path $HOME '.pi\agent\skills'
New-Item -ItemType Directory -Force $destination | Out-Null
Copy-Item -Recurse -Force '.\docs\pi-skills\grafana-monitor' $destination
Copy-Item -Recurse -Force '.\docs\pi-skills\vanta-monitor' $destination
Copy-Item -Recurse -Force '.\docs\pi-skills\vanta-modules' $destination
& (Join-Path $destination 'vanta-modules\scripts\Update-VantaCatalog.ps1')
```

`-Force` overwrites earlier copies of these files; merge local edits first. Each skill
is a directory containing `SKILL.md` with `name` and `description` frontmatter. Pi
discovers these user-level skills from any project. For project-only skills, put them
in `.pi\skills` instead and grant project trust after reviewing them.

- [grafana-monitor](pi-skills/grafana-monitor/SKILL.md) checks model/gateway health,
  Prometheus metrics and Loki logs through Grafana's read-only datasource proxy.
- [vanta-monitor](pi-skills/vanta-monitor/SKILL.md) checks the Vanta monitor API and
  read-only MCP tools for cluster health.
- [vanta-modules](pi-skills/vanta-modules/SKILL.md) routes requests to Vanta module
  operations (corpus search, Python, text tools, web retrieval, OCR, images, vision).

The monitoring skills contain no server address: they derive the gateway base from the
`strix-halo` provider in the user's `models.json`. If you rename that provider or use
a non-default Pi agent directory, adjust the lookup in your local skill copies. They
take snapshots on request; they are not background alerting services.

### Module catalog and the always-on routing block

[`Update-VantaCatalog.ps1`](pi-skills/vanta-modules/scripts/Update-VantaCatalog.ps1)
reads the `vanta-http` URL from Pi's `mcp.json`, calls only read-only Vanta tools
(`cluster_list_modules`, `cluster_list_module_tools`) and writes two files:

| File | Content | Size (9 modules) |
|---|---|---|
| `skills\vanta-modules\references\catalog.md` | Every installed module with its nodes, and each operation with execution mode, purpose and all arguments | about 4.3K tokens, read on demand |
| `%USERPROFILE%\.pi\agent\APPEND_SYSTEM.md` | A marked block with every module's exact operation names and required arguments | about 550 tokens, in every session |

Pi appends `APPEND_SYSTEM.md` to its system prompt, so the routing block is active in
every session without loading a skill: the model knows, for example, that the corpus
size comes from `corpus-search` / `corpus_info` instead of guessing an operation name
or listing all modules first (40K characters). The script replaces only the text
between `<!-- vanta-modules:begin … -->` and `<!-- vanta-modules:end -->` and keeps
your other instructions in that file. A trusted project's `.pi\APPEND_SYSTEM.md`
replaces the user file, so copy the block there if a project has one. Use
`-SkipSystemPrompt` to write only the catalog.

The catalog lists your cluster's node names and module versions, so it stays in your
Pi directory; `docs/pi-skills/vanta-modules/references/` is ignored by git.

## 5. Warm the prompt cache at startup (optional)

```powershell
$extensions = Join-Path $HOME '.pi\agent\extensions'
New-Item -ItemType Directory -Force $extensions | Out-Null
Copy-Item -Force '.\docs\pi-extensions\strix-halo-warmup.ts' $extensions
```

[`strix-halo-warmup.ts`](pi-extensions/strix-halo-warmup.ts) records the system
messages and tool declarations of the first request of each session (in
`%USERPROFILE%\.pi\agent\strix-halo-warmup.json`). When the next interactive session
starts, it sends that prefix with a placeholder question and `max_tokens: 1`, so GLM
prefills the static part of the prompt while you type. The footer shows
`warming GLM cache…` and then `GLM cache warm`.

- Measured: the first prompt after a warm-up evaluated 26 new tokens (0.6 s) instead of
  about 6,050 (28 s).
- The warm-up uses the same route as real requests, and its placeholder is routed to
  reasoning effort `high`. With the model's own template (`GLM_EFFORT_MARKER=start`),
  GLM renders the effort first, so the warm-up helps only when the first prompt is also
  routed to `high`. With `GLM_EFFORT_MARKER=turn`, the effort follows the user message
  and the warm-up helps whatever effort the first prompt gets.
- Submitting a prompt aborts the warm-up, so it never delays the request; tokens
  already processed stay cached.
- It runs only for the `strix-halo` provider and only in interactive sessions (not with
  `--print`), and only after the first session has recorded a prefix. The placeholder
  requests appear in the chat archive.
- `/reload` loads it into a running session; remove the file to disable it.

## Prompt cache and response time

llama-server runs one slot and reuses its KV cache for the longest common prefix of the
next prompt. Prefill runs at about 100-200 tokens/s, so a 77K-token conversation takes
8-10 minutes to process from scratch, and a cache hit makes the same turn start in
seconds. Two things change the start of the prompt and force a full prefill:

| Cause | Why | Mitigation |
|---|---|---|
| The router picks a different effort than for the previous user turn | GLM's chat template begins with `<|system|>Reasoning Effort: Low/High/Max`, followed by the tools and the system prompt | Server-side: `GLM_EFFORT_MARKER=turn` ([Performance](performance.md#reasoning-effort-marker-and-prompt-cache)) |
| Pi adds tool declarations mid-session (`tool_search`) or folds a prompt update into the leading system message | Tools and the system prompt are rendered near the start of the prompt | Direct core tools (section 3) and `supportsMidConvoSystemMessages` (section 1) |

Example from one session: high → low effort after a two-hour break reprocessed about 77K
tokens (stopped after 520 s), while the same question in a new session took about a
minute. Turns with an unchanged effort reused the cache (`f_keep = 1.000` in the
llama-server log). `default-low-effort`, `medium-high-effort` and `hard-max-effort`
lines in the **GLM-5.3 on Strix Halo** dashboard's routing log show the decisions.

- For long sessions, start a new session for an unrelated quick question (it gets its
  own short prompt), or keep related questions in one session.
- `/compact` shortens a long session, which lowers the cost of any later prefill.
- llama-server has one slot (`--parallel 1`). Two clients in use at the same time (two
  Pi sessions, or Pi and VS Code) take turns in the slot, and each switch prefills the
  other conversation again; in one measured case a one-minute question took 6.5
  minutes. llama-server can park a conversation in host RAM instead (`--cache-ram`),
  but the service sets 512 MiB and one state needs about 48 KiB per token (3.6 GiB at
  77K tokens), so states are skipped (`prompt state size … exceeds cache size limit`
  in the log). A larger value trades host RAM, which the gateway also needs (see
  [Performance](performance.md)), for fewer full prefills.
- With `GLM_EFFORT_MARKER=turn` on the server, the effort marker follows each user
  message instead of opening the prompt, so effort changes keep the cache; see
  [Reasoning effort marker and prompt cache](performance.md#reasoning-effort-marker-and-prompt-cache).

## 6. Refresh after Vanta, skill or Pi changes

The current baseline is whatever the live Vanta server reports: the catalog and the
always-on block are generated from it, not maintained by hand. Refresh after
installing, updating or removing a Vanta module, after a VantaMCPd update, or after
pulling new skill versions from this repository:

1. **Update the repository copy** (new or changed skills, script or extension):

   ```powershell
   git pull
   ```

2. **Reinstall the repository files** (repeat sections 4 and 5; merge local edits
   first):

   ```powershell
   $skills = Join-Path $HOME '.pi\agent\skills'
   foreach ($skill in Get-ChildItem '.\docs\pi-skills' -Directory) {
       Copy-Item -Recurse -Force $skill.FullName $skills
   }
   Copy-Item -Force '.\docs\pi-extensions\strix-halo-warmup.ts' (Join-Path $HOME '.pi\agent\extensions')
   ```

3. **Regenerate the module catalog and the always-on block** from the live server:

   ```powershell
   & (Join-Path $HOME '.pi\agent\skills\vanta-modules\scripts\Update-VantaCatalog.ps1')
   ```

   It prints the number of modules and the catalog size. Check the block in
   `APPEND_SYSTEM.md` lists every module you expect.

4. **Check the MCP tool list** for new or removed Vanta tools:

   ```powershell
   pi mcp list
   ```

   Tools marked `[direct]` are declared up front. A new tool is `deferred` and
   reachable through `tool_search`; add it to `toolExposure` in `mcp.json` only if it
   is used in most sessions, since every direct tool adds its schema to each prompt.
   Remove entries for tools that no longer exist.

5. **Reload Pi:** run `/reload` in open sessions or start a new one. The first request
   of the next session records a new warm-up prefix automatically; the previous one may
   miss once after a change.

6. **Verify** with a question that needs a module, for example
   `pi --no-session -p "How large is the corpus managed by vanta?"`: the answer should
   come from one `cluster_call_module_tool` call with an operation from the catalog.

New Vanta capabilities also appear in the description of `cluster_call_module_tool`,
which Vanta generates, so the model sees them even before step 3. The catalog adds the
exact operation names and arguments.

## 7. Verify and use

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
/skill:vanta-modules Find recent papers on retrieval-augmented generation for Thai.
```

Module requests usually work without `/skill:vanta-modules` because of the always-on
routing block; the command loads the full catalog for complex or multi-module work.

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
- **A short question takes minutes to start in a long session:** the prompt cache was
  discarded and the whole conversation is prefilled again; see
  [Prompt cache and response time](#prompt-cache-and-response-time).

Pi's installed documentation under its package's `docs` directory is the reference
for configuration changes in later Pi releases (`models-configuration.md`, `mcp.md`,
`skills.md`, `settings.md` and `windows.md`).
