"use client";

import { useState } from "react";
import { Send, StopSquare } from "@/components/ui/icons";
import { SUGGESTIONS } from "./MessageList";

export function Composer({
  busy,
  disabled,
  showSuggestions = true,
  onSend,
  onStop,
}: {
  busy: boolean;
  disabled: boolean;
  showSuggestions?: boolean;
  onSend: (text: string) => void;
  onStop: () => void;
}) {
  const [text, setText] = useState("");
  const send = (value: string) => {
    const v = value.trim();
    if (!v || busy || disabled) return;
    onSend(v);
    setText("");
  };

  return (
    <div className="space-y-2.5">
      {showSuggestions && (
        <div className="scroll-soft -mx-1 flex gap-1.5 overflow-x-auto px-1 pb-0.5" aria-label="Suggested questions">
          {SUGGESTIONS.map(({ text: q }) => (
            <button
              key={q}
              type="button"
              disabled={busy || disabled}
              onClick={() => send(q)}
              className="shrink-0 rounded-full border border-line bg-surface px-3 py-1 text-xs text-muted transition hover:border-accent/40 hover:text-accent disabled:opacity-50"
            >
              {q}
            </button>
          ))}
        </div>
      )}
      <form
        className="flex items-end gap-2 rounded-2xl border border-line bg-surface p-1.5 pl-3.5 shadow-sm transition focus-within:border-accent/60 focus-within:ring-4 focus-within:ring-accent/10"
        onSubmit={(e) => {
          e.preventDefault();
          send(text);
        }}
      >
        <label className="sr-only" htmlFor="composer">
          Message
        </label>
        <textarea
          id="composer"
          rows={1}
          maxLength={2000}
          value={text}
          disabled={disabled}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              send(text);
            }
          }}
          placeholder={disabled ? "Pick a demo customer to start" : "Ask about an order, a return or a policy…"}
          className="max-h-40 min-h-10 flex-1 resize-none bg-transparent py-2 text-sm outline-none focus-visible:outline-none [field-sizing:content] placeholder:text-muted/70 disabled:opacity-60"
        />
        {busy ? (
          <button
            type="button"
            onClick={onStop}
            aria-label="Stop"
            className="btn-ghost inline-flex size-10 shrink-0 items-center justify-center rounded-xl"
          >
            <StopSquare size={16} />
          </button>
        ) : (
          <button
            type="submit"
            aria-label="Send"
            disabled={disabled || !text.trim()}
            className="btn-primary inline-flex size-10 shrink-0 items-center justify-center rounded-xl"
          >
            <Send size={18} strokeWidth={2.2} />
          </button>
        )}
      </form>
      <p className="px-1 text-[11px] text-muted/80">Enter to send · Shift+Enter for a new line · Demo with synthetic data</p>
    </div>
  );
}
