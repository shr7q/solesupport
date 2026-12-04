/** Derives inspector views (waterfall spans, model calls, retrieval, grounding) from events. */
import type { EventEnvelope } from "./events";

export interface Span {
  key: string;
  kind: "llm" | "tool" | "verify" | "turn";
  label: string;
  startMs: number;
  durationMs: number;
  status: "ok" | "failed" | "running";
  detail?: string;
}

export interface LlmCall {
  purpose: string;
  provider: string;
  model: string;
  inputTokens: number | null;
  outputTokens: number | null;
  cacheReadTokens: number;
  cacheWriteTokens: number;
  latencyMs: number;
  costUsd: number | null;
  pricingVersion: string | null;
  attempts: { provider: string; model: string; outcome: string; error: string | null; latency_ms: number }[];
  toolCalls: { name: string; arguments: unknown }[];
  textPreview: string;
  request?: {
    system: string;
    messages: { role: string; text?: string; tool_calls?: unknown[]; tool_results?: unknown[] }[];
    tools: string[];
  };
}

const t = (e: EventEnvelope) => Date.parse(e.timestamp);
const num = (v: unknown) => (typeof v === "number" ? v : null);
const s = (v: unknown) => (typeof v === "string" ? v : "");

export function turnStart(events: EventEnvelope[]): number | null {
  const start = events.find((e) => e.type === "turn.started");
  return start ? t(start) : events.length ? t(events[0]) : null;
}

export function spans(events: EventEnvelope[]): Span[] {
  const t0 = turnStart(events);
  if (t0 === null) return [];
  const out: Span[] = [];
  const open = new Map<string, EventEnvelope>();
  for (const e of events) {
    const p = e.payload as Record<string, unknown>;
    if (e.type === "tool.started") open.set(s(p.call_id), e);
    if (e.type === "tool.completed" || e.type === "tool.failed") {
      const started = open.get(s(p.call_id));
      const end = t(e);
      const startMs = started ? t(started) - t0 : end - t0 - (num(p.latency_ms) ?? 0);
      out.push({
        key: `tool-${e.seq}`,
        kind: "tool",
        label: s(p.tool),
        startMs,
        durationMs: Math.max(end - t0 - startMs, num(p.latency_ms) ?? 0),
        status: e.type === "tool.completed" ? "ok" : "failed",
        detail: s(p.code),
      });
      open.delete(s(p.call_id));
    }
    if (e.type === "step.completed") {
      const latency = num(p.latency_ms) ?? 0;
      out.push({
        key: `llm-${e.seq}`,
        kind: s(p.purpose) === "verifier" ? "verify" : "llm",
        label: `${s(p.purpose)} · ${s(p.model)}`,
        startMs: Math.max(0, t(e) - t0 - latency),
        durationMs: latency,
        status: "ok",
        detail: `${num(p.input_tokens) ?? "?"} in / ${num(p.output_tokens) ?? "?"} out`,
      });
    }
  }
  for (const [callId, e] of open) {
    out.push({ key: `open-${callId}`, kind: "tool", label: s((e.payload as Record<string, unknown>).tool),
      startMs: t(e) - t0, durationMs: 0, status: "running" });
  }
  const done = events.find((e) => e.type === "turn.completed");
  if (done) {
    out.unshift({ key: "turn", kind: "turn", label: "turn", startMs: 0, durationMs: t(done) - t0,
      status: s((done.payload as Record<string, unknown>).status) === "final" ? "ok" : "failed" });
  }
  return out.sort((a, b) => a.startMs - b.startMs);
}

export function llmCalls(events: EventEnvelope[]): LlmCall[] {
  return events
    .filter((e) => e.type === "step.completed")
    .map((e) => {
      const p = e.payload as Record<string, unknown>;
      return {
        purpose: s(p.purpose),
        provider: s(p.provider),
        model: s(p.model),
        inputTokens: num(p.input_tokens),
        outputTokens: num(p.output_tokens),
        cacheReadTokens: num(p.cache_read_tokens) ?? 0,
        cacheWriteTokens: num(p.cache_write_tokens) ?? 0,
        latencyMs: num(p.latency_ms) ?? 0,
        costUsd: num(p.cost_usd),
        pricingVersion: s(p.pricing_version) || null,
        attempts: (p.attempts as LlmCall["attempts"]) ?? [],
        toolCalls: (p.tool_calls as LlmCall["toolCalls"]) ?? [],
        textPreview: s(p.text_preview),
        request: p.request as LlmCall["request"],
      };
    });
}

export interface RetrievalRow {
  evidence_id: string;
  title: string;
  section: string;
  dense_rank: number | null;
  dense_similarity: number | null;
  lexical_rank: number | null;
  lexical_score: number | null;
  rrf_score: number;
}

export function retrievals(events: EventEnvelope[]) {
  return events
    .filter((e) => e.type === "retrieval.completed")
    .map((e) => {
      const p = e.payload as Record<string, unknown>;
      return {
        query: s(p.query),
        scopeTier: s(p.scope_tier) || "public only",
        embeddingModel: s(p.embedding_model),
        timings: (p.timings_ms ?? {}) as Record<string, number>,
        results: (p.results ?? []) as RetrievalRow[],
      };
    });
}

export function groundings(events: EventEnvelope[]) {
  return events
    .filter((e) => e.type === "grounding.completed")
    .map((e) => e.payload as {
      verdict: string; reason_code: string; failed_checks: string[]; cited: string[];
      next: string; stream_mode: string; fail_closed: boolean; verification_ms?: number;
    });
}

export const fmtMs = (v: number | null | undefined) =>
  v == null ? "unavailable" : v < 1000 ? `${Math.round(v)} ms` : `${(v / 1000).toFixed(2)} s`;

export const fmtCost = (v: number | null | undefined) =>
  v == null ? "unavailable" : v === 0 ? "$0" : v < 0.01 ? `$${v.toFixed(5)}` : `$${v.toFixed(4)}`;
