export const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export interface ApiErrorBody {
  code: string;
  message: string;
  request_id: string;
  retryable: boolean;
}

export class ApiError extends Error {
  constructor(public readonly body: ApiErrorBody, public readonly status: number) {
    super(body.message);
  }
}

async function postJson<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  const res = await fetch(`${API_BASE_URL}${path}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const err = data?.error ?? {
      code: "http_error",
      message: `Request failed (${res.status}).`,
      request_id: "",
      retryable: res.status >= 500,
    };
    throw new ApiError(err, res.status);
  }
  return data as T;
}

export interface VoiceTokenResponse {
  session_id: string;
  room: string;
  token: string;
  livekit_url: string;
  expires_in: number;
}

export function fetchVoiceToken(sessionId: string | null, signal?: AbortSignal) {
  return postJson<VoiceTokenResponse>(
    "/api/v1/voice/token",
    sessionId ? { session_id: sessionId } : {},
    signal,
  );
}
