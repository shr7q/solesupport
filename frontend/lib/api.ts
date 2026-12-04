export const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export interface ApiErrorBody {
  code: string;
  message: string;
  request_id: string;
  retryable: boolean;
}

export class ApiError extends Error {
  constructor(
    public readonly body: ApiErrorBody,
    public readonly status: number,
  ) {
    super(body.message);
  }
}

function authHeaders(token?: string | null): Record<string, string> {
  return token ? { authorization: `Bearer ${token}` } : {};
}

export async function errorFrom(res: Response): Promise<ApiError> {
  const data = await res.json().catch(() => null);
  const body: ApiErrorBody = data?.error ?? {
    code: "http_error",
    message: `Request failed (${res.status}).`,
    request_id: "",
    retryable: res.status >= 500,
  };
  return new ApiError(body, res.status);
}

async function request<T>(
  method: "GET" | "POST",
  path: string,
  opts: { token?: string | null; body?: unknown; signal?: AbortSignal } = {},
): Promise<T> {
  const res = await fetch(`${API_BASE_URL}${path}`, {
    method,
    headers: {
      ...(opts.body !== undefined ? { "content-type": "application/json" } : {}),
      ...authHeaders(opts.token),
    },
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    signal: opts.signal,
  });
  if (!res.ok) throw await errorFrom(res);
  return (await res.json()) as T;
}

// --- demo profiles and sessions ------------------------------------------------------------

export interface DemoProfile {
  demo_key: string;
  display_name: string;
  subscription_tier: "standard" | "gold" | "elite";
  contract_status: string | null;
}

export const listProfiles = () =>
  request<{ notice: string; profiles: DemoProfile[] }>("GET", "/api/v1/demo/profiles");

export interface CreatedSession {
  session_id: string;
  token: string;
  expires_at: string;
  profile: { demo_key: string; display_name: string };
  verified: boolean;
  demo_verification: { code: string; label: string };
}

export const createSession = (demoKey: string) =>
  request<CreatedSession>("POST", "/api/v1/sessions", { body: { demo_key: demoKey } });

export const verifySession = (token: string, code: string) =>
  request<{ verified: boolean; customer_name: string }>("POST", "/api/v1/sessions/verify", {
    token,
    body: { code },
  });

export interface Citation {
  evidence_id: string;
  document_id: string;
  title: string;
  section: string;
  version: string;
}

export interface PendingAction {
  pending_action_id: string;
  expires_at: string;
  order_number: string;
  order_item_id: string;
  product: string;
  size: number;
  expected_refund_cents: number;
  return_fee_cents: number;
  tax_cents: number;
  includes_tax: boolean;
  refund_business_days: [number, number];
  effective_tier: string;
  deadline: string | null;
  policy_version: string;
}

export interface Receipt {
  return_id: string;
  order_number: string;
  product: string;
  expected_refund_cents: number;
  return_fee_cents: number;
  includes_tax: boolean;
  refund_business_days: [number, number];
  return_status: string;
  refund_status: string;
  created_at: string;
  duplicate?: boolean;
}

export interface StoredMessage {
  turn_id: string;
  role: "user" | "assistant";
  content: string;
  modality: "chat" | "voice";
  status: "final" | "interrupted" | "failed";
  citations: Citation[];
  created_at: string;
}

export interface SessionSnapshot {
  session_id: string;
  profile: { display_name: string };
  verified: boolean;
  expires_at: string;
  messages: StoredMessage[];
  pending_action: PendingAction | null;
  receipts: Receipt[];
}

export const getSession = (token: string) =>
  request<SessionSnapshot>("GET", "/api/v1/sessions/me", { token });

export interface RecordedTurn {
  turn_id: string;
  user_text: string;
  started_at: string;
  events: import("./events").EventEnvelope[];
}

export const getTurns = (token: string) =>
  request<{ turns: RecordedTurn[] }>("GET", "/api/v1/sessions/me/turns?limit=30", { token });

export const confirmAction = (token: string, id: string) =>
  request<{ receipt: Receipt }>("POST", `/api/v1/actions/${encodeURIComponent(id)}/confirm`, {
    token,
  });

export const cancelAction = (token: string, id: string) =>
  request<{ cancelled: string }>("POST", `/api/v1/actions/${encodeURIComponent(id)}/cancel`, {
    token,
  });

export const cancelTurn = (token: string) =>
  request<{ cancelled: boolean }>("POST", "/api/v1/chat/cancel", { token });

export interface PolicyPreview {
  id: string;
  title: string;
  version: string;
  category: string;
  effective_from: string;
  sections: { evidence_id: string; heading: string; text: string }[];
}

export const getPolicy = (docId: string, token?: string | null) =>
  request<PolicyPreview>("GET", `/api/v1/policies/${encodeURIComponent(docId)}`, { token });

/** Opens the SSE stream for one chat turn. The caller reads `res.body`. */
export async function openChatStream(
  token: string,
  message: string,
  simulateFailures: string[],
  signal: AbortSignal,
): Promise<Response> {
  const res = await fetch(`${API_BASE_URL}/api/v1/chat/stream`, {
    method: "POST",
    headers: { "content-type": "application/json", accept: "text/event-stream", ...authHeaders(token) },
    body: JSON.stringify({ message, simulate_failures: simulateFailures }),
    signal,
  });
  if (!res.ok || !res.body) throw await errorFrom(res);
  return res;
}

// --- voice ---------------------------------------------------------------------------------

export interface VoiceTokenResponse {
  session_id: string;
  room: string;
  token: string;
  livekit_url: string;
  expires_in: number;
}

export function fetchVoiceToken(sessionToken: string, signal?: AbortSignal) {
  return request<VoiceTokenResponse>("POST", "/api/v1/voice/token", {
    token: sessionToken,
    signal,
  });
}

export const money = (cents: number) =>
  new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(cents / 100);
