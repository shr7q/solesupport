/**
 * Chat state reducer. One assistant message per turn, built from the same event envelopes the
 * voice data channel carries. `response.completed` is authoritative for the final text;
 * `response.delta` only previews it and `response.reset` discards a preview.
 */
import type { Citation, PendingAction, Receipt, SessionSnapshot } from "./api";
import type { EventEnvelope } from "./events";

export interface ToolStep {
  callId: string;
  tool: string;
  status: "running" | "ok" | "failed";
  code?: string;
  message?: string;
  latencyMs?: number;
}

export interface Usage {
  llm_calls?: number;
  input_tokens?: number | null;
  output_tokens?: number | null;
  cache_read_tokens?: number;
  cache_write_tokens?: number;
  cost_usd?: number | null;
  total_ms?: number;
  first_text_ms?: number | null;
  tool_ms?: number;
  llm_latency_ms?: number;
  pricing_version?: string | null;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
  status: "streaming" | "final" | "interrupted" | "error";
  modality?: "chat" | "voice";
  streamMode?: "raw" | "verified";
  citations: Citation[];
  steps: ToolStep[];
  notices: string[];
  turnId?: string;
  usage?: Usage;
}

export interface ChatState {
  messages: ChatMessage[];
  busy: boolean;
  activeTurnId: string | null;
  pendingAction: PendingAction | null;
  receipts: Receipt[];
  events: Record<string, EventEnvelope[]>; // by turn id, for the inspector
  seen: string[];
}

export const initialChat: ChatState = {
  messages: [],
  busy: false,
  activeTurnId: null,
  pendingAction: null,
  receipts: [],
  events: {},
  seen: [],
};

export type ChatAction =
  | { kind: "user"; id: string; text: string }
  | { kind: "event"; event: EventEnvelope }
  | { kind: "restore"; snapshot: SessionSnapshot; turns?: { turn_id: string; events: EventEnvelope[] }[] }
  | { kind: "local_error"; message: string }
  | { kind: "stream_closed" }
  | { kind: "pending"; action: PendingAction | null }
  | { kind: "receipt"; receipt: Receipt }
  | { kind: "reset" };

const str = (v: unknown) => (typeof v === "string" ? v : "");
const MAX_SEEN = 2000;

const why = (p: Record<string, unknown>) => str(p.reason).replaceAll("_", " ");

const NOTICE: Record<string, (p: Record<string, unknown>) => string> = {
  "retry.scheduled": (p) => `Retrying ${str(p.provider)} after ${why(p)} (attempt ${p.attempt}).`,
  fallback: (p) => `Switched to backup model (${str(p.to_model) || str(p.to_provider)}) after ${why(p)}.`,
  error: (p) => `${str(p.code) || "Error"}${p.reason ? `: ${str(p.reason)}` : ""}`,
};

function updateTurn(state: ChatState, turnId: string, fn: (m: ChatMessage) => ChatMessage): ChatMessage[] {
  return state.messages.map((m) => (m.role === "assistant" && m.turnId === turnId ? fn(m) : m));
}

export function chatReducer(state: ChatState, action: ChatAction): ChatState {
  switch (action.kind) {
    case "reset":
      return initialChat;
    case "user":
      return {
        ...state,
        busy: true,
        messages: [
          ...state.messages,
          { id: action.id, role: "user", text: action.text, status: "final", citations: [], steps: [], notices: [] },
        ],
      };
    case "local_error": {
      const last = state.messages[state.messages.length - 1];
      const msg: ChatMessage = {
        id: `err-${state.messages.length}`,
        role: "assistant",
        text: action.message,
        status: "error",
        citations: [],
        steps: [],
        notices: [],
      };
      return {
        ...state,
        busy: false,
        activeTurnId: null,
        messages: last?.status === "streaming" ? [...state.messages.slice(0, -1), msg] : [...state.messages, msg],
      };
    }
    case "stream_closed":
      return {
        ...state,
        busy: false,
        activeTurnId: null,
        messages: state.messages.map((m) =>
          m.status === "streaming" ? { ...m, status: m.text ? "interrupted" : "error", text: m.text || "The connection closed before a reply arrived." } : m,
        ),
      };
    case "pending":
      return { ...state, pendingAction: action.action };
    case "receipt":
      return {
        ...state,
        pendingAction: null,
        receipts: state.receipts.some((r) => r.return_id === action.receipt.return_id)
          ? state.receipts
          : [...state.receipts, action.receipt],
      };
    case "restore": {
      const s = action.snapshot;
      const messages: ChatMessage[] = s.messages.map((m, i): ChatMessage => ({
        id: `${m.turn_id}-${m.role}-${i}`,
        role: m.role,
        text: m.content,
        status: m.status === "final" ? "final" : m.status === "interrupted" ? "interrupted" : "error",
        modality: m.modality,
        citations: m.citations ?? [],
        steps: [],
        notices: [],
        turnId: m.turn_id,
      }));
      const events: Record<string, EventEnvelope[]> = {};
      for (const t of action.turns ?? []) events[t.turn_id] = t.events;
      // Rebuild tool steps and usage on restored assistant messages from recorded traces.
      for (const msg of messages) {
        if (msg.role !== "assistant" || !msg.turnId || !events[msg.turnId]) continue;
        let tmp: ChatMessage = { ...msg, steps: [], notices: [] };
        for (const ev of events[msg.turnId]) tmp = applyToMessage(tmp, ev);
        msg.steps = tmp.steps;
        msg.usage = tmp.usage;
        msg.streamMode = tmp.streamMode;
      }
      return {
        ...initialChat,
        messages,
        pendingAction: s.pending_action,
        receipts: s.receipts,
        events,
      };
    }
    case "event":
      return applyEvent(state, action.event);
  }
}

function applyToMessage(m: ChatMessage, ev: EventEnvelope): ChatMessage {
  const p = ev.payload as Record<string, unknown>;
  switch (ev.type) {
    case "tool.started":
      return {
        ...m,
        steps: [...m.steps, { callId: str(p.call_id), tool: str(p.tool), status: "running" }],
      };
    case "tool.completed":
    case "tool.failed": {
      const status = ev.type === "tool.completed" ? "ok" : "failed";
      const idx = m.steps.findIndex((s) => s.callId === str(p.call_id) && s.status === "running");
      const step: ToolStep = {
        callId: str(p.call_id),
        tool: str(p.tool),
        status,
        code: str(p.code) || undefined,
        message: str(p.message) || undefined,
        latencyMs: typeof p.latency_ms === "number" ? p.latency_ms : undefined,
      };
      const steps = idx >= 0 ? m.steps.map((s, i) => (i === idx ? step : s)) : [...m.steps, step];
      return { ...m, steps };
    }
    case "retry.scheduled":
    case "fallback":
    case "error": {
      // A turn can call the model more than once; say the same thing once.
      const note = NOTICE[ev.type](p);
      return m.notices.includes(note) ? m : { ...m, notices: [...m.notices, note] };
    }
    case "response.delta":
      return {
        ...m,
        text: m.text + str(p.text),
        streamMode: (str(p.stream_mode) as ChatMessage["streamMode"]) || m.streamMode,
      };
    case "response.reset":
      return { ...m, text: "" };
    case "response.completed":
      return {
        ...m,
        text: str(p.text),
        status: "final",
        citations: Array.isArray(p.citations) ? (p.citations as Citation[]) : [],
        streamMode: (str(p.stream_mode) as ChatMessage["streamMode"]) || m.streamMode,
      };
    case "turn.cancelled":
      return { ...m, status: "interrupted", text: m.text || "Stopped." };
    case "voice.interrupted":
      return { ...m, status: "interrupted", text: str(p.delivered_text).trim() || "(interrupted before any reply was heard)" };
    case "turn.completed": {
      const usage = (p.usage ?? undefined) as Usage | undefined;
      const status = str(p.status);
      return {
        ...m,
        usage,
        status: status === "interrupted" ? "interrupted" : m.status === "streaming" ? (status === "failed" ? "error" : "final") : m.status,
      };
    }
    default:
      return m;
  }
}

function applyEvent(state: ChatState, ev: EventEnvelope): ChatState {
  const turnId = ev.turn_id ?? "";
  const key = `${turnId}:${ev.seq}:${ev.type}`;
  if (!turnId || state.seen.includes(key)) return state;
  const seen = [...state.seen, key].slice(-MAX_SEEN);
  const events = { ...state.events, [turnId]: [...(state.events[turnId] ?? []), ev] };
  let next: ChatState = { ...state, seen, events };
  const p = ev.payload as Record<string, unknown>;

  if (ev.type === "turn.started") {
    if (!next.messages.some((m) => m.role === "assistant" && m.turnId === turnId)) {
      const voice = str(p.modality) === "voice";
      // Voice turns have no typed user message: show the final transcript from the server.
      const spokenUser: ChatMessage[] =
        voice && str(p.user_text)
          ? [{ id: `voice-user-${turnId}`, role: "user", text: str(p.user_text), status: "final",
              modality: "voice", citations: [], steps: [], notices: [], turnId }]
          : [];
      next = {
        ...next,
        busy: true,
        activeTurnId: turnId,
        messages: [
          ...next.messages,
          ...spokenUser,
          {
            id: `assistant-${turnId}`,
            role: "assistant",
            text: "",
            status: "streaming",
            modality: str(p.modality) === "voice" ? "voice" : "chat",
            citations: [],
            steps: [],
            notices: [],
            turnId,
          },
        ],
      };
    }
    return next;
  }
  if (ev.type === "action.pending") next = { ...next, pendingAction: (p.pending_action as PendingAction) ?? null };
  if (ev.type === "action.committed" && p.receipt) {
    next = chatReducer(next, { kind: "receipt", receipt: p.receipt as Receipt });
  }
  if (ev.type === "action.cancelled") next = { ...next, pendingAction: null };
  if (ev.type === "turn.completed") next = { ...next, busy: false, activeTurnId: null };
  if (ev.type === "voice.interrupted") {
    // The server supersedes a quote the customer did not hear in full.
    const quotedHere = (state.events[turnId] ?? []).some((e) => e.type === "action.pending");
    if (quotedHere) next = { ...next, pendingAction: null };
  }
  return { ...next, messages: updateTurn(next, turnId, (m) => applyToMessage(m, ev)) };
}

/** Session-wide usage totals. Cost is unknown if any turn's cost is unknown (never partial). */
export function sessionTotals(messages: ChatMessage[]) {
  const usages = messages.filter((m) => m.usage).map((m) => m.usage as Usage);
  const sum = (k: keyof Usage) =>
    usages.some((u) => u[k] == null) ? null : usages.reduce((a, u) => a + Number(u[k] ?? 0), 0);
  const cached = usages.reduce((a, u) => a + (u.cache_read_tokens ?? 0), 0);
  const uncached = usages.length ? sum("input_tokens") : 0;
  return {
    turns: usages.length,
    // All prompt tokens: uncached + cache writes + cache reads (Anthropic reports them apart).
    inputTokens: uncached == null ? null : uncached + cached + usages.reduce((a, u) => a + (u.cache_write_tokens ?? 0), 0),
    cachedTokens: cached,
    outputTokens: usages.length ? sum("output_tokens") : 0,
    costUsd: usages.length ? sum("cost_usd") : 0,
  };
}
