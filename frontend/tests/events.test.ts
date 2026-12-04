import { describe, expect, it } from "vitest";
import { initialVoiceView, parseEnvelope, voiceReducer, type EventEnvelope } from "../lib/events";

let seq = 0;
const ev = (type: string, payload: Record<string, unknown> = {}, generation_id?: string): EventEnvelope => ({
  type,
  session_id: "s1",
  turn_id: null,
  generation_id: generation_id ?? null,
  seq: ++seq,
  timestamp: "2026-12-03T00:00:00Z",
  payload,
});
const run = (...events: EventEnvelope[]) =>
  events.reduce((v, e) => voiceReducer(v, { kind: "event", event: e }), initialVoiceView);

describe("parseEnvelope", () => {
  it("parses bytes and rejects malformed input", () => {
    const e = ev("voice.state", { state: "listening" });
    expect(parseEnvelope(new TextEncoder().encode(JSON.stringify(e)))?.type).toBe("voice.state");
    expect(parseEnvelope("{not json")).toBeNull();
    expect(parseEnvelope(JSON.stringify({ type: "x" }))).toBeNull();
  });
});

describe("voiceReducer", () => {
  it("shows partial then commits one final user line", () => {
    const v = run(
      ev("transcript.partial", { text: "where is" }),
      ev("transcript.partial", { text: "where is my order" }),
      ev("transcript.final", { text: "Where is my order?" }),
    );
    expect(v.partial).toBe("");
    expect(v.lines).toHaveLength(1);
    expect(v.lines[0]).toMatchObject({ speaker: "user", text: "Where is my order?" });
  });

  it("dedupes repeated (turn, seq)", () => {
    const e = ev("transcript.final", { text: "hi" });
    const v = run(e, e);
    expect(v.lines).toHaveLength(1);
  });

  it("records interruption with only delivered text and drops stale output", () => {
    const v = run(
      ev("voice.state", { state: "speaking" }, "g1"),
      ev("voice.interrupted", { delivered_text: "Thanks for calling", speech_to_stop_ms: 180 }, "g1"),
      ev("response.completed", { text: "Thanks for calling SoleStreet support. Full draft." }, "g1"),
    );
    expect(v.state).toBe("interrupted");
    expect(v.interruptions).toBe(1);
    expect(v.lastInterruptMs).toBe(180);
    expect(v.lines).toHaveLength(1);
    expect(v.lines[0]).toMatchObject({ status: "interrupted", text: "Thanks for calling" });
  });

  it("accepts output from a new generation after an interruption", () => {
    const v = run(
      ev("voice.interrupted", { delivered_text: "Hi" }, "g1"),
      ev("response.completed", { text: "New answer." }, "g2"),
    );
    expect(v.lines.map((l) => l.text)).toEqual(["Hi", "New answer."]);
  });

  it("replaces the full reply line with only the heard text on barge-in", () => {
    const v = run(
      ev("response.completed", { text: "You're eligible. Expected refund $129.00. Shall I start it?" }, "g7"),
      ev("voice.interrupted", { delivered_text: "You're eligible." }, "g7"),
    );
    expect(v.lines).toHaveLength(1);
    expect(v.lines[0]).toMatchObject({ text: "You're eligible.", status: "interrupted" });
  });

  it("does not confuse a room event and a turn event with the same seq", () => {
    const a = { ...ev("transcript.final", { text: "hi" }), seq: 1, turn_id: null };
    const b = { ...ev("response.completed", { text: "Hello" }, "g8"), seq: 1, turn_id: "t1" };
    expect(run(a, b).lines).toHaveLength(2);
  });
});
