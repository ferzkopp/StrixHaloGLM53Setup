# Vision model (optional)

GLM-5.3-Flash reads text only: llama-server has no vision projector for it and rejects any
request that contains an image (HTTP 500 "image input is not supported"). With a vision
model, the gateway turns every image into a detailed text description before GLM sees the
request, so GLM still answers every turn, with its tools, 256K context and reasoning, and
chats with screenshots keep working on later turns.

The vision model runs on another machine's NVIDIA GPU, served by VantaMCPd's
[vision-inference](https://github.com/ferzkopp/VantaMCPd/blob/main/modules/vision-inference/VisionInference.md)
module. Clients keep using one endpoint and the model ID `glm-5.3-flash`.

| | |
|---|---|
| Model | Qwen3.5-9B, GGUF Q8_0 with its vision projector, on llama.cpp (CUDA) |
| Reference node | NVIDIA RTX A4000 (16 GB) on `cluster6`, shared with VantaMCPd's `document-ocr` |
| Endpoint | `http://<vision-node>:8100/v1`, reachable only from the AI server's LAN address |
| Description time | About 20–28 s for a full-screen screenshot (1,300 description tokens at about 70 t/s), once per image |
| Effect on GLM's context | A screenshot becomes about 1,000–1,500 text tokens |

## How it works

1. The request normalizer (`gateway/request-normalizer.py`), which every `/v1` chat request
   passes before the router, finds each image part in any message, including tool results
   such as browser screenshots.
2. It sends each image the vision model hasn't described yet to the vision model, with
   a prompt that asks for a one-sentence summary, the readable text in reading order (file
   names, code, messages, values), the layout and highlighted or error states, and chart axes
   and values. Thinking is off; sampling follows Qwen's non-thinking recommendation, because
   greedy decoding loops on dense screenshots.
3. The image part becomes a text part:
   `[Image 1: this model cannot see images, so the vision model qwen3.5-9b-q8_0 described it.]`
   followed by the description. The router then classifies the request as text and picks
   GLM's effort as usual.
4. Descriptions are cached by the image's SHA-256 (512 entries, in memory), so a screenshot
   that stays in the conversation costs nothing on later turns. A restart of the normalizer
   clears the cache.

If an image can't be described, it becomes a note instead, and GLM answers anyway and says so
when the request depends on the image:

| Case | Note |
|---|---|
| No vision model configured | `no vision model is configured` |
| Vision model down or failing | Its error; the image isn't retried for 60 s |
| Remote `http(s)` image URL | `remote image URLs are not fetched` (only `data:` URLs are used) |
| Other formats (SVG, GIF, …) | `only PNG, JPEG and WebP data URLs are supported` |
| More than 8 new images in one request | Further new images become notes; cached ones are still used |

- Each replaced image is recorded in the request metadata (`compatibility_adapter`: path,
  SHA-256, size, `image_description` or `image_unavailable`), and responses carry
  `X-GLM-Compatibility: …; images=N`.
- The normalizer logs one line per image with the hash prefix, size, `described`, `cached` or
  `unavailable`, and the duration, never image data or descriptions. The dashboard's
  **Image descriptions** stat counts them.
- A description is the vision model's reading, not the image: fine details, small text and
  exact pixel positions can be missed. Ask GLM to say when it needs more, or attach a
  closer crop.
- Images are described once and without the user's question, so the description stays
  reusable; it covers the whole image rather than only what the question asks.

## Setup

1. **Install the module on a CUDA node** with VantaMCPd, restricted to this server's LAN
   address (see the module's
   [Gateway Integration](https://github.com/ferzkopp/VantaMCPd/blob/main/modules/vision-inference/VisionInference.md#gateway-integration)):

   > Install vision-inference on cluster6 with listen lan, port 8100 and allowedSources
   > ["192.168.42.14/32"].

2. **Copy its key** to the install directory over SFTP, so the key never appears in a chat
   or audit log. The `vantamcpd` service may only write to its own directories, so download
   to `~/vanta-downloads` and move the file:

   > Use cluster_download to copy /etc/vantamcpd/vision-inference/api-key from cluster6 to
   > /home/<user>/vanta-downloads/vision-api-key.

   ```bash
   install -m 0600 ~/vanta-downloads/vision-api-key /data/glm53/vision-api-key   # your install directory
   rm ~/vanta-downloads/vision-api-key
   tr -d '\n' < /data/glm53/vision-api-key | sha256sum | cut -c1-16   # compare with vision_environment's fingerprint
   ```

3. **Rerun setup with `--vision`** (plus your other options, such as `--with-vanta`):

   ```bash
   ./setup.sh --dir /data/glm53 --with-vanta --vision http://192.168.42.18:8100/v1
   ```

   - `--vision-model ID` sets the model ID (default `qwen3.5-9b-q8_0`), and
     `--vision-key FILE` another key file (default `<install dir>/vision-api-key`, owned by
     you with mode 0600).
   - Setup writes `VISION_URL`, `VISION_MODEL` and `VISION_KEY_FILE` to `gateway/gateway.env`
     and warns if the vision model doesn't answer `/health`. Like `--with-vanta`, repeat the
     option on later reruns.
   - To skip the setup rerun, add the three lines to `gateway/gateway.env` yourself.

4. **Recreate the normalizer** (GLM and the router keep running):

   ```bash
   cd /data/glm53/gateway
   docker compose --env-file gateway.env up -d request-normalizer
   ```

5. **Test it** with any PNG screenshot through the gateway:

   ```bash
   IMAGE=$(base64 -w0 screenshot.png)
   curl -s -D - -o /dev/null http://127.0.0.1:8000/v1/chat/completions -H 'Content-Type: application/json' \
     -d @- <<EOF | grep -i x-glm-compatibility   # expected: ...; images=1
   {"model": "glm-5.3-flash", "max_tokens": 2000, "messages": [{"role": "user", "content": [
     {"type": "text", "text": "What does this screenshot show?"},
     {"type": "image_url", "image_url": {"url": "data:image/png;base64,$IMAGE"}}]}]}
   EOF
   docker compose --env-file gateway.env logs request-normalizer | grep 'normalizer: image' | tail -1
   ```

6. **Turn on vision in VS Code:** set `"vision": true` in the GLM entry of your Copilot
   custom endpoint (see [GitHub Copilot in VS Code](vscode-copilot.md#setup)), so Copilot
   lets you attach images.

## Security

- The vision endpoint is on the LAN, but nftables on the vision node drops every packet that
  doesn't come from the AI server's address, and llama-server still requires the key.
  Tailnet clients reach it only through this gateway's normalizer.
- The key stays on the two servers: in `<install dir>/vision-api-key` (mode 0600, ignored by
  git), mounted read-only into the normalizer, and on the vision node. Clients never send or
  see it.
- The chat archive is written before the normalizer: it keeps each image only as an
  `image_url` part, without its data, and doesn't contain the descriptions.

## Turning it off

Rerun setup without `--vision` and recreate the normalizer. Images then become
`no vision model is configured` notes, and GLM answers without them.
