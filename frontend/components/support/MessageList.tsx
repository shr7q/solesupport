"use client";

import { useEffect, useRef } from "react";
import type { Citation } from "@/lib/api";
import type { ChatMessage } from "@/lib/chat";
import { RichText } from "./RichText";
import { ToolTimeline } from "./ToolTimeline";

export function MessageList({
  messages,
  onCitation,
}: {
  messages: ChatMessage[];
  onCitation: (c: Citation) => void;
}) {
  const end = useRef<HTMLDivElement>(null);
  const last = messages[messages.length - 1];
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [messages.length, last?.text, last?.steps.length]);

  if (!messages.length) {
    return (
      <p className="px-1 py-6 text-center text-sm text-muted">
        Ask about returns, shipping, your membership or an order.
      </p>
    );
  }

  return (
    <ol className="space-y-4" aria-label="Conversation">
      {messages.map((m) => (
        <li key={m.id} className={m.role === "user" ? "flex justify-end" : "flex justify-start"}>
          {m.role === "user" ? (
            <p className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-ink px-3.5 py-2 text-sm text-paper">
              {m.text}
            </p>
          ) : (
            <AssistantMessage m={m} onCitation={onCitation} />
          )}
        </li>
      ))}
      <div ref={end} />
    </ol>
  );
}

function AssistantMessage({ m, onCitation }: { m: ChatMessage; onCitation: (c: Citation) => void }) {
  const waiting = m.status === "streaming" && !m.text;
  return (
    <div className="max-w-[90%]" aria-live={m.status === "streaming" ? "polite" : undefined} aria-busy={m.status === "streaming"}>
      <ToolTimeline steps={m.steps} />
      {m.notices.map((n, i) => (
        <p key={i} className="mb-1 text-xs text-amber-700 dark:text-amber-300">
          {n}
        </p>
      ))}
      <div
        className={`rounded-2xl rounded-bl-md px-3.5 py-2 text-sm ${
          m.status === "error" ? "border border-danger/40 text-danger" : "bg-subtle"
        }`}
      >
        {waiting ? <span className="text-muted">Working on it…</span> : <RichText text={m.text} />}
        {m.status === "streaming" && m.text && <span className="ml-0.5 animate-pulse">▍</span>}
        {m.status === "interrupted" && <span className="ml-2 text-xs text-muted">(stopped)</span>}
      </div>
      {(m.citations.length > 0 || m.modality === "voice" || (m.status === "final" && m.streamMode)) && (
        <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
          {m.citations.map((c) => (
            <button
              key={c.evidence_id}
              type="button"
              onClick={() => onCitation(c)}
              className="rounded-full border border-line px-2 py-0.5 text-xs hover:bg-subtle"
              title={`${c.title}: ${c.section}`}
            >
              {c.document_id} · {c.section}
            </button>
          ))}
          {m.modality === "voice" && <span className="text-xs text-muted">voice</span>}
          {m.status === "final" && m.streamMode && (
            <span
              className="text-xs text-muted"
              title={
                m.streamMode === "verified"
                  ? "Checked against policy and account data before it was sent"
                  : "Streamed token by token (no policy or account claims)"
              }
            >
              {m.streamMode === "verified" ? "verified" : "streamed"}
            </span>
          )}
        </div>
      )}
    </div>
  );
}
