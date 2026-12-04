"use client";

import { useCallback, useReducer, useState } from "react";
import { ActionReceipt, ReturnQuote } from "@/components/cards/ReturnCards";
import { DemoProfilePicker } from "@/components/demo/DemoProfilePicker";
import { Avatar, SCENARIO, TIER_BADGE } from "@/components/demo/profileMeta";
import { VerificationDialog } from "@/components/demo/VerificationDialog";
import { Inspector } from "@/components/inspector/Inspector";
import { Activity, Alert, Logo, ShieldCheck, Spinner, SwitchUser } from "@/components/ui/icons";
import { Composer } from "@/components/support/Composer";
import { MessageList } from "@/components/support/MessageList";
import { PolicyPreviewDialog } from "@/components/support/PolicyPreviewDialog";
import { VoicePanel } from "@/components/voice/VoicePanel";
import { useChatStream } from "@/hooks/useChatStream";
import { useSupportSession } from "@/hooks/useSupportSession";
import {
  ApiError,
  cancelAction,
  confirmAction,
  type Citation,
  type DemoProfile,
  type RecordedTurn,
  type SessionSnapshot,
} from "@/lib/api";
import { chatReducer, initialChat } from "@/lib/chat";

export function SupportApp() {
  const [chat, dispatch] = useReducer(chatReducer, initialChat);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [citation, setCitation] = useState<Citation | null>(null);
  const [failures, setFailures] = useState<string[]>([]);
  const [starting, setStarting] = useState(false);
  const [skippedVerify, setSkippedVerify] = useState(false);
  const [profile, setProfile] = useState<DemoProfile | null>(null);

  const onRestore = useCallback((snapshot: SessionSnapshot, turns: RecordedTurn[]) => {
    dispatch({ kind: "restore", snapshot, turns });
  }, []);
  const { session, restoring, error, start, verify, end, refresh } = useSupportSession(onRestore);
  const resync = useCallback(() => {
    if (session) void refresh(session).catch(() => undefined);
  }, [session, refresh]);
  const { send, stop } = useChatStream(session?.token ?? null, dispatch, resync);

  const pick = async (p: DemoProfile) => {
    setStarting(true);
    try {
      dispatch({ kind: "reset" });
      setSkippedVerify(false);
      setProfile(p);
      await start(p.demo_key);
    } finally {
      setStarting(false);
    }
  };

  const describe = (e: unknown) => (e instanceof ApiError ? e.body.message : "Something went wrong.");
  const confirm = async () => {
    if (!session || !chat.pendingAction) return;
    try {
      const { receipt } = await confirmAction(session.token, chat.pendingAction.pending_action_id);
      dispatch({ kind: "receipt", receipt });
    } catch (e) {
      resync(); // a changed or expired quote is replaced server-side
      throw new Error(describe(e));
    }
    resync();
  };
  const cancel = async () => {
    if (!session || !chat.pendingAction) return;
    await cancelAction(session.token, chat.pendingAction.pending_action_id).catch((e) => {
      throw new Error(describe(e));
    });
    dispatch({ kind: "pending", action: null });
  };
  const switchCustomer = () => {
    end();
    dispatch({ kind: "reset" });
    setProfile(null);
  };
  // Logo: back to the landing page (ends the current demo session, like "Switch customer").
  const goHome = () => {
    setInspectorOpen(false);
    if (session) switchCustomer();
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  const showVerify = session && !session.verified && !skippedVerify;
  // Tier is only known when the profile was picked in this tab (not after a page reload).
  const tier = profile && session && profile.display_name === session.displayName ? profile.subscription_tier : undefined;

  return (
    <div className="flex min-h-dvh flex-col">
      <header
        className={`sticky top-0 z-30 border-b border-line/70 bg-paper/70 backdrop-blur-xl transition-[padding] duration-300 ${
          inspectorOpen ? "sm:pr-[480px]" : ""
        }`}
      >
        <div className="mx-auto flex h-[72px] w-full max-w-7xl items-center justify-between gap-3 px-4 sm:px-6">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={goHome}
              aria-label="SoleStreet home"
              title="Back to the home page"
              className="flex items-center gap-3 rounded-xl text-left transition hover:opacity-85"
            >
              <Logo size={42} />
              <span className="leading-tight">
                <span className="block text-xl font-semibold tracking-tight">SoleStreet</span>
                <span className="block text-xs text-muted">AI Support</span>
              </span>
            </button>
            <span className="ml-1 hidden rounded-full border border-line bg-surface/70 px-2.5 py-0.5 text-[11px] text-muted sm:inline">
              Demo · synthetic data
            </span>
          </div>
          <div className="flex items-center gap-2">
            {session && (
              <div className="hidden items-center gap-2 rounded-full border border-line bg-surface/80 py-1 pl-1 pr-3 md:flex">
                <Avatar name={session.displayName} tier={tier} size={26} />
                <span className="text-xs font-medium">{session.displayName}</span>
                {session.verified ? (
                  <span className="inline-flex items-center gap-1 text-[11px] font-medium text-success">
                    <ShieldCheck size={13} /> Verified
                  </span>
                ) : (
                  <span className="text-[11px] font-medium text-warn">Not verified</span>
                )}
              </div>
            )}
            <button
              type="button"
              aria-expanded={inspectorOpen}
              onClick={() => setInspectorOpen((o) => !o)}
              className={`inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-medium transition ${
                inspectorOpen ? "bg-ink text-paper" : "btn-ghost"
              }`}
            >
              <Activity size={14} />
              {inspectorOpen ? "Hide inspector" : "Inspector"}
            </button>
          </div>
        </div>
      </header>

      <div className={`flex-1 transition-[padding] duration-300 ${inspectorOpen ? "sm:pr-[480px]" : ""}`}>
        <div className="mx-auto w-full max-w-7xl px-4 py-6 sm:px-6">
          {restoring ? (
            <p className="flex items-center justify-center gap-2 py-24 text-sm text-muted">
              <Spinner /> Restoring your session…
            </p>
          ) : !session ? (
            <DemoProfilePicker onPick={pick} busy={starting} error={error} />
          ) : (
            <div className={`grid gap-5 ${inspectorOpen ? "" : "lg:grid-cols-[minmax(0,1fr)_340px]"}`}>
              <main className="flex min-w-0 flex-col gap-4">
                {showVerify && (
                  <VerificationDialog
                    name={session.displayName}
                    code={session.demoCode}
                    label={session.demoLabel}
                    onVerify={verify}
                    onSkip={() => setSkippedVerify(true)}
                  />
                )}

                <section aria-label="Chat" className="glass flex h-[calc(100dvh-9rem)] min-h-[540px] flex-col overflow-hidden rounded-3xl">
                  <div className="flex items-center justify-between gap-3 border-b border-line/80 px-5 py-3.5">
                    <div className="flex items-center gap-2.5">
                      <span className="relative">
                        <Logo size={32} />
                        <span className="absolute -bottom-0.5 -right-0.5 size-2.5 rounded-full bg-success ring-2 ring-surface" />
                      </span>
                      <div className="leading-tight">
                        <p className="text-sm font-semibold">SoleStreet Assistant</p>
                        <p className="text-xs text-muted">
                          {chat.busy ? "Checking your account and policies…" : "Answers are checked before they're sent"}
                        </p>
                      </div>
                    </div>
                  </div>

                  <div className="scroll-soft min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6">
                    <MessageList
                      messages={chat.messages}
                      onCitation={setCitation}
                      onSuggest={(t) => void send(t, failures)}
                      canSuggest={!chat.busy}
                      name={session.displayName}
                    />
                    <div className="mt-4 space-y-3 sm:pl-[38px]">
                      {chat.receipts.map((r) => (
                        <ActionReceipt key={r.return_id} receipt={r} />
                      ))}
                      {chat.pendingAction && !chat.busy && (
                        <ReturnQuote action={chat.pendingAction} onConfirm={confirm} onCancel={cancel} />
                      )}
                    </div>
                  </div>

                  <div className="border-t border-line/80 bg-surface/40 px-4 py-3 sm:px-5">
                    {failures.length > 0 && (
                      <p className="mb-2 inline-flex items-center gap-1.5 rounded-lg bg-warn/10 px-2.5 py-1 text-xs text-warn">
                        <Alert size={13} /> Simulated failures on: {failures.join(", ")}
                      </p>
                    )}
                    <Composer
                      busy={chat.busy}
                      disabled={!session}
                      showSuggestions={chat.messages.length > 0}
                      onSend={(t) => void send(t, failures)}
                      onStop={() => void stop()}
                    />
                  </div>
                </section>
              </main>

              <aside className="flex flex-col gap-4">
                <section aria-label="Customer" className="glass rounded-2xl p-5">
                  <div className="flex items-center gap-3">
                    <Avatar name={session.displayName} tier={tier} size={44} />
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm font-semibold">{session.displayName}</p>
                      <div className="mt-1 flex flex-wrap items-center gap-1.5">
                        {tier && (
                          <span className={`rounded-full px-2 py-0.5 text-[11px] font-medium capitalize ${TIER_BADGE[tier]}`}>{tier}</span>
                        )}
                        {session.verified ? (
                          <span className="inline-flex items-center gap-1 rounded-full bg-success/10 px-2 py-0.5 text-[11px] font-medium text-success">
                            <ShieldCheck size={12} /> Verified
                          </span>
                        ) : (
                          <span className="rounded-full bg-warn/10 px-2 py-0.5 text-[11px] font-medium text-warn">Not verified</span>
                        )}
                      </div>
                    </div>
                  </div>
                  {profile && SCENARIO[profile.demo_key] && profile.display_name === session.displayName && (
                    <p className="mt-4 rounded-xl bg-subtle px-3 py-2 text-xs text-muted">
                      <span className="font-medium text-ink">Scenario:</span> {SCENARIO[profile.demo_key]}
                    </p>
                  )}
                  <div className="mt-4 flex flex-wrap gap-2">
                    {!session.verified && skippedVerify && (
                      <button type="button" onClick={() => setSkippedVerify(false)} className="btn-primary rounded-xl px-3.5 py-2 text-xs font-medium">
                        Verify now
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={switchCustomer}
                      className="btn-ghost inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-medium"
                    >
                      <SwitchUser size={14} /> Switch customer
                    </button>
                  </div>
                </section>

                <VoicePanel sessionToken={session.token} onEvent={(event) => dispatch({ kind: "event", event })} />
              </aside>
            </div>
          )}
        </div>
      </div>

      <Inspector
        open={inspectorOpen}
        onClose={() => setInspectorOpen(false)}
        messages={chat.messages}
        events={chat.events}
        failures={failures}
        onFailures={setFailures}
      />

      <PolicyPreviewDialog citation={citation} token={session?.token ?? null} onClose={() => setCitation(null)} />
    </div>
  );
}
