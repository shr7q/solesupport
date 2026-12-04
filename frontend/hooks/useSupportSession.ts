"use client";

import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  createSession,
  getSession,
  getTurns,
  verifySession,
  type RecordedTurn,
  type SessionSnapshot,
} from "@/lib/api";

const STORAGE_KEY = "solesupport.session";

export interface SupportSession {
  token: string;
  sessionId: string;
  displayName: string;
  verified: boolean;
  demoCode?: string;
  demoLabel?: string;
}

function load(): SupportSession | null {
  try {
    const raw = window.sessionStorage.getItem(STORAGE_KEY);
    return raw ? (JSON.parse(raw) as SupportSession) : null;
  } catch {
    return null;
  }
}

function save(s: SupportSession | null) {
  try {
    if (s) window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(s));
    else window.sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // storage blocked: the session still works until reload
  }
}

/**
 * Demo session lifecycle. The opaque token lives in sessionStorage (this tab only) so a reload
 * or reconnect restores the conversation; choosing another profile starts a new session.
 */
export function useSupportSession(onRestore: (snap: SessionSnapshot, turns: RecordedTurn[]) => void) {
  const [session, setSession] = useState<SupportSession | null>(null);
  const [restoring, setRestoring] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const update = useCallback((s: SupportSession | null) => {
    save(s);
    setSession(s);
  }, []);

  const refresh = useCallback(
    async (s: SupportSession) => {
      try {
        const [snap, turns] = await Promise.all([getSession(s.token), getTurns(s.token)]);
        const next = { ...s, verified: snap.verified, displayName: snap.profile.display_name };
        update(next);
        onRestore(snap, turns.turns);
        return next;
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) {
          update(null);
          setError("Your session expired. Pick a profile to start again.");
          return null;
        }
        throw e;
      }
    },
    [onRestore, update],
  );

  useEffect(() => {
    const stored = load();
    Promise.resolve()
      .then(() => (stored ? refresh(stored) : null))
      .catch(() => setError("Couldn't reach the support service."))
      .finally(() => setRestoring(false));
  }, [refresh]);

  const start = useCallback(
    async (demoKey: string) => {
      setError(null);
      const created = await createSession(demoKey);
      const s: SupportSession = {
        token: created.token,
        sessionId: created.session_id,
        displayName: created.profile.display_name,
        verified: false,
        demoCode: created.demo_verification.code,
        demoLabel: created.demo_verification.label,
      };
      update(s);
      return s;
    },
    [update],
  );

  const verify = useCallback(
    async (code: string) => {
      if (!session) return;
      const res = await verifySession(session.token, code);
      update({ ...session, verified: res.verified });
    },
    [session, update],
  );

  const end = useCallback(() => {
    update(null);
    setError(null);
  }, [update]);

  return { session, restoring, error, start, verify, end, refresh };
}
