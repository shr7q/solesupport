"use client";

import { useCallback, useReducer, useState } from "react";
import { ActionReceipt, ReturnQuote } from "@/components/cards/ReturnCards";
import { DemoProfilePicker } from "@/components/demo/DemoProfilePicker";
import { VerificationDialog } from "@/components/demo/VerificationDialog";
import { Inspector } from "@/components/inspector/Inspector";
import { Composer } from "@/components/support/Composer";
import { MessageList } from "@/components/support/MessageList";
import { PolicyPreviewDialog } from "@/components/support/PolicyPreviewDialog";
import { VoicePanel } from "@/components/voice/VoicePanel";
import { useChatStream } from "@/hooks/useChatStream";
import { useSupportSession } from "@/hooks/useSupportSession";
import { ApiError, cancelAction, confirmAction, type Citation, type RecordedTurn, type SessionSnapshot } from "@/lib/api";
import { chatReducer, initialChat } from "@/lib/chat";

export function SupportApp() {
  const [chat, dispatch] = useReducer(chatReducer, initialChat);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [citation, setCitation] = useState<Citation | null>(null);
  const [failures, setFailures] = useState<string[]>([]);
  const [starting, setStarting] = useState(false);
  const [skippedVerify, setSkippedVerify] = useState(false);

  const onRestore = useCallback((snapshot: SessionSnapshot, turns: RecordedTurn[]) => {
    dispatch({ kind: "restore", snapshot, turns });
  }, []);
  const { session, restoring, error, start, verify, end, refresh } = useSupportSession(onRestore);
  const resync = useCallback(() => {
    if (session) void refresh(session).catch(() => undefined);
  }, [session, refresh]);
  const { send, stop } = useChatStream(session?.token ?? null, dispatch, resync);

  const pick = async (demoKey: string) => {
    setStarting(true);
    try {
      dispatch({ kind: "reset" });
      setSkippedVerify(false);
      await start(demoKey);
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

  const showVerify = session && !session.verified && !skippedVerify;

  return (
    <div className="mx-auto flex w-full max-w-7xl flex-1 flex-col gap-4 px-4 py-5 sm:px-6">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-sm font-semibold tracking-tight">SoleStreet</p>
          <h1 className="text-xl font-semibold tracking-tight">AI support</h1>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="rounded-full bg-subtle px-3 py-1 text-xs text-muted">Demo · synthetic data</span>
          {session && (
            <>
              <span className="rounded-full border border-line px-3 py-1 text-xs">
                {session.displayName} · {session.verified ? "verified" : "not verified"}
              </span>
              {!session.verified && skippedVerify && (
                <button type="button" onClick={() => setSkippedVerify(false)} className="rounded-full border border-line px-3 py-1 text-xs hover:bg-subtle">
                  Verify
                </button>
              )}
              <button type="button" onClick={() => { end(); dispatch({ kind: "reset" }); }} className="rounded-full border border-line px-3 py-1 text-xs hover:bg-subtle">
                Switch customer
              </button>
            </>
          )}
          <button
            type="button"
            aria-expanded={inspectorOpen}
            onClick={() => setInspectorOpen((o) => !o)}
            className="rounded-full bg-ink px-3 py-1 text-xs font-medium text-paper"
          >
            {inspectorOpen ? "Hide inspector" : "Inspector"}
          </button>
        </div>
      </header>

      <div className="flex min-h-0 flex-1 gap-4">
        <main className="flex min-w-0 flex-1 flex-col gap-4">
          {restoring ? (
            <p className="text-sm text-muted">Restoring your session…</p>
          ) : !session ? (
            <DemoProfilePicker onPick={pick} busy={starting} error={error} />
          ) : (
            showVerify && (
              <VerificationDialog
                name={session.displayName}
                code={session.demoCode}
                label={session.demoLabel}
                onVerify={verify}
                onSkip={() => setSkippedVerify(true)}
              />
            )
          )}

          <section aria-label="Chat" className="flex min-h-[420px] flex-1 flex-col rounded-2xl border border-line bg-surface shadow-sm">
            <div className="min-h-0 flex-1 overflow-y-auto p-4">
              <MessageList messages={chat.messages} onCitation={setCitation} />
              <div className="mt-4 space-y-3">
                {chat.receipts.map((r) => (
                  <ActionReceipt key={r.return_id} receipt={r} />
                ))}
                {chat.pendingAction && !chat.busy && (
                  <ReturnQuote action={chat.pendingAction} onConfirm={confirm} onCancel={cancel} />
                )}
              </div>
            </div>
            <div className="border-t border-line p-3">
              {failures.length > 0 && (
                <p className="mb-2 text-xs text-amber-700 dark:text-amber-300">
                  Simulated failures on: {failures.join(", ")}
                </p>
              )}
              <Composer
                busy={chat.busy}
                disabled={!session}
                onSend={(t) => void send(t, failures)}
                onStop={() => void stop()}
              />
            </div>
          </section>

          <VoicePanel
            sessionToken={session?.token ?? null}
            onEvent={(event) => dispatch({ kind: "event", event })}
          />
        </main>

        <Inspector
          open={inspectorOpen}
          onClose={() => setInspectorOpen(false)}
          messages={chat.messages}
          events={chat.events}
          failures={failures}
          onFailures={setFailures}
        />
      </div>

      <PolicyPreviewDialog citation={citation} token={session?.token ?? null} onClose={() => setCitation(null)} />
    </div>
  );
}
