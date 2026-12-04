"use client";

import { useEffect, useState } from "react";
import { ArrowRight, Mic, ShieldCheck, Sparkle, Spinner } from "@/components/ui/icons";
import { listProfiles, type DemoProfile } from "@/lib/api";
import { Avatar, SCENARIO, TIER_BADGE } from "./profileMeta";

const FEATURES = [
  {
    icon: Sparkle,
    title: "Grounded answers",
    text: "Every policy claim is cited and checked before it reaches you.",
  },
  {
    icon: Mic,
    title: "Voice with interruptions",
    text: "Talk naturally and cut in at any time, in the same session as chat.",
  },
  {
    icon: ShieldCheck,
    title: "Actions you confirm",
    text: "Returns are quoted first and only start when you press confirm.",
  },
];

export function DemoProfilePicker({
  onPick,
  busy,
  error,
}: {
  onPick: (profile: DemoProfile) => void;
  busy: boolean;
  error?: string | null;
}) {
  const [profiles, setProfiles] = useState<DemoProfile[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [choosing, setChoosing] = useState<string | null>(null);

  useEffect(() => {
    listProfiles()
      .then((r) => setProfiles(r.profiles))
      .catch(() => setLoadError("Couldn't load demo customers. Is the API running?"));
  }, []);

  return (
    <div className="animate-fade-up space-y-10 py-4 sm:py-8">
      <section className="mx-auto max-w-3xl text-center">
        <p className="inline-flex items-center gap-2 rounded-full border border-line bg-surface/70 px-3 py-1 text-xs font-medium text-muted backdrop-blur">
          <span className="size-1.5 rounded-full bg-success" />
          AI customer support for SoleStreet
        </p>
        <h1 className="mt-5 text-4xl font-semibold tracking-tight text-balance sm:text-5xl">
          Answers grounded in policy. <span className="text-gradient">Actions you confirm.</span>
        </h1>
        <p className="mx-auto mt-4 max-w-2xl text-base text-pretty text-muted sm:text-lg">
          A support agent that checks your order, membership and the actual policy text before it
          replies, by chat or by voice.
        </p>
      </section>

      <ul className="grid gap-3 sm:grid-cols-3">
        {FEATURES.map(({ icon: Icon, title, text }) => (
          <li key={title} className="glass rounded-2xl p-4">
            <span className="inline-flex size-9 items-center justify-center rounded-xl bg-accent/10 text-accent">
              <Icon size={18} />
            </span>
            <p className="mt-3 text-sm font-semibold">{title}</p>
            <p className="mt-1 text-sm text-muted">{text}</p>
          </li>
        ))}
      </ul>

      <section aria-labelledby="pick-title" className="glass rounded-3xl p-5 sm:p-7">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 id="pick-title" className="text-xl font-semibold tracking-tight">
              Choose a demo customer
            </h2>
            <p className="mt-1 text-sm text-muted">
              Each profile is set up for a different support scenario. All customers, orders and
              memberships are synthetic.
            </p>
          </div>
          <span className="rounded-full bg-subtle px-3 py-1 text-xs text-muted">
            {profiles ? `${profiles.length} profiles` : "Loading…"}
          </span>
        </div>

        {(error || loadError) && (
          <p role="alert" className="mt-4 rounded-xl bg-danger/10 px-3 py-2 text-sm text-danger">
            {error ?? loadError}
          </p>
        )}

        {!profiles && !loadError && (
          <ul className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-3" aria-hidden>
            {Array.from({ length: 6 }, (_, i) => (
              <li key={i} className="h-[88px] animate-pulse rounded-2xl bg-subtle" />
            ))}
          </ul>
        )}

        {profiles && (
          <ul className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {profiles.map((p) => {
              const warn =
                p.contract_status && p.contract_status !== "active"
                  ? `Agreement ${p.contract_status}`
                  : p.subscription_tier !== "standard" && !p.contract_status
                    ? "No agreement"
                    : null;
              return (
                <li key={p.demo_key}>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => {
                      setChoosing(p.demo_key);
                      onPick(p);
                    }}
                    className="group flex w-full items-center gap-3 rounded-2xl border border-line bg-surface p-3.5 text-left transition hover:-translate-y-0.5 hover:border-accent/40 hover:shadow-[var(--shadow)] disabled:opacity-60 disabled:hover:translate-y-0"
                  >
                    <Avatar name={p.display_name} tier={p.subscription_tier} size={42} />
                    <span className="min-w-0 flex-1">
                      <span className="flex items-center gap-2">
                        <span className="truncate text-sm font-semibold">{p.display_name}</span>
                        <span className={`rounded-full px-2 py-0.5 text-[11px] font-medium capitalize ${TIER_BADGE[p.subscription_tier]}`}>
                          {p.subscription_tier}
                        </span>
                      </span>
                      <span className="mt-0.5 block truncate text-xs text-muted">
                        {SCENARIO[p.demo_key] ?? p.demo_key}
                      </span>
                      {warn && <span className="mt-0.5 block text-[11px] font-medium text-warn">{warn}</span>}
                    </span>
                    {busy && choosing === p.demo_key ? (
                      <Spinner className="text-accent" />
                    ) : (
                      <ArrowRight className="text-muted transition group-hover:translate-x-0.5 group-hover:text-accent" />
                    )}
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
