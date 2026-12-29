"""Locked shared API & WebSocket contracts for Krikbuzz Live (Pydantic v2).

Mirror file: shared/contracts.ts — keep all field names and literal types 1:1.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, EmailStr, Field

# -----------------------------------------------------------------------------
# Shared Literal / Enum Types
# -----------------------------------------------------------------------------

UserRole = Literal["fan", "admin"]
MatchStatus = Literal["upcoming", "live", "completed"]
InningsNumber = Literal[1, 2]
PredictionBucket = Literal["0-5", "6-10", "11+"]
PredictionStatus = Literal["pending", "scored", "void"]
ExtraType = Literal["wide", "noball", "bye", "legbye", "penalty"]


# -----------------------------------------------------------------------------
# Health & AI Quota
# -----------------------------------------------------------------------------

class HealthResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: Literal["ok"] = "ok"


class TierQuota(BaseModel):
    model_config = ConfigDict(extra="ignore")

    model: str
    rpm_used: int = Field(ge=0)
    rpm_limit: int = Field(ge=0)
    rpm_remaining: int = Field(ge=0)
    tpm_used: int = Field(ge=0)
    tpm_limit: int = Field(ge=0)
    tpm_remaining: int = Field(ge=0)
    rpd_used: int = Field(ge=0)
    rpd_limit: int = Field(ge=0)
    rpd_remaining: int = Field(ge=0)


class QuotaTiers(BaseModel):
    model_config = ConfigDict(extra="ignore")

    tier1: TierQuota
    tier2: TierQuota
    tier3: TierQuota


class QuotaHealthResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    tiers: QuotaTiers


# -----------------------------------------------------------------------------
# Auth
# -----------------------------------------------------------------------------

class UserProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    email: str
    name: str
    role: UserRole


class SignupRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=6, max_length=128)
    name: str = Field(min_length=1, max_length=80)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class AuthResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    token: str
    user: UserProfile
    email_confirmation_required: bool = False
    message: str | None = None


# -----------------------------------------------------------------------------
# Matches, Balls & Scoreboard
# -----------------------------------------------------------------------------

class Match(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    team_a: str
    team_b: str
    status: MatchStatus = "live"
    current_innings: InningsNumber = 1
    current_game_no: int = Field(ge=1, default=1)
    created_at: str | None = None


class MatchesResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    matches: list[Match]


class Ball(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int | None = None
    match_id: str
    game_no: int = Field(ge=1, default=1)
    seq: int = Field(ge=1)
    innings: InningsNumber
    over_num: int = Field(ge=0)
    ball_in_over: int = Field(ge=0)
    is_legal: bool = True
    runs: int = Field(ge=0)
    extras: int = Field(ge=0, default=0)
    extra_type: ExtraType | None = None
    is_wicket: bool = False
    wicket_type: str | None = None
    batter: str
    bowler: str
    commentary: str | None = None
    created_at: str | None = None


class BallsResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    balls: list[Ball]


class BatterStats(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    runs: int = Field(ge=0, default=0)
    balls: int = Field(ge=0, default=0)
    fours: int = Field(ge=0, default=0)
    sixes: int = Field(ge=0, default=0)
    on_strike: bool = False


class BowlerStats(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    overs: str = "0.0"
    runs: int = Field(ge=0, default=0)
    wickets: int = Field(ge=0, default=0)


class Scoreboard(BaseModel):
    model_config = ConfigDict(extra="ignore")

    match_id: str
    game_no: int = Field(ge=1, default=1)
    team_a: str
    team_b: str
    batting_team: str
    bowling_team: str
    innings: InningsNumber
    runs: int = Field(ge=0, default=0)
    wickets: int = Field(ge=0, le=10, default=0)
    overs: str = "0.0"
    legal_balls: int = Field(ge=0, default=0)
    run_rate: float = Field(ge=0.0, default=0.0)
    target: int | None = None
    required_run_rate: float | None = None
    status: MatchStatus = "live"
    result: str | None = None
    predictions_open: bool = True
    open_prediction_innings: InningsNumber | None = 1
    open_prediction_over: int | None = 0
    last_seq: int = Field(ge=0, default=0)
    batters: list[BatterStats] = Field(default_factory=list)
    bowler: BowlerStats | None = None


# -----------------------------------------------------------------------------
# Predictions & Leaderboard
# -----------------------------------------------------------------------------

class PredictionCreateRequest(BaseModel):
    innings: InningsNumber
    over: int = Field(ge=0)
    bucket: PredictionBucket


class PredictionRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int | None = None
    match_id: str
    game_no: int = Field(ge=1, default=1)
    user_id: str
    innings: InningsNumber
    over_num: int = Field(ge=0)
    bucket: PredictionBucket
    points: int | None = None
    scored: bool = False
    status: PredictionStatus = "pending"
    void_reason: str | None = None
    created_at: str | None = None


class LeaderboardEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")

    rank: int = Field(ge=1)
    user_id: str | None = None
    user_name: str
    points: int = Field(ge=0)
    predictions_scored: int = Field(ge=0, default=0)
    is_self: bool = False


class LeaderboardResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    match_id: str
    leaderboard: list[LeaderboardEntry]


# -----------------------------------------------------------------------------
# Chat & Moderation
# -----------------------------------------------------------------------------

class ChatCreateRequest(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    match_id: str
    user_id: str
    user_name: str
    text: str
    created_at: str


class ChatHistoryResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    match_id: str
    messages: list[ChatMessage]


class InningsSummaryRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")

    match_id: str
    game_no: int = Field(ge=1, default=1)
    innings: InningsNumber
    highlights: dict[str, Any] | list[str]
    created_at: str | None = None


class InningsSummariesResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    match_id: str
    summaries: list[InningsSummaryRecord]


# -----------------------------------------------------------------------------
# Grounded AI Q&A ("Ask")
# -----------------------------------------------------------------------------

class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)


class AskResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    answer: str
    grounded: bool
    model_tier: str | None = None


# -----------------------------------------------------------------------------
# Admin Simulation
# -----------------------------------------------------------------------------

class SimulateResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: Literal["started", "running", "stopped", "ok"]
    match_id: str
    message: str | None = None


class VisitMetricRequest(BaseModel):
    returning: bool = False


class AdminMetricsResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    total_predictions: int = Field(ge=0, default=0)
    unique_predictors: int = Field(ge=0, default=0)
    predictions_per_fan: float = Field(ge=0.0, default=0.0)
    return_visits_today: int = Field(ge=0, default=0)
    return_visits_total: int = Field(ge=0, default=0)


# -----------------------------------------------------------------------------
# WebSocket Events: WS /ws?matchId=<id>&since=<seq>
# -----------------------------------------------------------------------------

class WsBallEvent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Literal["ball"] = "ball"
    match_id: str
    game_no: int = Field(ge=1, default=1)
    seq: int = Field(ge=1)
    innings: InningsNumber
    over_num: int = Field(ge=0)
    ball_in_over: int = Field(ge=0)
    is_legal: bool = True
    runs: int = Field(ge=0)
    extras: int = Field(ge=0, default=0)
    extra_type: ExtraType | None = None
    is_wicket: bool = False
    wicket_type: str | None = None
    batter: str
    bowler: str
    commentary: str | None = None
    created_at: str | None = None
    scoreboard: Scoreboard


class WsCommentaryUpdateEvent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Literal["commentary_update"] = "commentary_update"
    match_id: str
    game_no: int = Field(ge=1, default=1)
    seq: int = Field(ge=1)
    commentary: str


class WsLeaderboardUpdateEvent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Literal["leaderboard_update"] = "leaderboard_update"
    match_id: str
    game_no: int = Field(ge=1, default=1)
    innings: InningsNumber
    over: int = Field(ge=0)
    leaderboard: list[LeaderboardEntry]


class WsInningsSummaryEvent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Literal["innings_summary"] = "innings_summary"
    match_id: str
    game_no: int = Field(ge=1, default=1)
    innings: InningsNumber
    highlights: dict[str, Any] | list[str]


class WsChatMessageEvent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Literal["chat_message"] = "chat_message"
    match_id: str
    id: int
    user_id: str
    user_name: str
    text: str
    created_at: str


class WsScoreboardEvent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Literal["scoreboard"] = "scoreboard"
    match_id: str
    scoreboard: Scoreboard


class WsReplayCompleteEvent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Literal["replay_complete"] = "replay_complete"
    match_id: str
    game_no: int = Field(ge=1, default=1)
    last_seq: int = Field(ge=0, default=0)


class WsErrorEvent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Literal["error"] = "error"
    code: str
    message: str


WsEvent = Annotated[
    Union[
        WsBallEvent,
        WsCommentaryUpdateEvent,
        WsLeaderboardUpdateEvent,
        WsInningsSummaryEvent,
        WsChatMessageEvent,
        WsScoreboardEvent,
        WsReplayCompleteEvent,
        WsErrorEvent,
    ],
    Field(discriminator="type"),
]
