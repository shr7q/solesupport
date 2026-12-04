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
    <section
      aria-label="Voice conversation"
      className="rounded-2xl border border-line bg-surface p-6 shadow-sm"
    >
      <header className="flex items-center justify-between gap-4">
        <div>
          <h2 className="text-lg font-semibold">Voice</h2>
          <p className="text-sm text-muted">
            Talk to SoleStreet support. You can interrupt any time. Same session as the chat.
          </p>
        </div>
        <StatusPill state={active ? view.state : voice.phase === "requesting" ? "connecting" : "off"} />
      </header>

      {!consented && (
        <div className="mt-5 rounded-xl bg-subtle p-4 text-sm">
          <p>
            Voice sends your microphone audio to third-party speech providers (Deepgram for
            transcription, Cartesia for speech) through LiveKit. Nothing is recorded, and this demo
            only uses made-up customer data.
          </p>
          <button
            className="mt-3 rounded-lg bg-ink px-4 py-2 text-sm font-medium text-paper"
            onClick={() => setConsented(true)}
          >
            I understand
          </button>
        </div>
      )}

      {consented && !active && (
        <div className="mt-5 flex items-center gap-3">
          <button
            className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white disabled:opacity-60"
            onClick={begin}
            disabled={voice.phase === "requesting" || !sessionToken}
          >
            {voice.phase === "requesting" ? "Starting…" : "Start voice"}
          </button>
          {voice.error && (
            <p role="alert" className="text-sm text-danger">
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
    <div className="mt-5 space-y-5">
      <StartAudio label="Click to enable audio playback" className="rounded-lg bg-subtle px-3 py-2 text-sm" />
      <div className="grid gap-4 sm:grid-cols-[1fr_auto] sm:items-center">
        <div>
          <p className="mb-2 text-xs uppercase tracking-wide text-muted">Agent audio</p>
          <BarVisualizer
            state={agentState}
            track={audioTrack}
            barCount={9}
            className="voice-bars flex h-16 items-center justify-center gap-1.5"
          />
        </div>
        <div className="flex items-center gap-3">
          <MicMeter level={micLevel} />
          <button
            className="rounded-lg border border-line px-4 py-2 text-sm font-medium hover:bg-subtle"
            onClick={() => onStop()}
          >
            Stop voice
          </button>
        </div>
      </div>

      {view.lastInterruptMs !== null && (
        <p className="text-xs text-muted">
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
      <span className="text-xs text-muted">Mic</span>
      <div className="h-2 w-20 overflow-hidden rounded-full bg-subtle">
        <div className="h-full bg-accent transition-[width] duration-75" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

function Transcript({ view }: { view: VoiceView }) {
  return (
    <ol className="space-y-2 text-sm" aria-label="Voice transcript">
      {view.lines.map((l) => (
        <li key={l.key} className={l.speaker === "user" ? "text-right" : ""}>
          <span
            className={`inline-block max-w-[85%] rounded-xl px-3 py-2 ${
              l.speaker === "user" ? "bg-ink text-paper" : "bg-subtle"
            }`}
          >
            {l.text}
            {l.status === "interrupted" && (
              <span className="ml-2 text-xs text-muted">(interrupted)</span>
            )}
          </span>
        </li>
      ))}
      {view.partial && (
        <li className="text-right">
          <span className="inline-block max-w-[85%] rounded-xl border border-dashed border-line px-3 py-2 text-muted">
            {view.partial}
          </span>
        </li>
      )}
    </ol>
  );
}

function StatusPill({ state }: { state: VoiceState }) {
  return (
    <span
      role="status"
      aria-live="polite"
      data-state={state}
      className="rounded-full border border-line px-3 py-1 text-xs font-medium"
    >
      {STATE_LABEL[state] ?? state}
    </span>
  );
}
