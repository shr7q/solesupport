"use client";

import { useEffect, useRef } from "react";
import { Doc, Logo, Mic, Package, ReturnArrow, ShieldCheck, Star, Truck } from "@/components/ui/icons";
import type { Citation } from "@/lib/api";
import type { ChatMessage } from "@/lib/chat";
import { RichText } from "./RichText";
import { ToolTimeline } from "./ToolTimeline";

export const SUGGESTIONS = [
  { icon: ReturnArrow, text: "What is the return period for running shoes?" },
  { icon: Truck, text: "Where is my latest order?" },
  { icon: Package, text: "I want to return the shoes from my latest order." },
  { icon: Star, text: "What does my membership cover?" },
];

export function MessageList({
  messages,
  onCitation,
  onSuggest,
  canSuggest = true,
  name,
}: {
  messages: ChatMessage[];
  onCitation: (c: Citation) => void;
  onSuggest?: (text: string) => void;
  canSuggest?: boolean;
  name?: string;
}) {
  const end = useRef<HTMLDivElement>(null);
  const last = messages[messages.length - 1];
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [messages.length, last?.text, last?.steps.length]);

  if (!messages.length) {
    return (
      <div className="flex h-full flex-col items-center justify-center px-2 py-8 text-center">
        <Logo size={48} />
        <h2 className="mt-4 text-lg font-semibold tracking-tight">
          Hi{name ? ` ${name.split(" ")[0]}` : ""}, how can we help today?
        </h2>
        <p className="mt-1 max-w-sm text-sm text-muted">
          Ask about returns, shipping, your membership or an order. Pick a suggestion to start.
        </p>
        <ul className="mt-6 grid w-full max-w-xl gap-2 sm:grid-cols-2">
          {SUGGESTIONS.map(({ icon: Icon, text }) => (
            <li key={text}>
              <button
                type="button"
                disabled={!canSuggest}
                onClick={() => onSuggest?.(text)}
                className="group flex h-full w-full items-start gap-3 rounded-xl border border-line bg-surface p-3 text-left text-sm transition hover:border-accent/40 hover:bg-accent/5 disabled:opacity-50"
              >
                <span className="mt-0.5 text-muted transition group-hover:text-accent">
                  <Icon size={16} />
                </span>
                {text}
              </button>
            </li>
          ))}
        </ul>
      </div>
    );
  }

  return (
    <ol className="space-y-5" aria-label="Conversation">
      {messages.map((m) => (
        <li key={m.id} className={`animate-fade-up ${m.role === "user" ? "flex justify-end" : "flex justify-start gap-2.5"}`}>
          {m.role === "user" ? (
            <div className="flex max-w-[85%] flex-col items-end gap-1">
              <p className="whitespace-pre-wrap rounded-2xl rounded-br-md bg-linear-to-br from-accent to-accent2 px-4 py-2.5 text-sm text-on-accent shadow-[0_8px_20px_-12px_var(--accent)]">
                {m.text}
              </p>
              {m.modality === "voice" && (
                <span className="inline-flex items-center gap-1 text-[11px] text-muted">
                  <Mic size={11} /> spoken
                </span>
              )}
            </div>
          ) : (
            <>
              <span className="mt-0.5 hidden sm:block">
                <Logo size={28} />
              </span>
              <AssistantMessage m={m} onCitation={onCitation} />
            </>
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
    <div className="min-w-0 max-w-[88%]" aria-live={m.status === "streaming" ? "polite" : undefined} aria-busy={m.status === "streaming"}>
      <ToolTimeline steps={m.steps} />
      {m.notices.map((n, i) => (
        <p key={i} className="mb-1.5 rounded-lg bg-warn/10 px-2.5 py-1 text-xs text-warn">
          {n}
        </p>
      ))}
      <div
        className={`rounded-2xl rounded-tl-md px-4 py-2.5 text-sm leading-relaxed ${
          m.status === "error"
            ? "border border-danger/30 bg-danger/5 text-danger"
            : "border border-line bg-surface shadow-[0_1px_2px_rgba(16,24,40,0.04)]"
        }`}
      >
        {waiting ? (
          <span className="inline-flex items-center gap-1 py-1" aria-label="Working on it">
            {[0, 150, 300].map((d) => (
              <span key={d} className="size-1.5 animate-bounce rounded-full bg-muted/60" style={{ animationDelay: `${d}ms` }} />
            ))}
          </span>
        ) : (
          <RichText text={m.text} />
        )}
        {m.status === "streaming" && m.text && <span className="ml-0.5 animate-pulse text-accent">▍</span>}
        {m.status === "interrupted" && <span className="ml-2 text-xs text-muted">(stopped)</span>}
      </div>
      {(m.citations.length > 0 || m.modality === "voice" || (m.status === "final" && m.streamMode)) && (
        <div className="mt-2 flex flex-wrap items-center gap-1.5">
          {m.status === "final" && m.streamMode === "verified" && (
            <span
              className="inline-flex items-center gap-1 rounded-full bg-success/10 px-2 py-0.5 text-[11px] font-medium text-success"
              title="Checked against policy and account data before it was sent"
            >
              <ShieldCheck size={12} /> Verified
            </span>
          )}
          {m.status === "final" && m.streamMode && m.streamMode !== "verified" && (
            <span className="rounded-full bg-subtle px-2 py-0.5 text-[11px] text-muted" title="Streamed token by token (no policy or account claims)">
              streamed
            </span>
          )}
          {m.citations.map((c) => (
            <button
              key={c.evidence_id}
              type="button"
              onClick={() => onCitation(c)}
              className="inline-flex items-center gap-1 rounded-full border border-line bg-surface px-2 py-0.5 text-[11px] text-muted transition hover:border-accent/40 hover:text-accent"
              title={`${c.title}: ${c.section}`}
            >
              <Doc size={12} />
              {c.document_id} · {c.section}
            </button>
          ))}
          {m.modality === "voice" && (
            <span className="inline-flex items-center gap-1 text-[11px] text-muted">
              <Mic size={11} /> voice
            </span>
          )}
        </div>
      )}
    </div>
  );
}
