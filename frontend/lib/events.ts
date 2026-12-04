/**
 * Unified event envelope (PROJECT_SPEC.md section 10.1) and the voice reducer.
 * Chat (SSE) and voice (LiveKit data channel, topic `support.events`) deliver the same JSON.
 */
import { z } from "zod";

export const VOICE_EVENTS_TOPIC = "support.events";

export const EnvelopeSchema = z.object({
  type: z.string(),
  session_id: z.string(),
  turn_id: z.string().nullish(),
  generation_id: z.string().nullish(),
  seq: z.number().int().nonnegative(),
  timestamp: z.string(),
  payload: z.record(z.string(), z.unknown()).default({}),
});
export type EventEnvelope = z.infer<typeof EnvelopeSchema>;

export type VoiceState =
  | "off"
  | "connecting"
  | "listening"
  | "thinking"
  | "speaking"
  | "interrupted"
  | "error";

export interface TranscriptLine {
  key: string;
  speaker: "user" | "assistant";
  text: string;
  status: "final" | "interrupted";
  generationId?: string | null;
}

export interface VoiceView {
  state: VoiceState;
  partial: string;
  lines: TranscriptLine[];
  seen: string[];
  cancelledGenerations: string[];
  lastInterruptMs: number | null;
  interruptions: number;
}

export const initialVoiceView: VoiceView = {
  state: "off",
  partial: "",
  lines: [],
  seen: [],
  cancelledGenerations: [],
  lastInterruptMs: null,
  interruptions: 0,
};

const MAX_SEEN = 500;

export type VoiceAction =
  | { kind: "event"; event: EventEnvelope }
  | { kind: "local_state"; state: VoiceState }
  | { kind: "reset" };

/** Parse a raw data-channel payload. Returns null for malformed input instead of throwing. */
export function parseEnvelope(raw: Uint8Array | string): EventEnvelope | null {
  try {
    const text = typeof raw === "string" ? raw : new TextDecoder().decode(raw);
    const result = EnvelopeSchema.safeParse(JSON.parse(text));
    return result.success ? result.data : null;
  } catch {
    return null;
  }
}

const str = (v: unknown): string => (typeof v === "string" ? v : "");

export function voiceReducer(view: VoiceView, action: VoiceAction): VoiceView {
  if (action.kind === "reset") return initialVoiceView;
  if (action.kind === "local_state") return { ...view, state: action.state };

  const ev = action.event;
  const dedupeKey = `${ev.turn_id ?? "room"}:${ev.seq}:${ev.type}`;
  if (view.seen.includes(dedupeKey)) return view;
  const seen = [...view.seen, dedupeKey].slice(-MAX_SEEN);
  const gen = ev.generation_id ?? null;
  if (gen && view.cancelledGenerations.includes(gen) && ev.type !== "voice.interrupted") {
    return { ...view, seen }; // stale output from a cancelled generation
  }
  const p = ev.payload;

  switch (ev.type) {
    case "voice.state": {
      const s = str(p.state) as VoiceState;
      return { ...view, seen, state: s || view.state };
    }
    case "transcript.partial":
      return { ...view, seen, partial: str(p.text) };
    case "transcript.final": {
      const text = str(p.text).trim();
      if (!text) return { ...view, seen, partial: "" };
      return {
        ...view,
        seen,
        partial: "",
        lines: [
          ...view.lines,
          { key: dedupeKey, speaker: "user", text, status: "final" },
        ],
      };
    }
    case "response.completed": {
      const text = str(p.text).trim();
      if (!text) return { ...view, seen };
      return {
        ...view,
        seen,
        lines: [
          ...view.lines,
          { key: dedupeKey, speaker: "assistant", text, status: "final", generationId: gen },
        ],
      };
    }
    case "voice.interrupted": {
      const delivered = str(p.delivered_text).trim();
      const ms = typeof p.speech_to_stop_ms === "number" ? p.speech_to_stop_ms : null;
      // The full reply line (sent before playback) is replaced by only what was heard.
      const kept = gen ? view.lines.filter((l) => !(l.speaker === "assistant" && l.generationId === gen)) : view.lines;
      return {
        ...view,
        seen,
        state: "interrupted",
        cancelledGenerations: gen
          ? [...view.cancelledGenerations, gen].slice(-50)
          : view.cancelledGenerations,
        interruptions: view.interruptions + 1,
        lastInterruptMs: ms,
        lines: delivered
          ? [
              ...kept,
              {
                key: dedupeKey,
                speaker: "assistant",
                text: delivered,
                status: "interrupted",
                generationId: gen,
              },
            ]
          : kept,
      };
    }
    default:
      return { ...view, seen };
  }
}
