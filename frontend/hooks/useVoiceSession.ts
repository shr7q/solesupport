"use client";

import { useCallback, useRef, useState } from "react";
import { ApiError, fetchVoiceToken, type VoiceTokenResponse } from "@/lib/api";

export type VoicePhase = "off" | "requesting" | "connected" | "error";

/**
 * Owns the voice session lifecycle: token fetch, connect, teardown.
 * The LiveKit room itself is rendered by <LiveKitRoom>, which disconnects and unpublishes
 * the mic track when `connection` becomes null.
 */
export function useVoiceSession(sessionToken: string | null) {
  const [phase, setPhase] = useState<VoicePhase>("off");
  const [connection, setConnection] = useState<VoiceTokenResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);

  const start = useCallback(async () => {
    if (!sessionToken) {
      setError("Pick a demo customer first.");
      setPhase("error");
      return;
    }
    abort.current?.abort();
    const ctrl = new AbortController();
    abort.current = ctrl;
    setError(null);
    setPhase("requesting");
    try {
      const conn = await fetchVoiceToken(sessionToken, ctrl.signal);
      setConnection(conn);
      setPhase("connected");
    } catch (e) {
      if (ctrl.signal.aborted) return;
      setError(e instanceof ApiError ? e.body.message : "Could not reach the voice service.");
      setPhase("error");
    }
  }, [sessionToken]);

  const stop = useCallback((reason?: string) => {
    abort.current?.abort();
    setConnection(null);
    if (reason) {
      setError(reason);
      setPhase("error");
    } else {
      setPhase("off");
    }
  }, []);

  return { phase, connection, error, start, stop };
}
