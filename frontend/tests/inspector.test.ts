import { describe, expect, it } from "vitest";
import type { EventEnvelope } from "../lib/events";
import { fmtCost, fmtMs, groundings, llmCalls, retrievals, spans } from "../lib/inspector";

const at = (ms: number) => new Date(Date.UTC(2026, 11, 3, 0, 0, 0, ms)).toISOString();
let seq = 0;
const ev = (type: string, ms: number, payload: Record<string, unknown> = {}): EventEnvelope => ({
  type, session_id: "s", turn_id: "t", generation_id: null, seq: ++seq, timestamp: at(ms), payload,
});

const EVENTS = [
  ev("turn.started", 0),
  ev("step.completed", 400, { purpose: "planner", model: "claude-opus-5-5", provider: "anthropic", latency_ms: 380,
    input_tokens: 100, output_tokens: 20, cost_usd: 0.0008, pricing_version: "2026-11-03",
    attempts: [{ provider: "anthropic", model: "m", outcome: "ok", error: null, latency_ms: 380 }],
    tool_calls: [{ name: "get_membership", arguments: {} }], text_preview: "" }),
  ev("tool.started", 410, { tool: "get_membership", call_id: "c1" }),
  ev("tool.failed", 450, { tool: "get_membership", call_id: "c1", code: "AUTH_REQUIRED", latency_ms: 38 }),
  ev("retrieval.completed", 500, { query: "q", scope_tier: null, embedding_model: "e", timings_ms: { dense_ms: 3 },
    results: [{ evidence_id: "RET-001#x", title: "T", section: "S", dense_rank: 1, dense_similarity: 0.5,
      lexical_rank: null, lexical_score: null, rrf_score: 0.016 }] }),
  ev("grounding.completed", 600, { verdict: "supported", reason_code: "ok", failed_checks: [], cited: [],
    next: "deliver", stream_mode: "raw", fail_closed: false }),
  ev("turn.completed", 700, { status: "final" }),
];

describe("inspector derivations", () => {
  it("builds a waterfall with real offsets", () => {
    const sp = spans(EVENTS);
    expect(sp[0]).toMatchObject({ kind: "turn", startMs: 0, durationMs: 700, status: "ok" });
    const llm = sp.find((s) => s.kind === "llm")!;
    expect(llm).toMatchObject({ startMs: 20, durationMs: 380 });
    const tool = sp.find((s) => s.kind === "tool")!;
    expect(tool).toMatchObject({ label: "get_membership", startMs: 410, durationMs: 40, status: "failed", detail: "AUTH_REQUIRED" });
  });

  it("extracts model calls, retrieval and grounding", () => {
    expect(llmCalls(EVENTS)[0]).toMatchObject({ model: "claude-opus-5-5", inputTokens: 100, costUsd: 0.0008 });
    const r = retrievals(EVENTS)[0];
    expect(r.scopeTier).toBe("public only");
    expect(r.results[0].evidence_id).toBe("RET-001#x");
    expect(groundings(EVENTS)[0].verdict).toBe("supported");
  });

  it("formats unknown values as unavailable", () => {
    expect(fmtCost(null)).toBe("unavailable");
    expect(fmtMs(undefined)).toBe("unavailable");
    expect(fmtMs(1530)).toBe("1.53 s");
    expect(fmtCost(0.0008)).toBe("$0.00080");
  });
});
