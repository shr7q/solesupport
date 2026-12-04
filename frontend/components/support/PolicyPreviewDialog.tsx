"use client";

import { useEffect, useRef, useState } from "react";
import { getPolicy, type Citation, type PolicyPreview } from "@/lib/api";

export function PolicyPreviewDialog({
  citation,
  token,
  onClose,
}: {
  citation: Citation | null;
  token: string | null;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  // Result is keyed by citation so a stale response never shows for a different citation.
  const [result, setResult] = useState<{ key: string; doc?: PolicyPreview; error?: string } | null>(null);
  const key = citation?.evidence_id ?? "";
  const current = result?.key === key ? result : null;
  const doc = current?.doc ?? null;
  const error = current?.error ?? null;

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (citation && !d.open) d.showModal();
    if (!citation && d.open) d.close();
    if (!citation) return;
    const k = citation.evidence_id;
    getPolicy(citation.document_id, token)
      .then((d) => setResult({ key: k, doc: d }))
      .catch(() =>
        setResult({ key: k, error: "This policy can't be shown for your current access level." }),
      );
  }, [citation, token]);

  return (
    <dialog
      ref={ref}
      onClose={onClose}
      className="m-auto w-[min(640px,calc(100vw-2rem))] rounded-2xl border border-line bg-surface p-0 text-ink backdrop:bg-black/40"
    >
      {citation && (
        <div className="p-5">
          <div className="flex items-start justify-between gap-4">
            <div>
              <p className="text-xs text-muted">
                {citation.document_id} · v{citation.version} · fictional SoleStreet policy
              </p>
              <h2 className="text-lg font-semibold">{citation.title}</h2>
            </div>
            <button type="button" onClick={() => ref.current?.close()} className="rounded-lg px-2 py-1 text-sm hover:bg-subtle" aria-label="Close">
              ✕
            </button>
          </div>
          {error && <p className="mt-3 text-sm text-danger">{error}</p>}
          {!doc && !error && <p className="mt-3 text-sm text-muted">Loading…</p>}
          {doc && (
            <div className="mt-3 max-h-[60vh] space-y-3 overflow-y-auto">
              {doc.sections.map((s) => (
                <section
                  key={s.evidence_id}
                  className={`rounded-lg p-2 ${s.evidence_id === citation.evidence_id ? "bg-accent/10 ring-1 ring-accent/40" : ""}`}
                >
                  <h3 className="text-sm font-semibold">{s.heading}</h3>
                  <p className="mt-1 whitespace-pre-wrap text-sm">{s.text}</p>
                </section>
              ))}
            </div>
          )}
        </div>
      )}
    </dialog>
  );
}
