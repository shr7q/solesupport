"use client";

import { useState } from "react";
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
    <section aria-labelledby="verify-title" className="rounded-2xl border border-line bg-surface p-5 shadow-sm">
      <h2 id="verify-title" className="text-lg font-semibold">
        Verify you are {name}
      </h2>
      <p className="mt-1 text-sm text-muted">
        Policy questions work without verifying. Orders, membership details and returns need it.
      </p>
      {code && (
        <div className="mt-4 rounded-xl border border-dashed border-accent/60 bg-subtle p-3">
          <p className="text-xs font-semibold uppercase tracking-wide text-accent">Demo verification code</p>
          <p className="mt-1 font-mono text-2xl tracking-[0.3em]" aria-label={`Code ${code.split("").join(" ")}`}>
            {code}
          </p>
          {label && <p className="mt-1 text-xs text-muted">{label}</p>}
        </div>
      )}
      <form onSubmit={submit} className="mt-4 flex flex-wrap items-end gap-2">
        <label className="flex flex-col text-sm">
          <span className="mb-1 text-muted">Enter the code</span>
          <input
            inputMode="numeric"
            autoComplete="one-time-code"
            maxLength={12}
            value={value}
            onChange={(e) => setValue(e.target.value)}
            className="w-40 rounded-lg border border-line bg-paper px-3 py-2 font-mono tracking-widest"
          />
        </label>
        <button
          type="submit"
          disabled={busy || value.trim().length < 4}
          className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white disabled:opacity-60"
        >
          {busy ? "Checking…" : "Verify"}
        </button>
        <button type="button" onClick={onSkip} className="rounded-lg px-3 py-2 text-sm text-muted hover:bg-subtle">
          Not now
        </button>
      </form>
      {error && (
        <p role="alert" className="mt-2 text-sm text-danger">
          {error}
        </p>
      )}
    </section>
  );
}
