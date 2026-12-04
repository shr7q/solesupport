"use client";

import { useEffect, useRef, useState } from "react";
import { Doc, X } from "@/components/ui/icons";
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
      className="m-auto w-[min(680px,calc(100vw-2rem))] rounded-3xl border border-line bg-surface p-0 text-ink shadow-2xl backdrop:bg-slate-950/40 backdrop:backdrop-blur-sm"
    >
      {citation && (
        <div className="p-6">
          <div className="flex items-start justify-between gap-4">
            <div>
              <p className="inline-flex items-center gap-1.5 text-xs text-muted">
                <Doc size={13} />
                {citation.document_id} · v{citation.version} · fictional SoleStreet policy
              </p>
              <h2 className="mt-1 text-lg font-semibold tracking-tight">{citation.title}</h2>
            </div>
            <button type="button" onClick={() => ref.current?.close()} className="btn-ghost inline-flex size-8 items-center justify-center rounded-lg" aria-label="Close">
              <X size={16} />
            </button>
          </div>
          {error && <p className="mt-3 text-sm text-danger">{error}</p>}
          {!doc && !error && <p className="mt-3 text-sm text-muted">Loading…</p>}
          {doc && (
            <div className="scroll-soft mt-4 max-h-[60vh] space-y-2 overflow-y-auto pr-1">
              {doc.sections.map((s) => (
                <section
                  key={s.evidence_id}
                  className={`rounded-xl p-3 ${s.evidence_id === citation.evidence_id ? "bg-accent/8 ring-1 ring-accent/40" : ""}`}
                >
                  <h3 className="text-sm font-semibold">{s.heading}</h3>
                  <p className="mt-1 whitespace-pre-wrap text-sm leading-relaxed text-ink/90">{s.text}</p>
                </section>
              ))}
            </div>
          )}
        </div>
      )}
    </dialog>
  );
}
