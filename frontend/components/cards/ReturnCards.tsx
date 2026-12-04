"use client";

import { useState } from "react";
import { Check, ReturnArrow, Spinner } from "@/components/ui/icons";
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
    <section aria-label="Return quote" className="animate-fade-up rounded-2xl bg-linear-to-br from-accent/60 to-accent2/60 p-px shadow-[0_16px_40px_-20px_var(--accent)]">
      <div className="rounded-[15px] bg-surface p-4 sm:p-5">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <span className="inline-flex size-10 shrink-0 items-center justify-center rounded-xl bg-accent/10 text-accent">
              <ReturnArrow size={18} />
            </span>
            <div>
              <p className="text-[11px] font-semibold uppercase tracking-wider text-accent">Waiting for your confirmation</p>
              <p className="mt-0.5 text-sm font-semibold">
                {action.product} <span className="font-normal text-muted">· size {action.size} · {action.order_number}</span>
              </p>
            </div>
          </div>
          <p className="text-right">
            <span className="block text-2xl font-semibold tracking-tight tabular-nums">{money(action.expected_refund_cents)}</span>
            <span className="text-[11px] text-muted">{action.includes_tax ? "refund incl. tax" : "refund, no tax charged"}</span>
          </p>
        </div>
        <dl className="mt-4 grid grid-cols-2 gap-2 text-sm sm:grid-cols-4">
          <Fact label="Return shipping" value={action.return_fee_cents ? money(action.return_fee_cents) : "Free"} />
          <Fact label="Last eligible day" value={action.deadline ?? "-"} />
          <Fact label="Refund timing" value={`${lo}-${hi} business days`} />
          <Fact label="Rules applied" value={`${action.effective_tier} · v${action.policy_version}`} capitalize />
        </dl>
        <p className="mt-3 text-xs text-muted">
          Simulated return. Nothing is refunded until the shoes are inspected. Quote valid until{" "}
          {new Date(action.expires_at).toLocaleTimeString()}.
        </p>
        <div className="mt-4 flex flex-wrap gap-2">
          <button
            type="button"
            disabled={busy !== null}
            onClick={() => run("confirm", onConfirm)}
            className="btn-primary inline-flex items-center gap-2 rounded-xl px-5 py-2.5 text-sm font-medium"
          >
            {busy === "confirm" ? <Spinner /> : <Check strokeWidth={2.4} />}
            {busy === "confirm" ? "Starting…" : "Confirm return"}
          </button>
          <button
            type="button"
            disabled={busy !== null}
            onClick={() => run("cancel", onCancel)}
            className="btn-ghost rounded-xl px-4 py-2.5 text-sm"
          >
            Cancel
          </button>
        </div>
        {error && (
          <p role="alert" className="mt-3 rounded-lg bg-danger/10 px-3 py-2 text-sm text-danger">
            {error}
          </p>
        )}
      </div>
    </section>
  );
}

function Fact({ label, value, capitalize }: { label: string; value: string; capitalize?: boolean }) {
  return (
    <div className="rounded-xl bg-subtle px-3 py-2">
      <dt className="text-[11px] text-muted">{label}</dt>
      <dd className={`mt-0.5 text-sm font-medium ${capitalize ? "capitalize" : ""}`}>{value}</dd>
    </div>
  );
}

export function ActionReceipt({ receipt }: { receipt: Receipt }) {
  const [lo, hi] = receipt.refund_business_days;
  return (
    <section aria-label="Return receipt" className="animate-fade-up rounded-2xl border border-success/30 bg-success/5 p-4">
      <div className="flex items-start gap-3">
        <span className="inline-flex size-9 shrink-0 items-center justify-center rounded-full bg-success text-white">
          <Check size={18} strokeWidth={2.6} />
        </span>
        <div className="min-w-0">
          <p className="text-sm font-semibold">Return started <span className="font-normal text-muted">(simulated)</span></p>
          <p className="mt-0.5 text-sm">
            {receipt.product} · order {receipt.order_number}
          </p>
          <p className="mt-1 text-sm text-muted">
            Expected refund <span className="font-medium text-ink">{money(receipt.expected_refund_cents)}</span>
            {receipt.includes_tax ? " incl. tax" : ""}, about {lo}-{hi} business days after inspection.
          </p>
          <p className="mt-2 flex flex-wrap gap-1.5 text-[11px]">
            <span className="rounded-full bg-surface px-2 py-0.5 font-mono ring-1 ring-line">{receipt.return_id}</span>
            <span className="rounded-full bg-surface px-2 py-0.5 ring-1 ring-line">return {receipt.return_status.replaceAll("_", " ")}</span>
            <span className="rounded-full bg-surface px-2 py-0.5 ring-1 ring-line">refund {receipt.refund_status.replaceAll("_", " ")}</span>
          </p>
        </div>
      </div>
    </section>
  );
}
