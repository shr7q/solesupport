import { describe, expect, it } from "vitest";
import { inline, parseRichText } from "../lib/richtext";
import { chatReducer, initialChat, sessionTotals } from "../lib/chat";

describe("parseRichText", () => {
  it("renders bold, bullets, numbers and paragraphs as data, not HTML", () => {
    const blocks = parseRichText(
      "You're on **Gold**.\n\n- **Refund:** $190.08\n- Last day: 2027-01-20\n\n1. Pack them\n2. Ship them\nThanks <b>x</b>",
    );
    expect(blocks.map((b) => b.kind)).toEqual(["p", "ul", "ol", "p"]);
    expect(blocks[0]).toEqual({ kind: "p", lines: [[{ text: "You're on ", bold: false }, { text: "Gold", bold: true }, { text: ".", bold: false }]] });
    expect(blocks[1].kind === "ul" && blocks[1].items[0][0]).toEqual({ text: "Refund:", bold: true });
    expect(blocks[3].kind === "p" && blocks[3].lines[0][0].text).toBe("Thanks <b>x</b>"); // stays text
  });

  it("keeps an unclosed ** while streaming and separates paragraphs", () => {
    expect(inline("Expected **refu")).toEqual([{ text: "Expected **refu", bold: false }]);
    const b = parseRichText("one\ntwo\n\nthree");
    expect(b).toHaveLength(2);
    expect(b[0].kind === "p" && b[0].lines).toHaveLength(2);
  });
});

describe("sessionTotals", () => {
  it("counts cached prompt tokens in input", () => {
    const s = chatReducer(initialChat, {
      kind: "restore",
      snapshot: { session_id: "s", profile: {}, verified: true, expires_at: "", pending_action: null, receipts: [],
        messages: [{ turn_id: "t", role: "assistant", content: "x", modality: "chat", status: "final", citations: [], created_at: "" }] } as never,
      turns: [{ turn_id: "t", events: [{ type: "turn.completed", session_id: "s", turn_id: "t", generation_id: null, seq: 1, timestamp: "",
        payload: { usage: { input_tokens: 8, output_tokens: 10, cache_read_tokens: 2000, cache_write_tokens: 300, cost_usd: 0.01 } } }] }],
    });
    expect(sessionTotals(s.messages)).toMatchObject({ inputTokens: 2308, cachedTokens: 2000, costUsd: 0.01 });
  });
});
