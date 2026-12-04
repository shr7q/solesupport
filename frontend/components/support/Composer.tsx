"use client";

import { useState } from "react";

const QUICK = [
  "What is the return period for running shoes?",
  "Where is my latest order?",
  "I want to return the shoes from my latest order.",
  "What does my membership cover?",
];

export function Composer({
  busy,
  disabled,
  onSend,
  onStop,
}: {
  busy: boolean;
  disabled: boolean;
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
    <div className="space-y-2">
      <div className="flex flex-wrap gap-1.5" aria-label="Suggested questions">
        {QUICK.map((q) => (
          <button
            key={q}
            type="button"
            disabled={busy || disabled}
            onClick={() => send(q)}
            className="rounded-full border border-line px-2.5 py-1 text-xs text-muted hover:bg-subtle disabled:opacity-50"
          >
            {q}
          </button>
        ))}
      </div>
      <form
        className="flex items-end gap-2"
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
          rows={2}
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
          placeholder={disabled ? "Pick a demo customer to start" : "Type a message…"}
          className="min-h-11 flex-1 resize-none rounded-xl border border-line bg-paper px-3 py-2 text-sm disabled:opacity-60"
        />
        {busy ? (
          <button type="button" onClick={onStop} className="rounded-xl border border-line px-4 py-2.5 text-sm font-medium hover:bg-subtle">
            Stop
          </button>
        ) : (
          <button
            type="submit"
            disabled={disabled || !text.trim()}
            className="rounded-xl bg-accent px-4 py-2.5 text-sm font-medium text-white disabled:opacity-50"
          >
            Send
          </button>
        )}
      </form>
    </div>
  );
}
