import { describe, expect, it } from "vitest";
import { chatReducer, initialChat, sessionTotals, type ChatState } from "../lib/chat";
import type { EventEnvelope } from "../lib/events";
import { SseParser } from "../lib/sse";

let seq = 0;
const ev = (type: string, payload: Record<string, unknown> = {}, turn = "t1"): EventEnvelope => ({
  type,
  session_id: "s1",
  turn_id: turn,
  generation_id: null,
  seq: ++seq,
  timestamp: "2026-12-03T00:00:00Z",
  payload,
});
const run = (...events: EventEnvelope[]) =>
  events.reduce<ChatState>((s, e) => chatReducer(s, { kind: "event", event: e }), initialChat);

describe("SseParser", () => {
  it("handles split chunks, CRLF, comments and multi-line data", () => {
    const p = new SseParser();
    expect(p.push(": connected\n\nid: 1\nevent: turn.st")).toEqual([]);
    expect(p.push("arted\r\ndata: {\"a\":\r\ndata: 1}\r\n\r\nevent: x\n")).toEqual([
      { event: "turn.started", id: "1", data: '{"a":\n1}' },
    ]);
    expect(p.push("data: 2\n\n")).toEqual([{ event: "x", id: null, data: "2" }]);
  });
});

describe("chatReducer", () => {
  it("streams deltas, shows tool progress before the reply, and finalizes", () => {
    const s = run(
      ev("turn.started", { modality: "chat" }),
      ev("tool.started", { tool: "get_membership", call_id: "c1" }),
      ev("tool.completed", { tool: "get_membership", call_id: "c1", code: "OK", latency_ms: 4 }),
      ev("response.delta", { text: "You're ", stream_mode: "raw" }),
      ev("response.delta", { text: "Gold.", stream_mode: "raw" }),
      ev("response.completed", { text: "You're Gold.", citations: [], stream_mode: "raw" }),
      ev("turn.completed", { status: "final", usage: { input_tokens: 10, output_tokens: 2, cost_usd: 0.001 } }),
    );
    const m = s.messages[0];
    expect(m.steps).toEqual([{ callId: "c1", tool: "get_membership", status: "ok", code: "OK", message: undefined, latencyMs: 4 }]);
    expect(m.text).toBe("You're Gold.");
    expect(m.status).toBe("final");
    expect(m.streamMode).toBe("raw");
    expect(s.busy).toBe(false);
    expect(s.events.t1).toHaveLength(7);
  });

  it("drops a preview on reset and dedupes repeated events", () => {
    const delta = ev("response.delta", { text: "Let me check", stream_mode: "raw" });
    const s = run(ev("turn.started"), delta, delta, ev("response.reset", { reason: "tool_call" }),
      ev("response.delta", { text: "Done.", stream_mode: "verified" }));
    expect(s.messages[0].text).toBe("Done.");
    expect(s.messages[0].streamMode).toBe("verified");
  });

  it("tracks pending action, receipt and cancellation", () => {
    const pending = { pending_action_id: "ACT-1", expected_refund_cents: 12900 };
    let s = run(ev("turn.started"), ev("action.pending", { pending_action: pending }));
    expect(s.pendingAction?.pending_action_id).toBe("ACT-1");
    s = [ev("turn.started", {}, "t2"), ev("action.committed", { receipt: { return_id: "RTN-1" } }, "t2")].reduce(
      (st, e) => chatReducer(st, { kind: "event", event: e }), s);
    expect(s.pendingAction).toBeNull();
    expect(s.receipts.map((r) => r.return_id)).toEqual(["RTN-1"]);
    s = chatReducer(s, { kind: "receipt", receipt: { return_id: "RTN-1" } as never });
    expect(s.receipts).toHaveLength(1);
  });

  it("marks cancelled and failed turns honestly", () => {
    const s = run(ev("turn.started"), ev("response.delta", { text: "Partial" }), ev("turn.cancelled", { reason: "user" }),
      ev("turn.completed", { status: "interrupted" }));
    expect(s.messages[0].status).toBe("interrupted");
    expect(s.messages[0].text).toBe("Partial");
    const closed = chatReducer(run(ev("turn.started", {}, "t9")), { kind: "stream_closed" });
    expect(closed.messages[0].status).toBe("error");
  });

  it("shows retries and provider fallback as notices", () => {
    const s = run(ev("turn.started"), ev("retry.scheduled", { provider: "anthropic", reason: "timeout", attempt: 2 }),
      ev("fallback", { to_provider: "openai", reason: "timeout" }));
    expect(s.messages[0].notices).toEqual([
      "Retrying anthropic after timeout (attempt 2).",
      "Switched to backup model (openai) after timeout.",
    ]);
  });

  it("names the backup model and labels a simulated outage", () => {
    const s = run(ev("turn.started"),
      ev("retry.scheduled", { provider: "anthropic", reason: "simulated_outage", attempt: 2 }),
      ev("fallback", { to_provider: "anthropic", to_model: "claude-sonnet-5-5", reason: "simulated_outage" }));
    expect(s.messages[0].notices).toEqual([
      "Retrying anthropic after simulated outage (attempt 2).",
      "Switched to backup model (claude-sonnet-5-5) after simulated outage.",
    ]);
    const twice = run(ev("turn.started"),
      ev("fallback", { to_model: "claude-sonnet-5-5", reason: "simulated_outage" }),
      ev("fallback", { to_model: "claude-sonnet-5-5", reason: "simulated_outage" }));
    expect(twice.messages[0].notices).toHaveLength(1);
  });

  it("restores a session and rebuilds tool steps from recorded traces", () => {
    const s = chatReducer(initialChat, {
      kind: "restore",
      snapshot: {
        session_id: "s1", profile: { display_name: "Alex" }, verified: true, expires_at: "",
        pending_action: null, receipts: [],
        messages: [
          { turn_id: "t1", role: "user", content: "hi", modality: "chat", status: "final", citations: [], created_at: "" },
          { turn_id: "t1", role: "assistant", content: "Hello", modality: "voice", status: "final", citations: [], created_at: "" },
        ],
      },
      turns: [{ turn_id: "t1", events: [ev("tool.started", { tool: "x", call_id: "a" }), ev("tool.completed", { tool: "x", call_id: "a" }),
        ev("turn.completed", { usage: { input_tokens: 5, output_tokens: 1, cost_usd: null } })] }],
    });
    expect(s.messages.map((m) => m.text)).toEqual(["hi", "Hello"]);
    expect(s.messages[1].modality).toBe("voice");
    expect(s.messages[1].steps[0].status).toBe("ok");
    expect(sessionTotals(s.messages)).toEqual({ turns: 1, inputTokens: 5, cachedTokens: 0, outputTokens: 1, costUsd: null });
  });

  it("shows voice turns in the chat transcript and honours barge-in", () => {
    const s = run(
      ev("turn.started", { modality: "voice", user_text: "Return my shoes" }, "v1"),
      ev("action.pending", { pending_action: { pending_action_id: "ACT-9" } }, "v1"),
      ev("response.completed", { text: "You're eligible. Refund $129.00. Shall I start it?" }, "v1"),
      ev("turn.completed", { status: "final" }, "v1"),
      ev("voice.interrupted", { delivered_text: "You're eligible." }, "v1"),
    );
    expect(s.messages.map((m) => [m.role, m.modality, m.text])).toEqual([
      ["user", "voice", "Return my shoes"],
      ["assistant", "voice", "You're eligible."],
    ]);
    expect(s.messages[1].status).toBe("interrupted");
    expect(s.pendingAction).toBeNull(); // unheard quote is superseded server-side
  });
});
