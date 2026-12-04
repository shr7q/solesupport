"use client";

import { useState } from "react";
import { Lock, Spinner } from "@/components/ui/icons";
import { ApiError } from "@/lib/api";

/**
 * Demo identity check. The code is shown on screen because this is a simulation; it is typed
 * into this dialog only, never into chat or voice, and is never sent to the model.
 */
export function VerificationDialog({
  name,
  code,
  label,
  onVerify,
  onSkip,
}: {
  name: string;
  code?: string;
  label?: string;
  onVerify: (code: string) => Promise<void>;
  onSkip: () => void;
}) {
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await onVerify(value.trim());
    } catch (err) {
      setError(err instanceof ApiError ? err.body.message : "Verification failed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section aria-labelledby="verify-title" className="glass animate-fade-up rounded-2xl p-5">
      <div className="flex items-start gap-3">
        <span className="inline-flex size-10 shrink-0 items-center justify-center rounded-xl bg-accent/10 text-accent">
          <Lock size={18} />
        </span>
        <div className="min-w-0 flex-1">
          <h2 id="verify-title" className="text-base font-semibold">
            Verify it&apos;s you, {name.split(" ")[0]}
          </h2>
          <p className="mt-0.5 text-sm text-muted">
            Policy questions work without verifying. Orders, membership details and returns need it.
          </p>
        </div>
      </div>

      <div className="mt-4 grid gap-4 sm:grid-cols-[auto_1fr] sm:items-end">
        {code && (
          <div className="rounded-xl border border-dashed border-accent/50 bg-accent/5 px-4 py-3">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-accent">Demo verification code</p>
            <p className="mt-1.5 flex gap-1.5" aria-label={`Code ${code.split("").join(" ")}`}>
              {code.split("").map((d, i) => (
                <span
                  key={i}
                  className="inline-flex h-9 w-7 items-center justify-center rounded-lg bg-surface font-mono text-lg font-semibold shadow-sm ring-1 ring-line"
                >
                  {d}
                </span>
              ))}
            </p>
            {label && <p className="mt-1.5 text-[11px] text-muted">{label}</p>}
          </div>
        )}
        <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
          <label className="flex flex-col text-sm">
            <span className="mb-1 text-xs font-medium text-muted">Enter the code</span>
            <input
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={12}
              value={value}
              onChange={(e) => setValue(e.target.value)}
              placeholder="••••••"
              className="h-11 w-44 rounded-xl border border-line bg-surface px-3 font-mono text-lg tracking-[0.3em] outline-none transition focus:border-accent focus:ring-4 focus:ring-accent/15"
            />
          </label>
          <button
            type="submit"
            disabled={busy || value.trim().length < 4}
            className="btn-primary inline-flex h-11 items-center gap-2 rounded-xl px-5 text-sm font-medium"
          >
            {busy && <Spinner />}
            {busy ? "Checking…" : "Verify"}
          </button>
          <button type="button" onClick={onSkip} className="h-11 rounded-xl px-3 text-sm text-muted hover:bg-subtle">
            Not now
          </button>
        </form>
      </div>
      {error && (
        <p role="alert" className="mt-3 rounded-lg bg-danger/10 px-3 py-2 text-sm text-danger">
          {error}
        </p>
      )}
    </section>
  );
}
