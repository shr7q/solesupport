"use client";

import {
  BarVisualizer,
  LiveKitRoom,
  RoomAudioRenderer,
  StartAudio,
  useDataChannel,
  useLocalParticipant,
  useTrackVolume,
  useVoiceAssistant,
} from "@livekit/components-react";
import type { LocalAudioTrack } from "livekit-client";
import { useEffect, useReducer, useState } from "react";
import { Mic, Spinner } from "@/components/ui/icons";
import { useVoiceSession } from "@/hooks/useVoiceSession";
import {
  initialVoiceView,
  parseEnvelope,
  VOICE_EVENTS_TOPIC,
  voiceReducer,
  type EventEnvelope,
  type VoiceState,
  type VoiceView,
} from "@/lib/events";

const DISPATCH_TIMEOUT_MS =
  Number(process.env.NEXT_PUBLIC_VOICE_AGENT_DISPATCH_TIMEOUT_SECONDS ?? "8") * 1000;

const STATE_LABEL: Record<VoiceState, string> = {
  off: "Voice off",
  connecting: "Connecting",
  listening: "Listening",
  thinking: "Thinking",
  speaking: "Speaking",
  interrupted: "Interrupted",
  error: "Error",
};

export function VoicePanel({
  sessionToken,
  onEvent,
}: {
  sessionToken: string | null;
  /** Coordinator events (with a turn id) also feed the chat transcript and inspector. */
  onEvent?: (ev: EventEnvelope) => void;
}) {
  const voice = useVoiceSession(sessionToken);
  const [consented, setConsented] = useState(false);
  const [view, dispatch] = useReducer(voiceReducer, initialVoiceView);

  const begin = () => {
    dispatch({ kind: "reset" });
    dispatch({ kind: "local_state", state: "connecting" });
    void voice.start();
  };

  const active = voice.phase === "connected" && voice.connection;

  return (
    <section aria-label="Voice conversation" className="glass rounded-2xl p-5">
      <header className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <span className="inline-flex size-9 items-center justify-center rounded-xl bg-accent/10 text-accent">
            <Mic size={18} />
          </span>
          <div>
            <h2 className="text-sm font-semibold">Voice</h2>
            <p className="text-xs text-muted">Same session as chat</p>
          </div>
        </div>
        <StatusPill state={active ? view.state : voice.phase === "requesting" ? "connecting" : "off"} />
      </header>

      {!active && (
        <div className="mt-5 flex flex-col items-center text-center">
          <Orb state={voice.phase === "requesting" ? "connecting" : "off"} />
          {!consented ? (
            <>
              <p className="mt-5 text-xs leading-relaxed text-muted">
                Voice sends your microphone audio to third-party speech providers (Deepgram for
                transcription, Cartesia for speech) through LiveKit. Nothing is recorded, and this
                demo only uses made-up customer data.
              </p>
              <button className="btn-ghost mt-3 rounded-xl px-4 py-2 text-sm font-medium" onClick={() => setConsented(true)}>
                I understand
              </button>
            </>
          ) : (
            <>
              <p className="mt-5 text-xs text-muted">Talk to SoleStreet support. You can interrupt at any time.</p>
              <button
                className="btn-primary mt-3 inline-flex items-center gap-2 rounded-xl px-5 py-2.5 text-sm font-medium"
                onClick={begin}
                disabled={voice.phase === "requesting" || !sessionToken}
              >
                {voice.phase === "requesting" ? <Spinner /> : <Mic size={16} />}
                {voice.phase === "requesting" ? "Starting…" : "Start voice"}
              </button>
            </>
          )}
          {voice.error && (
            <p role="alert" className="mt-3 rounded-lg bg-danger/10 px-3 py-2 text-xs text-danger">
              {voice.error} You can keep using chat.
            </p>
          )}
        </div>
      )}

      {active && voice.connection && (
        <LiveKitRoom
          serverUrl={voice.connection.livekit_url}
          token={voice.connection.token}
          connect
          audio={{ echoCancellation: true, noiseSuppression: true, autoGainControl: true }}
          video={false}
          onDisconnected={() => voice.stop()}
          onError={() => voice.stop("The voice connection failed.")}
          onMediaDeviceFailure={() =>
            voice.stop("Microphone access was blocked. Allow it in your browser to use voice.")
          }
        >
          <RoomAudioRenderer />
          <ActiveVoice view={view} dispatch={dispatch} onStop={voice.stop} onEvent={onEvent} />
        </LiveKitRoom>
      )}

      {!active && view.lines.length > 0 && <Transcript view={view} />}
    </section>
  );
}

function ActiveVoice({
  view,
  dispatch,
  onStop,
  onEvent,
}: {
  view: VoiceView;
  dispatch: React.Dispatch<Parameters<typeof voiceReducer>[1]>;
  onStop: (reason?: string) => void;
  onEvent?: (ev: EventEnvelope) => void;
}) {
  const { agent, state: agentState, audioTrack } = useVoiceAssistant();
  const { microphoneTrack } = useLocalParticipant();
  const micLevel = useTrackVolume(microphoneTrack?.track as LocalAudioTrack | undefined);

  useDataChannel(VOICE_EVENTS_TOPIC, (msg) => {
    const ev = parseEnvelope(msg.payload);
    if (!ev) return;
    dispatch({ kind: "event", event: ev });
    if (ev.turn_id) onEvent?.(ev);
  });

  // Worker dispatch timeout (spec 11.5): fall back to chat if no agent joins (or it leaves).
  const hasAgent = Boolean(agent);
  useEffect(() => {
    if (hasAgent) return;
    const t = setTimeout(() => onStop("The voice agent didn't join in time."), DISPATCH_TIMEOUT_MS);
    return () => clearTimeout(t);
  }, [hasAgent, onStop]);

  return (
    <div className="mt-5 space-y-4">
      <StartAudio label="Click to enable audio playback" className="w-full rounded-xl bg-subtle px-3 py-2 text-sm" />
      <div className="flex flex-col items-center">
        <Orb state={view.state} />
        <BarVisualizer
          state={agentState}
          track={audioTrack}
          barCount={9}
          className="voice-bars mt-4 flex h-12 items-center justify-center gap-1.5"
        />
      </div>
      <div className="flex items-center justify-between gap-3">
        <MicMeter level={micLevel} />
        <button className="btn-ghost rounded-xl px-4 py-2 text-sm font-medium" onClick={() => onStop()}>
          Stop voice
        </button>
      </div>

      {view.lastInterruptMs !== null && (
        <p className="rounded-lg bg-subtle px-3 py-2 text-[11px] text-muted">
          Interruptions: {view.interruptions}. Last: about {view.lastInterruptMs} ms from your
          speech to the agent stopping (measured on the server).
        </p>
      )}

      <Transcript view={view} />
    </div>
  );
}

function MicMeter({ level }: { level: number }) {
  const pct = Math.min(100, Math.round(level * 300));
  return (
    <div className="flex items-center gap-2" aria-label="Microphone level">
      <Mic size={14} className="text-muted" />
      <div className="h-1.5 w-24 overflow-hidden rounded-full bg-subtle">
        <div className="h-full rounded-full bg-linear-to-r from-accent to-accent2 transition-[width] duration-75" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

/** Animated status orb: rings while listening or speaking, a slow breathe while thinking. */
function Orb({ state }: { state: VoiceState }) {
  const live = state === "listening" || state === "speaking";
  return (
    <div className="relative flex size-28 items-center justify-center" data-state={state}>
      {live && (
        <>
          <span className="absolute inset-2 rounded-full bg-accent/30 animate-pulse-ring" />
          <span className="absolute inset-2 rounded-full bg-accent2/25 animate-pulse-ring [animation-delay:0.8s]" />
        </>
      )}
      <span
        className={`relative size-20 rounded-full bg-linear-to-br shadow-[0_12px_40px_-8px_var(--accent)] ${
          state === "off"
            ? "from-slate-300 to-slate-400 opacity-70 dark:from-slate-600 dark:to-slate-700"
            : state === "error"
              ? "from-rose-400 to-red-500"
              : "from-accent via-[#c99a63] to-accent2"
        } ${state === "thinking" || state === "connecting" ? "animate-breathe" : ""} ${state === "speaking" ? "scale-105" : ""} transition-transform`}
      >
        <span className="absolute inset-2 rounded-full bg-white/15 blur-[2px]" />
        <span className="absolute left-4 top-3 size-5 rounded-full bg-white/50 blur-md" />
      </span>
    </div>
  );
}

function Transcript({ view }: { view: VoiceView }) {
  if (!view.lines.length && !view.partial) return null;
  return (
    <ol className="scroll-soft mt-4 max-h-56 space-y-2 overflow-y-auto border-t border-line pt-4 text-sm" aria-label="Voice transcript">
      {view.lines.map((l) => (
        <li key={l.key} className={l.speaker === "user" ? "text-right" : ""}>
          <span
            className={`inline-block max-w-[90%] rounded-2xl px-3 py-1.5 text-left text-[13px] ${
              l.speaker === "user" ? "bg-linear-to-br from-accent to-accent2 text-on-accent" : "bg-subtle"
            }`}
          >
            {l.text}
            {l.status === "interrupted" && <span className="ml-2 text-[11px] opacity-70">(interrupted)</span>}
          </span>
        </li>
      ))}
      {view.partial && (
        <li className="text-right">
          <span className="inline-block max-w-[90%] rounded-2xl border border-dashed border-line px-3 py-1.5 text-[13px] text-muted">
            {view.partial}
          </span>
        </li>
      )}
    </ol>
  );
}

const PILL: Partial<Record<VoiceState, string>> = {
  listening: "bg-success/10 text-success",
  speaking: "bg-accent/10 text-accent",
  thinking: "bg-accent2/10 text-accent2",
  connecting: "bg-warn/10 text-warn",
  interrupted: "bg-warn/10 text-warn",
  error: "bg-danger/10 text-danger",
};

function StatusPill({ state }: { state: VoiceState }) {
  return (
    <span
      role="status"
      aria-live="polite"
      data-state={state}
      className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-medium ${PILL[state] ?? "bg-subtle text-muted"}`}
    >
      <span className={`size-1.5 rounded-full bg-current ${state === "listening" || state === "speaking" ? "animate-pulse" : ""}`} />
      {STATE_LABEL[state] ?? state}
    </span>
  );
}
