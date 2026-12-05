"use client";

import { useMemo, useState } from "react";
import { Activity, X } from "@/components/ui/icons";
import { sessionTotals, type ChatMessage } from "@/lib/chat";
import type { EventEnvelope } from "@/lib/events";
import { fmtCost, fmtMs, groundings, llmCalls, retrievals, spans } from "@/lib/inspector";

const TABS = ["Trace", "Prompts", "Retrieval", "Metrics", "Failures"] as const;
type Tab = (typeof TABS)[number];

export const FAILURES = [
  { id: "contract_lookup", label: "Membership agreement lookup fails" },
  { id: "policy_retrieval", label: "Policy search is unavailable" },
  { id: "llm_primary_unavailable", label: "Main model (planner) is unavailable" },
] as const;

export function Inspector({
  open,
  onClose,
  messages,
  events,
  failures,
  onFailures,
}: {
  open: boolean;
  onClose: () => void;
  messages: ChatMessage[];
  events: Record<string, EventEnvelope[]>;
  failures: string[];
  onFailures: (f: string[]) => void;
}) {
  const [tab, setTab] = useState<Tab>("Trace");
  const turns = useMemo(
    () =>
      messages
        .filter((m) => m.role === "assistant" && m.turnId && events[m.turnId])
        .map((m, i) => ({ id: m.turnId as string, n: i + 1, m })),
    [messages, events],
  );
  const [picked, setPicked] = useState<string | null>(null);
  const turnId = picked && events[picked] ? picked : turns[turns.length - 1]?.id ?? null;
  const ev = turnId ? events[turnId] ?? [] : [];

  return (
    // Slid out of view (inert), not unmounted, when closed: tab and turn selection survive toggling.
    <aside
      aria-label="Observability inspector"
      aria-hidden={!open}
      inert={!open}
      className={`fixed inset-y-0 right-0 z-40 flex w-full flex-col border-l border-line bg-surface/95 shadow-[-24px_0_60px_-30px_rgba(15,18,34,0.35)] backdrop-blur-xl transition-transform duration-300 ease-out sm:w-[480px] ${
        open ? "translate-x-0" : "translate-x-full"
      }`}
    >
      <header className="flex items-center justify-between gap-3 px-5 pb-3 pt-4">
        <div className="flex items-center gap-2.5">
          <span className="inline-flex size-9 items-center justify-center rounded-xl bg-linear-to-br from-accent to-accent2 text-on-accent">
            <Activity size={18} />
          </span>
          <div>
            <h2 className="text-sm font-semibold">Inspector</h2>
            <p className="text-xs text-muted">Real events recorded for this session</p>
          </div>
        </div>
        <button type="button" onClick={onClose} className="btn-ghost inline-flex size-8 items-center justify-center rounded-lg" aria-label="Close inspector">
          <X size={16} />
        </button>
      </header>
      <div className="px-5 pb-3">
        <div role="tablist" className="scroll-soft flex gap-1 overflow-x-auto rounded-xl bg-subtle p-1">
          {TABS.map((t) => (
            <button
              key={t}
              role="tab"
              aria-selected={tab === t}
              onClick={() => setTab(t)}
              className={`flex-1 whitespace-nowrap rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                tab === t ? "bg-surface text-ink shadow-sm ring-1 ring-line" : "text-muted hover:text-ink"
              }`}
            >
              {t}
            </button>
          ))}
        </div>
      </div>
      {tab !== "Failures" && tab !== "Metrics" && turns.length > 0 && (
        <label className="flex items-center gap-2 border-y border-line px-5 py-2 text-xs text-muted">
          Turn
          <select
            value={turnId ?? ""}
            onChange={(e) => setPicked(e.target.value)}
            className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-2 py-1.5 text-ink"
          >
            {turns.map((t) => (
              <option key={t.id} value={t.id}>
                #{t.n} · {t.m.text.slice(0, 50) || "(no reply)"}
              </option>
            ))}
          </select>
        </label>
      )}
      <div className="scroll-soft min-h-0 flex-1 overflow-y-auto px-5 py-4 text-sm">
        {tab === "Trace" && <TraceTab events={ev} />}
        {tab === "Prompts" && <PromptsTab events={ev} />}
        {tab === "Retrieval" && <RetrievalTab events={ev} />}
        {tab === "Metrics" && <MetricsTab messages={messages} />}
        {tab === "Failures" && <FailuresTab failures={failures} onChange={onFailures} />}
      </div>
    </aside>
  );
}

function Empty() {
  return <p className="text-muted">No turn selected yet. Send a message to see its trace.</p>;
}

function TraceTab({ events }: { events: EventEnvelope[] }) {
  const sp = spans(events);
  const g = groundings(events);
  if (!events.length) return <Empty />;
  const total = Math.max(1, ...sp.map((s) => s.startMs + s.durationMs));
  const color = { llm: "bg-accent2", tool: "bg-accent", verify: "bg-amber-400", turn: "bg-line" } as const;
  return (
    <div className="space-y-4">
      <ol className="space-y-1.5" aria-label="Waterfall">
        {sp.map((s) => (
          <li key={s.key} className="text-xs">
            <div className="flex justify-between gap-2">
              <span className={`truncate ${s.status === "failed" ? "text-danger" : ""}`}>
                {s.label}
                {s.detail ? <span className="text-muted"> · {s.detail}</span> : null}
              </span>
              <span className="tabular-nums text-muted">{fmtMs(s.durationMs)}</span>
            </div>
            <div className="relative mt-0.5 h-1.5 rounded bg-subtle">
              <div
                className={`absolute h-1.5 rounded ${color[s.kind]} ${s.status === "running" ? "animate-pulse" : ""}`}
                style={{ left: `${(s.startMs / total) * 100}%`, width: `${Math.max(1, (s.durationMs / total) * 100)}%` }}
              />
            </div>
          </li>
        ))}
      </ol>
      {g.length > 0 && (
        <div>
          <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">Grounding checks</h3>
          <ul className="space-y-1 text-xs">
            {g.map((x, i) => (
              <li key={i}>
                <span className={x.verdict === "supported" ? "font-medium text-success" : "font-medium text-danger"}>{x.verdict}</span> ·{" "}
                {x.reason_code} · next: {x.next} · {x.stream_mode} delivery
                {x.verification_ms !== undefined && ` · ${fmtMs(x.verification_ms)}`}
                {x.failed_checks.length > 0 && <span className="text-muted"> · {x.failed_checks.join("; ")}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
      <details>
        <summary className="cursor-pointer text-xs text-muted">All {events.length} events</summary>
        <ol className="mt-2 space-y-1 font-mono text-[11px]">
          {events.map((e) => (
            <li key={e.seq}>
              <span className="text-muted">{e.seq}</span> {e.type}
            </li>
          ))}
        </ol>
      </details>
    </div>
  );
}

function PromptsTab({ events }: { events: EventEnvelope[] }) {
  const calls = llmCalls(events);
  if (!calls.length) return events.length ? <p className="text-muted">No model calls in this turn (deterministic route).</p> : <Empty />;
  return (
    <ol className="space-y-3">
      {calls.map((c, i) => (
        <li key={i} className="rounded-xl border border-line bg-surface p-3">
          <p className="text-xs font-semibold">
            {c.purpose} · {c.provider} · {c.model}
          </p>
          <p className="text-xs text-muted">
            {fmtMs(c.latencyMs)} · {c.inputTokens ?? "?"} in / {c.outputTokens ?? "?"} out
            {c.cacheReadTokens + c.cacheWriteTokens > 0 && ` · cache ${c.cacheReadTokens} read / ${c.cacheWriteTokens} written`} · {fmtCost(c.costUsd)}
          </p>
          {c.attempts.length > 1 && (
            <p className="mt-1 text-xs text-amber-700 dark:text-amber-300">
              Attempts: {c.attempts.map((a) => `${a.model} ${a.outcome}${a.error ? ` (${a.error.replaceAll("_", " ")})` : ""}`).join(" → ")}
            </p>
          )}
          {c.request && (
            <details className="mt-2">
              <summary className="cursor-pointer text-xs text-muted">Request ({c.request.messages.length} messages)</summary>
              <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap rounded bg-subtle p-2 text-[11px]">{c.request.system}</pre>
              <ol className="mt-1 space-y-1">
                {c.request.messages.map((m, j) => (
                  <li key={j} className="rounded bg-subtle p-2 font-mono text-[11px]">
                    <span className="font-semibold">{m.role}</span> {m.text}
                    {m.tool_calls && <div>tool calls: {JSON.stringify(m.tool_calls)}</div>}
                    {m.tool_results && <div>tool results: {JSON.stringify(m.tool_results)}</div>}
                  </li>
                ))}
              </ol>
            </details>
          )}
          <div className="mt-2 font-mono text-[11px]">
            {c.toolCalls.length > 0 && <div>→ {c.toolCalls.map((t) => `${t.name}(${JSON.stringify(t.arguments)})`).join(", ")}</div>}
            {c.textPreview && <div className="whitespace-pre-wrap">→ {c.textPreview}</div>}
          </div>
        </li>
      ))}
      <li className="text-xs text-muted">Hidden model reasoning is never recorded or shown.</li>
    </ol>
  );
}

function RetrievalTab({ events }: { events: EventEnvelope[] }) {
  const rs = retrievals(events);
  if (!rs.length) return events.length ? <p className="text-muted">No policy retrieval in this turn.</p> : <Empty />;
  return (
    <div className="space-y-4">
      {rs.map((r, i) => (
        <div key={i}>
          <p className="text-xs">
            <span className="font-semibold">Query:</span> {r.query}
          </p>
          <p className="text-xs text-muted">
            Access scope: {r.scopeTier} · {r.embeddingModel} · {Object.entries(r.timings).map(([k, v]) => `${k} ${v}`).join(", ")}
          </p>
          <table className="mt-2 w-full text-left text-xs">
            <thead className="text-muted">
              <tr>
                <th className="py-1 font-normal">Evidence</th>
                <th className="font-normal">Dense</th>
                <th className="font-normal">Lexical</th>
                <th className="font-normal">RRF</th>
              </tr>
            </thead>
            <tbody>
              {r.results.map((x) => (
                <tr key={x.evidence_id} className="border-t border-line align-top">
                  <td className="py-1 pr-2">
                    {x.evidence_id}
                    <div className="text-muted">{x.title}</div>
                  </td>
                  <td className="tabular-nums">{x.dense_rank ? `#${x.dense_rank} (${x.dense_similarity})` : "-"}</td>
                  <td className="tabular-nums">{x.lexical_rank ? `#${x.lexical_rank} (${x.lexical_score})` : "-"}</td>
                  <td className="tabular-nums">{x.rrf_score}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-1 text-[11px] text-muted">Scores are raw ranks and similarities, not probabilities.</p>
        </div>
      ))}
    </div>
  );
}

function MetricsTab({ messages }: { messages: ChatMessage[] }) {
  const turns = messages.filter((m) => m.role === "assistant" && m.usage);
  const totals = sessionTotals(messages);
  if (!turns.length) return <Empty />;
  return (
    <div className="space-y-4">
      <dl className="grid grid-cols-2 gap-2">
        <Stat label="Turns measured" value={String(totals.turns)} />
        <Stat label="Estimated cost" value={fmtCost(totals.costUsd)} />
        <Stat label="Input tokens" value={totals.inputTokens == null ? "unavailable" : String(totals.inputTokens)} />
        <Stat label="Output tokens" value={totals.outputTokens == null ? "unavailable" : String(totals.outputTokens)} />
        <Stat label="Read from cache" value={String(totals.cachedTokens)} />
      </dl>
      <table className="w-full text-left text-xs">
        <thead className="text-muted">
          <tr>
            <th className="py-1 font-normal">#</th>
            <th className="font-normal">First text</th>
            <th className="font-normal">Total</th>
            <th className="font-normal">Tokens</th>
            <th className="font-normal">Cost</th>
          </tr>
        </thead>
        <tbody>
          {turns.map((m, i) => (
            <tr key={m.id} className="border-t border-line">
              <td className="py-1">{i + 1}</td>
              <td className="tabular-nums">{fmtMs(m.usage?.first_text_ms)}</td>
              <td className="tabular-nums">{fmtMs(m.usage?.total_ms)}</td>
              <td className="tabular-nums">
                {m.usage?.input_tokens == null
                  ? "?"
                  : m.usage.input_tokens + (m.usage.cache_read_tokens ?? 0) + (m.usage.cache_write_tokens ?? 0)}
                /{m.usage?.output_tokens ?? "?"}
              </td>
              <td className="tabular-nums">{fmtCost(m.usage?.cost_usd)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="text-[11px] text-muted">
        Measured on the server per turn. Input counts all prompt tokens, including cached ones. Cost uses the versioned price table
        {turns[0]?.usage?.pricing_version ? ` (${turns[0].usage.pricing_version})` : ""}; models without a
        listed price show &quot;unavailable&quot;.
      </p>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl bg-subtle p-3">
      <dt className="text-[11px] text-muted">{label}</dt>
      <dd className="mt-0.5 text-base font-semibold tabular-nums">{value}</dd>
    </div>
  );
}

function FailuresTab({ failures, onChange }: { failures: string[]; onChange: (f: string[]) => void }) {
  return (
    <div className="space-y-3">
      <p className="text-xs text-muted">
        Simulate a failing dependency for your next messages (demo only). The agent should explain the
        problem, avoid unsafe actions and offer a retry or a ticket.
      </p>
      {FAILURES.map((f) => (
        <label key={f.id} className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={failures.includes(f.id)}
            onChange={(e) => onChange(e.target.checked ? [...failures, f.id] : failures.filter((x) => x !== f.id))}
          />
          {f.label}
        </label>
      ))}
    </div>
  );
}
