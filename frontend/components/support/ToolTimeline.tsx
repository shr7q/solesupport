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
    <ol className="mb-2 space-y-1" aria-label="Steps">
      {steps.map((s, i) => (
        <li key={`${s.callId}-${i}`} className="flex items-center gap-2 text-xs text-muted">
          <span
            aria-hidden
            className={`inline-block size-2 shrink-0 rounded-full ${
              s.status === "running" ? "animate-pulse bg-accent" : s.status === "ok" ? "bg-accent/60" : "bg-danger"
            }`}
          />
          <span>
            {LABEL[s.tool] ?? s.tool}
            {s.status === "running" && "…"}
            {s.status === "failed" && (
              <span className="text-danger"> · {s.code === "AUTH_REQUIRED" ? "verification needed" : (s.code ?? "failed").toLowerCase().replaceAll("_", " ")}</span>
            )}
            {s.status === "ok" && s.code && s.code !== "OK" && (
              <span> · {s.code.toLowerCase().replaceAll("_", " ")}</span>
            )}
          </span>
          {s.latencyMs !== undefined && <span className="tabular-nums">{Math.round(s.latencyMs)} ms</span>}
        </li>
      ))}
    </ol>
  );
}
