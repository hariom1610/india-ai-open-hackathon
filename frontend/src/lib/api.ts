import type {
  AskRequest,
  AskResponse,
  AuthResponse,
  BallsResponse,
  ChatCreateRequest,
  ChatHistoryResponse,
  ChatMessage,
  InningsSummariesResponse,
  LeaderboardResponse,
  LoginRequest,
  MatchesResponse,
  PredictionCreateRequest,
  PredictionRecord,
  QuotaHealthResponse,
  Scoreboard,
  SignupRequest,
  SimulateResponse,
  UserProfile,
} from "./types";

const API_BASE = (
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"
).replace(/\/+$/, "");

const TOKEN_KEY = "krikbuzz_auth_token";
const USER_KEY = "krikbuzz_auth_user";

export class ApiError extends Error {
  status: number;
  code?: string;

  constructor(status: number, message: string, code?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

export function getStoredToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function getStoredUser(): UserProfile | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(USER_KEY);
    if (!raw) return null;
    return JSON.parse(raw) as UserProfile;
  } catch {
    return null;
  }
}

export function setStoredAuth(auth: AuthResponse): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(TOKEN_KEY, auth.token);
    window.localStorage.setItem(USER_KEY, JSON.stringify(auth.user));
  } catch {
    // Ignore storage quota errors
  }
}

export function clearStoredAuth(): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(TOKEN_KEY);
    window.localStorage.removeItem(USER_KEY);
  } catch {
    // Ignore storage errors
  }
}

function defaultMessageForStatus(status: number): string {
  switch (status) {
    case 401:
      return "Please sign in to continue.";
    case 403:
      return "You do not have permission for this action.";
    case 409:
      return "That action conflicts with the current match state.";
    case 422:
      return "Your input could not be accepted. Please review and try again.";
    case 429:
      return "Too many requests. Please slow down and try again shortly.";
    default:
      return `Request failed (${status}).`;
  }
}

async function parseErrorResponse(res: Response): Promise<ApiError> {
  let message = defaultMessageForStatus(res.status);
  let code: string | undefined;

  try {
    const data = (await res.json()) as Record<string, unknown>;
    if (typeof data.detail === "string" && data.detail.trim()) {
      message = data.detail;
    } else if (typeof data.message === "string" && data.message.trim()) {
      message = data.message;
    } else if (typeof data.error === "string" && data.error.trim()) {
      message = data.error;
    } else if (Array.isArray(data.detail) && data.detail.length > 0) {
      const first = data.detail[0] as Record<string, unknown>;
      if (first && typeof first.msg === "string") {
        message = first.msg;
      }
    }
    if (typeof data.code === "string") {
      code = data.code;
    }
  } catch {
    // Fallback to status-based message
  }

  return new ApiError(res.status, message, code);
}

async function request<T>(
  path: string,
  options: RequestInit = {},
  requiresAuth = false
): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const token = getStoredToken();
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  } else if (requiresAuth) {
    throw new ApiError(401, "Please sign in to perform this action.");
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
    cache: "no-store",
  });

  if (!res.ok) {
    if (res.status === 401 && (requiresAuth || Boolean(token))) {
      clearStoredAuth();
      if (typeof window !== "undefined") {
        window.dispatchEvent(new CustomEvent("krikbuzz:auth-expired"));
      }
    }
    throw await parseErrorResponse(res);
  }

  return (await res.json()) as T;
}

export const api = {
  signup(payload: SignupRequest): Promise<AuthResponse> {
    return request<AuthResponse>("/api/auth/signup", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  login(payload: LoginRequest): Promise<AuthResponse> {
    return request<AuthResponse>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  getMatches(): Promise<MatchesResponse> {
    return request<MatchesResponse>("/api/matches");
  },

  getBalls(matchId: string, since = 0): Promise<BallsResponse> {
    const query = since > 0 ? `?since=${encodeURIComponent(String(since))}` : "";
    return request<BallsResponse>(
      `/api/matches/${encodeURIComponent(matchId)}/balls${query}`
    );
  },

  getScoreboard(matchId: string): Promise<Scoreboard> {
    return request<Scoreboard>(
      `/api/matches/${encodeURIComponent(matchId)}/scoreboard`
    );
  },

  getChatMessages(matchId: string, limit = 50): Promise<ChatHistoryResponse> {
    return request<ChatHistoryResponse>(
      `/api/matches/${encodeURIComponent(matchId)}/chat?limit=${encodeURIComponent(String(limit))}`
    );
  },

  getSummaries(matchId: string): Promise<InningsSummariesResponse> {
    return request<InningsSummariesResponse>(
      `/api/matches/${encodeURIComponent(matchId)}/summaries`
    );
  },

  getLeaderboard(matchId: string): Promise<LeaderboardResponse> {
    return request<LeaderboardResponse>(
      `/api/matches/${encodeURIComponent(matchId)}/leaderboard`
    );
  },

  getAllTimeLeaderboard(): Promise<LeaderboardResponse> {
    return request<LeaderboardResponse>("/api/leaderboard");
  },

  recordVisit(returning: boolean): Promise<{ status: string }> {
    return request<{ status: string }>("/api/metrics/visit", {
      method: "POST",
      body: JSON.stringify({ returning }),
    });
  },

  createPrediction(
    matchId: string,
    payload: PredictionCreateRequest
  ): Promise<PredictionRecord> {
    return request<PredictionRecord>(
      `/api/matches/${encodeURIComponent(matchId)}/predictions`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
      true
    );
  },

  getMyPredictions(
    matchId: string
  ): Promise<{ match_id: string; predictions: PredictionRecord[] }> {
    return request<{ match_id: string; predictions: PredictionRecord[] }>(
      `/api/matches/${encodeURIComponent(matchId)}/predictions/me`,
      {},
      true
    );
  },

  sendChat(matchId: string, payload: ChatCreateRequest): Promise<ChatMessage> {
    return request<ChatMessage>(
      `/api/matches/${encodeURIComponent(matchId)}/chat`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
      true
    );
  },

  askMatch(matchId: string, payload: AskRequest): Promise<AskResponse> {
    return request<AskResponse>(
      `/api/matches/${encodeURIComponent(matchId)}/ask`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    );
  },

  simulateMatch(matchId: string, body?: Record<string, unknown>): Promise<SimulateResponse> {
    return request<SimulateResponse>(
      `/api/matches/${encodeURIComponent(matchId)}/simulate`,
      {
        method: "POST",
        body: body ? JSON.stringify(body) : undefined,
      },
      true
    );
  },

  getQuotaHealth(): Promise<QuotaHealthResponse> {
    return request<QuotaHealthResponse>("/api/health/quota", {}, true);
  },
};
