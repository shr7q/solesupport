"use client";

import { useState } from "react";
import { money, type PendingAction, type Receipt } from "@/lib/api";

export function ReturnQuote({
  action,
  onConfirm,
  onCancel,
}: {
  action: PendingAction;
  onConfirm: () => Promise<void>;
  onCancel: () => Promise<void>;
}) {
  const [busy, setBusy] = useState<"confirm" | "cancel" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const run = async (kind: "confirm" | "cancel", fn: () => Promise<void>) => {
    setBusy(kind);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : "That didn't work.");
    } finally {
      setBusy(null);
    }
  };
  const [lo, hi] = action.refund_business_days;
  return (
    <section aria-label="Return quote" className="rounded-xl border border-accent/50 bg-surface p-4">
      <p className="text-xs font-semibold uppercase tracking-wide text-accent">Return waiting for your confirmation</p>
      <p className="mt-1 text-sm font-medium">
        {action.product} (size {action.size}) · order {action.order_number}
      </p>
      <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="text-muted">Expected refund</dt>
        <dd className="font-medium">
          {money(action.expected_refund_cents)}{" "}
          <span className="text-xs font-normal text-muted">
            {action.includes_tax ? "incl. tax" : "no tax charged"}
          </span>
        </dd>
        <dt className="text-muted">Return shipping</dt>
        <dd>{action.return_fee_cents ? money(action.return_fee_cents) : "Free"}</dd>
        {action.deadline && (
          <>
            <dt className="text-muted">Last eligible day</dt>
            <dd>{action.deadline}</dd>
          </>
        )}
        <dt className="text-muted">Refund timing</dt>
        <dd>
          {lo}-{hi} business days after inspection
        </dd>
        <dt className="text-muted">Rules applied</dt>
        <dd className="capitalize">
          {action.effective_tier} · policy v{action.policy_version}
        </dd>
      </dl>
      <p className="mt-2 text-xs text-muted">
        Simulated return. Nothing is refunded until the shoes are inspected. Quote valid until{" "}
        {new Date(action.expires_at).toLocaleTimeString()}.
      </p>
      <div className="mt-3 flex gap-2">
        <button
          type="button"
          disabled={busy !== null}
          onClick={() => run("confirm", onConfirm)}
          className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white disabled:opacity-60"
        >
          {busy === "confirm" ? "Starting…" : "Confirm return"}
        </button>
        <button
          type="button"
          disabled={busy !== null}
          onClick={() => run("cancel", onCancel)}
          className="rounded-lg border border-line px-4 py-2 text-sm hover:bg-subtle disabled:opacity-60"
        >
          Cancel
        </button>
      </div>
      {error && (
        <p role="alert" className="mt-2 text-sm text-danger">
          {error}
        </p>
      )}
    </section>
  );
}

export function ActionReceipt({ receipt }: { receipt: Receipt }) {
  const [lo, hi] = receipt.refund_business_days;
  return (
    <section aria-label="Return receipt" className="rounded-xl border border-line bg-surface p-4">
      <p className="text-xs font-semibold uppercase tracking-wide text-muted">Return started (simulated)</p>
      <p className="mt-1 text-sm font-medium">
        {receipt.return_id} · {receipt.product} · order {receipt.order_number}
      </p>
      <p className="mt-1 text-sm">
        Expected refund {money(receipt.expected_refund_cents)}
        {receipt.includes_tax ? " incl. tax" : ""}, about {lo}-{hi} business days after inspection.
      </p>
      <p className="mt-1 text-xs text-muted">
        Status: {receipt.return_status.replaceAll("_", " ")} · refund {receipt.refund_status.replaceAll("_", " ")}
      </p>
    </section>
  );
}
