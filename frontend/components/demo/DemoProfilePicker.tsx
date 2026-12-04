"use client";

import { useEffect, useState } from "react";
import { listProfiles, type DemoProfile } from "@/lib/api";

const TIER_STYLE: Record<DemoProfile["subscription_tier"], string> = {
  standard: "bg-subtle text-ink",
  gold: "bg-amber-100 text-amber-900 dark:bg-amber-900/40 dark:text-amber-200",
  elite: "bg-indigo-100 text-indigo-900 dark:bg-indigo-900/40 dark:text-indigo-200",
};

export function DemoProfilePicker({
  onPick,
  busy,
  error,
}: {
  onPick: (demoKey: string) => void;
  busy: boolean;
  error?: string | null;
}) {
  const [profiles, setProfiles] = useState<DemoProfile[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    listProfiles()
      .then((r) => setProfiles(r.profiles))
      .catch(() => setLoadError("Couldn't load demo profiles. Is the API running?"));
  }, []);

  return (
    <section aria-labelledby="pick-title" className="rounded-2xl border border-line bg-surface p-5 shadow-sm">
      <h2 id="pick-title" className="text-lg font-semibold">
        Choose a demo customer
      </h2>
      <p className="mt-1 text-sm text-muted">
        Every customer, order and membership here is made up. Each profile is set up for a
        different support scenario.
      </p>
      {(error || loadError) && (
        <p role="alert" className="mt-3 text-sm text-danger">
          {error ?? loadError}
        </p>
      )}
      {!profiles && !loadError && <p className="mt-4 text-sm text-muted">Loading profiles…</p>}
      {profiles && (
        <ul className="mt-4 grid gap-2 sm:grid-cols-2">
          {profiles.map((p) => (
            <li key={p.demo_key}>
              <button
                type="button"
                disabled={busy}
                onClick={() => onPick(p.demo_key)}
                className="flex w-full items-center justify-between gap-3 rounded-xl border border-line px-3 py-2.5 text-left hover:bg-subtle focus-visible:outline-2 focus-visible:outline-accent disabled:opacity-60"
              >
                <span>
                  <span className="block text-sm font-medium">{p.display_name}</span>
                  <span className="block text-xs text-muted">{p.demo_key}</span>
                </span>
                <span className="flex flex-col items-end gap-1">
                  <span className={`rounded-full px-2 py-0.5 text-xs font-medium capitalize ${TIER_STYLE[p.subscription_tier]}`}>
                    {p.subscription_tier}
                  </span>
                  {p.contract_status && p.contract_status !== "active" && (
                    <span className="text-xs text-danger">agreement {p.contract_status}</span>
                  )}
                  {p.subscription_tier !== "standard" && !p.contract_status && (
                    <span className="text-xs text-danger">no agreement</span>
                  )}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
