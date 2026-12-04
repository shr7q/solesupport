"use client";

import { useCallback, useRef } from "react";
import { ApiError, cancelTurn, openChatStream } from "@/lib/api";
import type { ChatAction } from "@/lib/chat";
import { parseEnvelope } from "@/lib/events";
import { readSse } from "@/lib/sse";

/**
 * Sends one chat turn over POST + SSE and feeds every event envelope to the chat reducer.
 * Stop aborts the stream and asks the server to cancel the turn (committed actions are kept).
 */
export function useChatStream(
  token: string | null,
  dispatch: React.Dispatch<ChatAction>,
  onDisconnected: () => void,
) {
  const abort = useRef<AbortController | null>(null);

  const send = useCallback(
    async (text: string, simulateFailures: string[] = []) => {
      if (!token) return;
      abort.current?.abort();
      const ctrl = new AbortController();
      abort.current = ctrl;
      dispatch({ kind: "user", id: `user-${Date.now()}`, text });
      let completed = false;
      try {
        const res = await openChatStream(token, text, simulateFailures, ctrl.signal);
        for await (const msg of readSse(res.body!)) {
          if (msg.event === "error") {
            const err = JSON.parse(msg.data) as { message?: string };
            dispatch({ kind: "local_error", message: err.message ?? "Something went wrong." });
            continue;
          }
          const ev = parseEnvelope(msg.data);
          if (!ev) continue;
          dispatch({ kind: "event", event: ev });
          if (ev.type === "turn.completed") completed = true;
        }
        if (!completed) dispatch({ kind: "stream_closed" });
      } catch (e) {
        if (ctrl.signal.aborted) {
          dispatch({ kind: "stream_closed" });
        } else if (e instanceof ApiError) {
          dispatch({ kind: "local_error", message: e.body.message });
        } else {
          // Network drop mid-turn: the server finishes the turn; reload state from it.
          dispatch({ kind: "stream_closed" });
        }
      } finally {
        if (abort.current === ctrl) abort.current = null;
        // If the stream ended without turn.completed, reload the authoritative state.
        if (!completed) setTimeout(onDisconnected, 1500);
      }
    },
    [token, dispatch, onDisconnected],
  );

  const stop = useCallback(async () => {
    if (token) await cancelTurn(token).catch(() => undefined);
    abort.current?.abort();
  }, [token]);

  return { send, stop };
}
