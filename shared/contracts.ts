/**
 * Locked shared API & WebSocket contracts for Krikbuzz Live (TypeScript).
 *
 * Mirror file: shared/contracts.py — keep all field names and literal types 1:1.
 */

// -----------------------------------------------------------------------------
// Shared Literal / Union Types
// -----------------------------------------------------------------------------

export type UserRole = "fan" | "admin";
export type MatchStatus = "upcoming" | "live" | "completed";
export type InningsNumber = 1 | 2;
export type PredictionBucket = "0-5" | "6-10" | "11+";
export type PredictionStatus = "pending" | "scored" | "void";
export type ExtraType = "wide" | "noball" | "bye" | "legbye" | "penalty";

// -----------------------------------------------------------------------------
// Health & AI Quota
// -----------------------------------------------------------------------------

export interface HealthResponse {
  status: "ok";
}

export interface TierQuota {
  model: string;
  rpm_used: number;
  rpm_limit: number;
  rpm_remaining: number;
  tpm_used: number;
  tpm_limit: number;
  tpm_remaining: number;
  rpd_used: number;
  rpd_limit: number;
  rpd_remaining: number;
}

export interface QuotaTiers {
  tier1: TierQuota;
  tier2: TierQuota;
  tier3: TierQuota;
}

export interface QuotaHealthResponse {
  tiers: QuotaTiers;
}

// -----------------------------------------------------------------------------
// Auth
// -----------------------------------------------------------------------------

export interface UserProfile {
  id: string;
  email: string;
  name: string;
  role: UserRole;
}

export interface SignupRequest {
  email: string;
  password: string;
  name: string;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface AuthResponse {
  token: string;
  user: UserProfile;
  email_confirmation_required?: boolean;
  message?: string | null;
}

// -----------------------------------------------------------------------------
// Matches, Balls & Scoreboard
// -----------------------------------------------------------------------------

export interface Match {
  id: string;
  team_a: string;
  team_b: string;
  status: MatchStatus;
  current_innings: InningsNumber;
  current_game_no?: number;
  created_at?: string | null;
}

export interface MatchesResponse {
  matches: Match[];
}

export interface Ball {
  id?: number | null;
  match_id: string;
  game_no?: number;
  seq: number;
  innings: InningsNumber;
  over_num: number;
  ball_in_over: number;
  is_legal: boolean;
  runs: number;
  extras: number;
  extra_type?: ExtraType | null;
  is_wicket: boolean;
  wicket_type?: string | null;
  batter: string;
  bowler: string;
  commentary?: string | null;
  created_at?: string | null;
}

export interface BallsResponse {
  balls: Ball[];
}

export interface BatterStats {
  name: string;
  runs: number;
  balls: number;
  fours: number;
  sixes: number;
  on_strike: boolean;
}

export interface BowlerStats {
  name: string;
  overs: string;
  runs: number;
  wickets: number;
}

export interface Scoreboard {
  match_id: string;
  game_no?: number;
  team_a: string;
  team_b: string;
  batting_team: string;
  bowling_team: string;
  innings: InningsNumber;
  runs: number;
  wickets: number;
  overs: string;
  legal_balls: number;
  run_rate: number;
  target?: number | null;
  required_run_rate?: number | null;
  status: MatchStatus;
  result?: string | null;
  predictions_open?: boolean;
  open_prediction_innings?: InningsNumber | null;
  open_prediction_over?: number | null;
  last_seq: number;
  batters: BatterStats[];
  bowler?: BowlerStats | null;
}

// -----------------------------------------------------------------------------
// Predictions & Leaderboard
// -----------------------------------------------------------------------------

export interface PredictionCreateRequest {
  innings: InningsNumber;
  over: number;
  bucket: PredictionBucket;
}

export interface PredictionRecord {
  id?: number | null;
  match_id: string;
  game_no?: number;
  user_id: string;
  innings: InningsNumber;
  over_num: number;
  bucket: PredictionBucket;
  points?: number | null;
  scored: boolean;
  status?: PredictionStatus;
  void_reason?: string | null;
  created_at?: string | null;
}

export interface LeaderboardEntry {
  rank: number;
  user_id?: string | null;
  user_name: string;
  points: number;
  predictions_scored: number;
  is_self?: boolean;
}

export interface LeaderboardResponse {
  match_id: string;
  leaderboard: LeaderboardEntry[];
}

// -----------------------------------------------------------------------------
// Chat & Moderation
// -----------------------------------------------------------------------------

export interface ChatCreateRequest {
  text: string;
}

export interface ChatMessage {
  id: number;
  match_id: string;
  user_id: string;
  user_name: string;
  text: string;
  created_at: string;
}

export interface ChatHistoryResponse {
  match_id: string;
  messages: ChatMessage[];
}

export interface InningsSummaryRecord {
  match_id: string;
  game_no?: number;
  innings: InningsNumber;
  highlights: Record<string, unknown> | string[];
  created_at?: string | null;
}

export interface InningsSummariesResponse {
  match_id: string;
  summaries: InningsSummaryRecord[];
}

// -----------------------------------------------------------------------------
// Grounded AI Q&A ("Ask")
// -----------------------------------------------------------------------------

export interface AskRequest {
  question: string;
}

export interface AskResponse {
  answer: string;
  grounded: boolean;
  model_tier?: string | null;
}

// -----------------------------------------------------------------------------
// Admin Simulation
// -----------------------------------------------------------------------------

export interface SimulateResponse {
  status: "started" | "running" | "stopped" | "ok";
  match_id: string;
  message?: string | null;
}

export interface VisitMetricRequest {
  returning?: boolean;
}

export interface AdminMetricsResponse {
  total_predictions: number;
  unique_predictors: number;
  predictions_per_fan: number;
  return_visits_today: number;
  return_visits_total: number;
}

// -----------------------------------------------------------------------------
// WebSocket Events: WS /ws?matchId=<id>&since=<seq>
// -----------------------------------------------------------------------------

export interface WsBallEvent {
  type: "ball";
  match_id: string;
  game_no?: number;
  seq: number;
  innings: InningsNumber;
  over_num: number;
  ball_in_over: number;
  is_legal: boolean;
  runs: number;
  extras: number;
  extra_type?: ExtraType | null;
  is_wicket: boolean;
  wicket_type?: string | null;
  batter: string;
  bowler: string;
  commentary?: string | null;
  created_at?: string | null;
  scoreboard: Scoreboard;
}

export interface WsCommentaryUpdateEvent {
  type: "commentary_update";
  match_id: string;
  game_no?: number;
  seq: number;
  commentary: string;
}

export interface WsLeaderboardUpdateEvent {
  type: "leaderboard_update";
  match_id: string;
  game_no?: number;
  innings: InningsNumber;
  over: number;
  leaderboard: LeaderboardEntry[];
}

export interface WsInningsSummaryEvent {
  type: "innings_summary";
  match_id: string;
  game_no?: number;
  innings: InningsNumber;
  highlights: Record<string, unknown> | string[];
}

export interface WsChatMessageEvent {
  type: "chat_message";
  match_id: string;
  id: number;
  user_id: string;
  user_name: string;
  text: string;
  created_at: string;
}

export interface WsScoreboardEvent {
  type: "scoreboard";
  match_id: string;
  scoreboard: Scoreboard;
}

export interface WsReplayCompleteEvent {
  type: "replay_complete";
  match_id: string;
  game_no?: number;
  last_seq: number;
}

export interface WsErrorEvent {
  type: "error";
  code: string;
  message: string;
}

export type WsEvent =
  | WsBallEvent
  | WsCommentaryUpdateEvent
  | WsLeaderboardUpdateEvent
  | WsInningsSummaryEvent
  | WsChatMessageEvent
  | WsScoreboardEvent
  | WsReplayCompleteEvent
  | WsErrorEvent;
