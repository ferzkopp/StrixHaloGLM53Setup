// Pi extension: warm the Strix Halo GLM prompt cache when a session starts.
//
// llama-server reuses its KV cache only for an identical prompt prefix, and GLM's chat template
// renders the tool declarations and system prompt first. The first request of a new session
// therefore prefills that static prefix (about 10K tokens with the Vanta tools, roughly a minute).
// This extension records the leading system messages and tool declarations of the first real
// request of each session to the strix-halo provider, then replays them with a placeholder user
// message and max_tokens 1 when the next interactive session starts, so the prefix is cached while
// the user types. The warm-up is aborted as soon as the user submits a prompt; llama-server keeps
// the tokens it already processed.
//
// With the model's own template (GLM_EFFORT_MARKER=start on the server), GLM renders the
// reasoning effort before everything else, so the warm-up only helps when the router picks
// the same effort for the first real prompt. WARMUP_TEXT is routed to medium-high-effort
// (reasoning effort high), the router's most common decision for agent work. With
// GLM_EFFORT_MARKER=turn the effort follows the user message, so any effort benefits.

import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const PROVIDER = "strix-halo";
const WARMUP_TEXT = "Plan the implementation of a feature across several modules, considering tradeoffs.";
const STATE_FILE = join(process.env.PI_CODING_AGENT_DIR ?? join(homedir(), ".pi", "agent"), "strix-halo-warmup.json");
const STATUS_KEY = "strix-warmup";

type Snapshot = { model: string; head: unknown[]; tools?: unknown; savedAt: string };

export default function (pi: ExtensionAPI) {
	let warmup: AbortController | undefined;
	let savedThisSession = false;

	const stopWarmup = () => {
		warmup?.abort();
		warmup = undefined;
	};

	pi.on("session_start", (event, ctx) => {
		savedThisSession = false;
		stopWarmup();
		if (!ctx.hasUI || ctx.model?.provider !== PROVIDER) return;
		if (event.reason !== "startup" && event.reason !== "new") return;

		let snapshot: Snapshot;
		try {
			snapshot = JSON.parse(readFileSync(STATE_FILE, "utf8"));
		} catch {
			return; // Nothing recorded yet: the first real request saves the prefix.
		}

		const controller = new AbortController();
		warmup = controller;
		const url = `${ctx.model.baseUrl.replace(/\/+$/, "")}/chat/completions`;
		const body = {
			model: snapshot.model,
			messages: [...snapshot.head, { role: "user", content: WARMUP_TEXT }],
			...(snapshot.tools ? { tools: snapshot.tools } : {}),
			max_tokens: 1,
			stream: false,
		};
		ctx.ui.setStatus(STATUS_KEY, "warming GLM cache…");
		const started = Date.now();

		// Not awaited: startup must not wait for the prefill.
		void fetch(url, {
			method: "POST",
			headers: { "content-type": "application/json" },
			body: JSON.stringify(body),
			signal: controller.signal,
		})
			.then(async (response) => {
				await response.text();
				if (warmup !== controller) return;
				const seconds = Math.round((Date.now() - started) / 1000);
				ctx.ui.setStatus(STATUS_KEY, response.ok ? `GLM cache warm (${seconds}s)` : undefined);
			})
			.catch(() => {
				if (warmup === controller) ctx.ui.setStatus(STATUS_KEY, undefined);
			})
			.finally(() => {
				if (warmup === controller) warmup = undefined;
			});
	});

	pi.on("input", (_event, ctx) => {
		stopWarmup();
		ctx.ui.setStatus(STATUS_KEY, undefined);
	});

	pi.on("session_shutdown", () => stopWarmup());

	pi.on("before_provider_request", (event, ctx) => {
		if (savedThisSession || ctx.model?.provider !== PROVIDER) return;
		const payload = event.payload as { model?: string; messages?: Array<{ role?: string }>; tools?: unknown };
		if (!payload?.model || !Array.isArray(payload.messages)) return;
		const firstUser = payload.messages.findIndex((message) => message.role === "user");
		if (firstUser <= 0) return;
		const snapshot: Snapshot = {
			model: payload.model,
			head: payload.messages.slice(0, firstUser),
			tools: payload.tools,
			savedAt: new Date().toISOString(),
		};
		try {
			mkdirSync(dirname(STATE_FILE), { recursive: true });
			writeFileSync(STATE_FILE, JSON.stringify(snapshot), "utf8");
			savedThisSession = true;
		} catch {
			// A missing snapshot only disables the next warm-up.
		}
	});
}
