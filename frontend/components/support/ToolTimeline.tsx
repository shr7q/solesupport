import { Check, Spinner, X } from "@/components/ui/icons";
import type { ToolStep } from "@/lib/chat";

const LABEL: Record<string, string> = {
  verify_identity: "Checking verification",
  get_membership: "Checking subscription tier",
  check_contract_status: "Checking membership agreement",
  get_customer_orders: "Looking up orders",
  get_order_details: "Reading order details",
  track_shipment: "Tracking shipment",
  retrieve_support_policy: "Searching policies",
  check_return_eligibility: "Checking return eligibility",
  escalate_to_human: "Creating support ticket",
  initiate_return: "Starting the return",
};

export function ToolTimeline({ steps }: { steps: ToolStep[] }) {
  if (!steps.length) return null;
  return (
    <ol className="mb-2 flex flex-wrap gap-1.5" aria-label="Steps">
      {steps.map((s, i) => (
        <li
          key={`${s.callId}-${i}`}
          className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] ${
            s.status === "failed"
              ? "border-danger/30 bg-danger/5 text-danger"
              : s.status === "running"
                ? "border-accent/30 bg-accent/5 text-accent"
                : "border-line bg-surface text-muted"
          }`}
        >
          {s.status === "running" ? (
            <Spinner size={12} />
          ) : s.status === "ok" ? (
            <Check size={12} className="text-success" strokeWidth={2.4} />
          ) : (
            <X size={12} strokeWidth={2.4} />
          )}
          <span>
            {LABEL[s.tool] ?? s.tool}
            {s.status === "failed" && (
              <> · {s.code === "AUTH_REQUIRED" ? "verification needed" : (s.code ?? "failed").toLowerCase().replaceAll("_", " ")}</>
            )}
            {s.status === "ok" && s.code && s.code !== "OK" && <> · {s.code.toLowerCase().replaceAll("_", " ")}</>}
          </span>
          {s.latencyMs !== undefined && <span className="tabular-nums opacity-70">{Math.round(s.latencyMs)} ms</span>}
        </li>
      ))}
    </ol>
  );
}
