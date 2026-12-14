# VantaMCPd: cluster tools over MCP (optional)

[VantaMCPd](https://github.com/ferzkopp/VantaMCPd) lets an agent manage LAN nodes over
SSH. With `--with-vanta`, the gateway integrates its HTTP mode next to the model, so a
tailnet client such as VS Code uses both from one host. Setup does not install VantaMCPd.

<p align="center">
  <img src="https://raw.githubusercontent.com/ferzkopp/VantaMCPd/main/docs/vantamcpd-overview.svg" width="800" alt="An agent connects through VantaMCPd to heterogeneous Linux nodes whose capabilities expand through modules." />
</p>

## Why add VantaMCPd

GLM-5.3-Flash on its own can only read and write text. VantaMCPd gives the agent hands:
it turns the other Linux machines on your LAN (old laptops, ARM boards, a spare GPU box)
into tools the model can use, and it keeps the whole loop on hardware you own.

- **A private, self-hosted agent stack.** The model, the MCP server and the nodes are
  all local. Prompts, command output and files never leave your network, and nothing is
  billed per token or per call.
- **Run your home lab by asking.** The built-in **core** module checks health, logs,
  disks, packages, services, files, storage, NFS and swap across every node, with
  bounded fan-out and durable background jobs for long upgrades. Destructive actions
  (formatting, reboots, `rm -rf`) need explicit confirmation.
- **Capabilities a text-only local model lacks.** Node modules add sandboxed tools that
  fill GLM's gaps: exact computation instead of mental arithmetic, OCR for scanned
  documents (no image projector is loaded for GLM), web pages rendered by a real browser,
  and searchable local corpora.
- **Put spare hardware to work.** Modules declare their requirements, and Vanta installs
  them only on compatible nodes: text tools run on a 256 MB ARM board, while OCR goes to a
  CUDA node. Replicated modules can be installed on several nodes at once.
- **One endpoint, one place to watch.** The gateway serves model and tools from the same
  host with no client token. Every SSH command lands in Vanta's audit log, and the
  **VantaMCPd** Grafana dashboard breaks it down by node, MCP tool and module (see
  [Monitoring](monitoring.md)).

## Modules

Install modules from the agent (`cluster_list_modules`, then `cluster_install_module`
with confirmation) and call them through `cluster_call_module_tool`. VantaMCPd ships
these ([module catalog](https://github.com/ferzkopp/VantaMCPd#modules),
[architecture and lifecycle](https://github.com/ferzkopp/VantaMCPd/blob/main/docs/Modules.md)):

| Module | What it adds for the agent | Typical node |
|---|---|---|
| **Core** (`core`, built in) | Inventory, hardware, health, logs, packages, services, files, storage, NFS, swap, GPU promotion, jobs and module lifecycle | Runs on the Vanta host; reaches every node over SSH |
| [Python Compute](https://github.com/ferzkopp/VantaMCPd/blob/main/modules/python-compute/PythonCompute.md) | Sandboxed Python with scientific libraries, plotting (Seaborn), units (Pint), the Z3 solver and Pyright diagnostics | ARM or x86, 2 GB RAM with swap |
| [Text Tools](https://github.com/ferzkopp/VantaMCPd/blob/main/modules/text-tools/TextTools.md) | 113 exact text, data, date/time, document, security and developer operations (hashes, encodings, CSV, diffs, …) | Any node, from 256 MB RAM |
| [Vision Inference](https://github.com/ferzkopp/VantaMCPd/blob/main/modules/vision-inference/VisionInference.md) | A vision-language model (Qwen3.5-9B) that answers questions about images, and an OpenAI-compatible endpoint this gateway uses to describe chat images for GLM ([Vision model](vision.md)) | x86 with a 12 GB+ NVIDIA CUDA GPU |
| [Browser Retrieval](https://github.com/ferzkopp/VantaMCPd/blob/main/modules/browser-retrieval/BrowserRetrieval.md) | JavaScript-rendered page retrieval, selector queries, table extraction, PDF and image downloads | x86 with Chromium, 3 GiB RAM |
| [Corpus Search](https://github.com/ferzkopp/VantaMCPd/blob/main/modules/corpus-search/CorpusSearch.md) | Provenance-aware full-text search (SQLite FTS5/BM25) over local metadata corpora, with background refresh | Any node with 10 GiB free storage |
| [Document OCR](https://github.com/ferzkopp/VantaMCPd/blob/main/modules/document-ocr/DocumentOCR.md) | Page-referenced text with confidence and coordinates from images and scanned PDFs | x86 with an 8 GiB NVIDIA CUDA GPU |
| [Image Processing](https://github.com/ferzkopp/VantaMCPd/blob/main/modules/image-processing/ImageProcessing.md) | Raster inspection, editing, composition, conversion and visual comparison | Any node, 768 MB RAM |
| [Image Render](https://github.com/ferzkopp/VantaMCPd/blob/main/modules/image-render/ImageRender.md) | Sandboxed POV-Ray ray tracing to PNG, with a searchable manual, example scenes and CC0 assets | Any node, 900 MB RAM |
| [Artifact Storage](https://github.com/ferzkopp/VantaMCPd/blob/main/modules/artifact-storage/ArtifactStorage.md) | Immutable shared files with SHA-256 integrity, quotas and expiry, so modules can pass results to each other | The storage node, over NFS |

## Example prompts

Ask GLM in Copilot agent mode, with the `vanta-http` MCP server enabled:

> Check the status of all cluster nodes. Are any systemd units failed, or is a reboot pending?
>
> Which nodes have pending apt upgrades? Do a dry run first, then upgrade them as a background job.
>
> Mount the SSD on the storage node and share it to the rest of the cluster over NFS.
>
> Install Python Compute on the workers, then fit a curve to this data and plot it.
>
> Fetch the pricing table from this page with Browser Retrieval and convert it to CSV.
>
> OCR the scanned invoice on the share and list the line items with their totals.

Each call shows up live on Vanta's dashboard at `/vanta/` and, with its tool and module,
on the **VantaMCPd** Grafana dashboard.

## Setup

**Prerequisite:** run VantaMCPd's own Linux HTTP service on this host. The daemon must
listen on `127.0.0.1:8092` (MCP) and `127.0.0.1:7420` (dashboard), and its token must be
in `~/.config/vanta/http-token` (mode 0600). Enroll the nodes with Vanta's tools.

```bash
./setup.sh --dir /data/glm53 --with-vanta   # --vanta-token FILE for another path
sudo -A systemctl restart glm53-gateway
python3 /data/glm53/check-endpoint.py       # checks /mcp and /vanta/ and prints the URLs
```

| Path | Upstream | Access |
|---|---|---|
| `/mcp` | `127.0.0.1:8092/mcp` (Streamable HTTP) | Tailnet and localhost clients, no client token; the gateway adds `Authorization: Bearer <token>`, which Vanta checks |
| `/vanta/` | `127.0.0.1:7420/`, prefix removed | Tailnet and localhost clients, no login |

- The token stays on the host: the key injector mounts the token file read-only and
  adds it to `/mcp` requests, replacing any `Authorization` header a client sends.
  VantaMCPd still checks it, so only the gateway can use `127.0.0.1:8092`.
- Like the model, both paths accept only Tailscale (`100.64.0.0/10`) and localhost
  clients, and Traefik listens only on the Tailscale address and loopback.
- `/vanta` redirects to `/vanta/`. Traefik sends `Host: 127.0.0.1`, which Vanta requires.
- Vanta requests are not chat-archived. Vanta keeps its own audit log, which Grafana
  shows on the **VantaMCPd** dashboard (see [Monitoring](monitoring.md)),
  and Traefik's access log covers both paths. Setup finds the audit log directory in
  Vanta's configuration (`monitoring.logDir`, default `~/.vanta/logs`); pass
  `--vanta-logs DIR` if it is elsewhere.
- Every tailnet device gets root-level access to every enrolled node through Vanta's
  tools. Restrict who can reach port 8000 with Tailscale ACLs if the tailnet is shared.
  Never commit the token.
- Add the printed values to Vanta's inventory and restart `vantamcpd`:
  `"monitoring": {"trustedOrigins": ["http://<host>.<tailnet>.ts.net:8000"],
  "publicUrl": "http://<host>.<tailnet>.ts.net:8000/vanta/"}`. Then Vanta's
  `cluster_monitor` tool links to the gateway dashboard.

## Connect VS Code

VS Code (`.vscode/mcp.json` or the user MCP configuration), for every session type,
including Copilot CLI and background sessions:

```json
{
  "servers": {
    "vanta-http": {
      "type": "http",
      "url": "http://<host>.<tailnet>.ts.net:8000/mcp"
    }
  }
}
```

- Replace the host with the MagicDNS name or Tailscale address printed by
  `check-endpoint.py`. No header or key is needed; remove an old `Authorization`
  header (the gateway would replace it anyway).
- Keep tool approval on for Vanta tools. Their results (command output, file contents
  and host names) enter the model context and the chat archive.
- Rerunning setup without `--with-vanta` removes the routes. Stop VantaMCPd separately.

## Rotate the token

Rotate the token (for example after it was exposed) on the Strix Halo:

```bash
(umask 077; openssl rand -hex 32 > ~/.config/vanta/http-token.new) && mv ~/.config/vanta/http-token.new ~/.config/vanta/http-token
sudo -A systemctl restart vantamcpd glm53-gateway
```

- The new file is created with mode 0600 and replaces the old one atomically.
- `vantamcpd` and the key injector read the token only at startup; restarting the
  gateway also recreates the injector's mount of the replaced file.
- Clients need no change, because they never hold the token.
