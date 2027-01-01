"""Krikbuzz Live FastAPI Backend — REST API, Gap-Free WebSocket & Tiered AI."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.ai_service import AIService
from backend.auth import AuthService, get_current_user, require_admin
from backend.ball_cache import CurrentGameBallCache
from backend.config import Settings, get_settings
from backend.cricket import (
    MAX_OVERS_PER_INNINGS,
    IncrementalScoreboard,
    compute_match_stats,
    compute_scoreboard,
)
from backend.llm_limiter import LLMRateLimiter
from backend.redis_hub import RedisHub
from backend.simulator import BallSimulator, sanitize_public_leaderboard_entries
from backend.store import DuplicatePredictionError, StoreProtocol, create_store
from shared.contracts import (
    AdminMetricsResponse,
    AskRequest,
    AskResponse,
    AuthResponse,
    BallsResponse,
    ChatCreateRequest,
    ChatMessage,
    HealthResponse,
    LeaderboardEntry,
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
    VisitMetricRequest,
    WsBallEvent,
    WsChatMessageEvent,
    WsErrorEvent,
    WsReplayCompleteEvent,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)

_MATCH_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_MAX_SINCE_SEQ = 10_000_000


def sanitize_ws_event(event: dict[str, Any]) -> dict[str, Any]:
    """Strip private user_ids from public WebSocket leaderboard_update events."""
    if event.get("type") != "leaderboard_update":
        return event
    raw_lb = event.get("leaderboard")
    if not isinstance(raw_lb, list):
        return event
    sanitized_lb = [
        {k: v for k, v in entry.items() if k != "user_id"} | {"is_self": False}
        if isinstance(entry, dict)
        else entry
        for entry in raw_lb
    ]
    return {**event, "leaderboard": sanitized_lb}


async def run_viewer_heartbeat(
    hub: RedisHub,
    match_id: str,
    conn_id: str,
    interval_seconds: float,
    ttl_seconds: int,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Refresh viewer presence on an interval while the WebSocket stays open."""
    while True:
        await sleep_fn(interval_seconds)
        try:
            await hub.register_viewer(match_id, conn_id, ttl_seconds=ttl_seconds)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "Viewer heartbeat refresh failed for match=%s conn=%s: %s",
                match_id,
                conn_id,
                exc,
            )


def _is_trusted_proxy(peer_host: str, trusted_proxies: set[str]) -> bool:
    if not peer_host or not trusted_proxies:
        return False
    if peer_host in trusted_proxies:
        return True
    try:
        peer_ip = ipaddress.ip_address(peer_host)
    except ValueError:
        return False
    for entry in trusted_proxies:
        try:
            if "/" in entry:
                if peer_ip in ipaddress.ip_network(entry, strict=False):
                    return True
            elif peer_ip == ipaddress.ip_address(entry):
                return True
        except ValueError:
            continue
    return False


def resolve_client_ip(
    peer_host: str,
    headers: Mapping[str, str],
    trusted_proxies: set[str],
) -> str:
    """Extract real client IP from proxy headers only when peer is a trusted gateway."""
    if not _is_trusted_proxy(peer_host, trusted_proxies):
        return peer_host or "unknown"

    lower_headers = {k.lower(): v for k, v in headers.items()}
    x_real_ip = lower_headers.get("x-real-ip", "").strip()
    if x_real_ip:
        return x_real_ip

    xff = lower_headers.get("x-forwarded-for", "").strip()
    if xff:
        # Walk from right to left and return the first untrusted hop
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        for hop in reversed(hops):
            if not _is_trusted_proxy(hop, trusted_proxies):
                return hop
        return hops[0]

    return peer_host or "unknown"


async def _load_current_game_balls(
    store: StoreProtocol,
    ball_cache: CurrentGameBallCache,
    match: Any,
    *,
    pre_query_last_seq: int | None = None,
) -> tuple[list[Any], int]:
    """Return (current_game_balls, observed_last_seq) using the in-memory ball cache."""
    observed_last_seq = (
        pre_query_last_seq
        if pre_query_last_seq is not None
        else await store.get_last_seq(match.id)
    )
    cached = ball_cache.get_current_game_balls(
        match.id, match.current_game_no, observed_last_seq
    )
    if cached is not None:
        return cached, observed_last_seq

    version = ball_cache.get_version(match.id)
    balls = await store.get_game_balls(match.id, match.current_game_no)
    ball_cache.set_game_balls(
        match.id,
        match.current_game_no,
        balls,
        expected_version=version,
        observed_last_seq=observed_last_seq,
    )
    return balls, observed_last_seq


def create_app(settings_override: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings = settings_override or get_settings()
        if settings.require_shared_store and (
            settings.should_use_memory_store or not settings.is_postgres_configured
        ):
            raise RuntimeError(
                "Multi-server mode (REQUIRE_SHARED_STORE=true) requires a configured Postgres DATABASE_URL; "
                "memory mode is single-server only."
            )

        store: StoreProtocol = create_store(settings)
        await store.init()

        hub = RedisHub(settings.redis_url)
        await hub.init()
        if settings.require_shared_store and not hub.is_redis_connected:
            await store.close()
            raise RuntimeError(
                "Multi-server mode (REQUIRE_SHARED_STORE=true) requires a reachable Redis server (REDIS_URL)."
            )

        ball_cache = CurrentGameBallCache()
        hub.set_cache_hooks(
            on_event=ball_cache.apply_event,
            on_invalidate=ball_cache.invalidate,
        )

        limiter = LLMRateLimiter(
            small_model=settings.small_model_name,
            mid_model=settings.mid_model_name,
            big_model=settings.big_model_name,
            redis_client=hub.redis_client,
            store=store,
        )
        ai_service = AIService(settings=settings, limiter=limiter)
        auth_service = AuthService(settings=settings, store=store)
        simulator = BallSimulator(
            settings=settings,
            store=store,
            hub=hub,
            ai_service=ai_service,
            ball_cache=ball_cache,
        )

        app.state.settings = settings
        app.state.store = store
        app.state.hub = hub
        app.state.ball_cache = ball_cache
        app.state.limiter = limiter
        app.state.ai_service = ai_service
        app.state.auth_service = auth_service
        app.state.simulator = simulator

        await simulator.recover_unscored_predictions("demo")
        await simulator.recover_completed_match("demo")

        if settings.simulator_auto_start:
            await simulator.start("demo")

        logger.info(
            "Krikbuzz Live backend ready (store=%s, redis=%s, auto_sim=%s)",
            store.mode,
            hub.is_redis_connected,
            settings.simulator_auto_start,
        )
        try:
            yield
        finally:
            await simulator.stop_all()
            await hub.close()
            ball_cache.clear()
            await store.close()

    app = FastAPI(
        title="Krikbuzz Live API",
        version="1.0.0",
        lifespan=lifespan,
    )

    init_settings = settings_override or get_settings()
    ws_conns_by_ip: dict[str, int] = defaultdict(int)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=init_settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Accept"],
    )

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), geolocation=(), microphone=(self)")
        return response

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled exception on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error."},
        )

    # ------------------------------------------------------------------
    # Health & AI Quota
    # ------------------------------------------------------------------

    @app.get("/api/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(status="ok")

    @app.get("/api/health/quota", response_model=QuotaHealthResponse)
    async def health_quota(
        request: Request,
        _admin: UserProfile = Depends(require_admin),
    ) -> QuotaHealthResponse:
        limiter: LLMRateLimiter = request.app.state.limiter
        return await limiter.get_quota_snapshot()

    # ------------------------------------------------------------------
    # Auth (always enforces 'fan' role on signup; role fetched from profiles)
    # ------------------------------------------------------------------

    @app.post("/api/auth/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
    async def auth_signup(payload: SignupRequest, request: Request) -> AuthResponse:
        auth_service: AuthService = request.app.state.auth_service
        return await auth_service.signup(payload)

    @app.post("/api/auth/login", response_model=AuthResponse)
    async def auth_login(payload: LoginRequest, request: Request) -> AuthResponse:
        auth_service: AuthService = request.app.state.auth_service
        return await auth_service.login(payload)

    # ------------------------------------------------------------------
    # Matches, Balls & Scoreboard
    # ------------------------------------------------------------------

    @app.get("/api/matches", response_model=MatchesResponse)
    async def list_matches(request: Request) -> MatchesResponse:
        store: StoreProtocol = request.app.state.store
        matches = await store.list_matches()
        return MatchesResponse(matches=matches)

    @app.get("/api/matches/{match_id}/balls", response_model=BallsResponse)
    async def get_match_balls(
        match_id: str,
        request: Request,
        since: int = Query(default=0, ge=0),
    ) -> BallsResponse:
        store: StoreProtocol = request.app.state.store
        match = await store.get_match(match_id)
        if not match:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")
        balls = await store.get_balls_since(match_id, since)
        return BallsResponse(balls=balls)

    @app.get("/api/matches/{match_id}/scoreboard", response_model=Scoreboard)
    async def get_match_scoreboard(match_id: str, request: Request) -> Scoreboard:
        store: StoreProtocol = request.app.state.store
        ball_cache: CurrentGameBallCache = request.app.state.ball_cache
        match = await store.get_match(match_id)
        if not match:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")
        balls, last_seq = await _load_current_game_balls(store, ball_cache, match)
        return compute_scoreboard(match, balls, last_seq_override=last_seq)

    @app.get("/api/matches/{match_id}/summaries")
    async def get_match_summaries(match_id: str, request: Request) -> dict[str, Any]:
        store: StoreProtocol = request.app.state.store
        match = await store.get_match(match_id)
        if not match:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")
        summaries = await store.get_innings_summaries(
            match_id, game_no=match.current_game_no
        )
        sanitized = []
        for s in summaries:
            hl = s.get("highlights")
            if isinstance(hl, dict):
                hl = {k: v for k, v in hl.items() if k != "model_tier"}
            sanitized.append({**s, "highlights": hl})
        return {"match_id": match_id, "summaries": sanitized}

    # ------------------------------------------------------------------
    # Predictions & Leaderboard
    # ------------------------------------------------------------------

    @app.post(
        "/api/matches/{match_id}/predictions",
        response_model=PredictionRecord,
        status_code=status.HTTP_201_CREATED,
    )
    async def create_prediction(
        match_id: str,
        payload: PredictionCreateRequest,
        request: Request,
        user: UserProfile = Depends(get_current_user),
    ) -> PredictionRecord:
        store: StoreProtocol = request.app.state.store
        match = await store.get_match(match_id)
        if not match:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")
        if payload.over >= MAX_OVERS_PER_INNINGS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Over must be between 0 and {MAX_OVERS_PER_INNINGS - 1}.",
            )

        ball_cache: CurrentGameBallCache = request.app.state.ball_cache
        balls, _ = await _load_current_game_balls(store, ball_cache, match)
        scoreboard = compute_scoreboard(match, balls)
        if match.status == "completed" or scoreboard.status == "completed":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Prediction locked: match has already completed.",
            )

        open_innings = scoreboard.open_prediction_innings
        open_over = scoreboard.open_prediction_over
        if (
            not scoreboard.predictions_open
            or open_innings is None
            or open_over is None
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Predictions are closed for this match.",
            )

        if payload.innings < open_innings:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Prediction locked: innings has already completed.",
            )
        if payload.innings == open_innings and payload.over < open_over:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Prediction locked: over {payload.over} has already started.",
            )
        if payload.innings != open_innings or payload.over != open_over:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Only Innings {open_innings}, Over {open_over} is open for prediction right now.",
            )

        try:
            return await store.create_prediction(
                match_id=match_id,
                user_id=user.id,
                innings=payload.innings,
                over_num=payload.over,
                bucket=payload.bucket,
                game_no=match.current_game_no,
            )
        except DuplicatePredictionError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="You have already submitted a prediction for this over.",
            ) from exc

    @app.get("/api/matches/{match_id}/predictions/me")
    async def get_my_predictions(
        match_id: str,
        request: Request,
        user: UserProfile = Depends(get_current_user),
    ) -> dict[str, Any]:
        store: StoreProtocol = request.app.state.store
        match = await store.get_match(match_id)
        if not match:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")
        preds = await store.get_user_predictions(
            match_id, user.id, game_no=match.current_game_no
        )
        return {"match_id": match_id, "predictions": preds}

    async def _sanitize_public_leaderboard(
        entries: list[LeaderboardEntry], request: Request
    ) -> list[LeaderboardEntry]:
        current_user_id: str | None = None
        auth_header = request.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            try:
                u = await request.app.state.auth_service.verify_token(auth_header[7:].strip())
                current_user_id = u.id
            except HTTPException:
                pass
        return sanitize_public_leaderboard_entries(entries, current_user_id=current_user_id)

    @app.get("/api/leaderboard", response_model=LeaderboardResponse, response_model_exclude_none=True)
    async def get_all_time_leaderboard(request: Request) -> LeaderboardResponse:
        store: StoreProtocol = request.app.state.store
        entries = await store.get_all_time_leaderboard()
        sanitized = await _sanitize_public_leaderboard(entries, request)
        return LeaderboardResponse(match_id="all", leaderboard=sanitized)

    @app.get("/api/matches/{match_id}/leaderboard", response_model=LeaderboardResponse, response_model_exclude_none=True)
    async def get_leaderboard(match_id: str, request: Request) -> LeaderboardResponse:
        store: StoreProtocol = request.app.state.store
        match = await store.get_match(match_id)
        if not match:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")
        entries = await store.get_leaderboard(match_id, game_no=match.current_game_no)
        sanitized = await _sanitize_public_leaderboard(entries, request)
        return LeaderboardResponse(match_id=match_id, leaderboard=sanitized)

    # ------------------------------------------------------------------
    # Privacy-minimal Metrics (stored in Postgres, rate-limited)
    # ------------------------------------------------------------------

    @app.post("/api/metrics/visit")
    async def record_visit_metric(
        payload: VisitMetricRequest,
        request: Request,
    ) -> dict[str, str]:
        store: StoreProtocol = request.app.state.store
        hub: RedisHub = request.app.state.hub
        settings: Settings = request.app.state.settings
        client_ip = resolve_client_ip(
            peer_host=request.client.host if request.client else "unknown",
            headers=request.headers,
            trusted_proxies=settings.trusted_proxies_set,
        )
        allowed, _, retry_ms = await hub.check_rate_limit(
            key=f"rl:visit:{client_ip}",
            max_requests=10,
            window_seconds=60,
        )
        if not allowed:
            return JSONResponse(  # type: ignore[return-value]
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={"detail": "Too many visit metric updates."},
                headers={"Retry-After": str(max(1, (retry_ms + 999) // 1000))},
            )
        await store.record_visit(returning=bool(payload.returning))
        return {"status": "ok"}

    @app.get("/api/admin/metrics", response_model=AdminMetricsResponse)
    async def get_admin_metrics(
        request: Request,
        _admin: UserProfile = Depends(require_admin),
    ) -> AdminMetricsResponse:
        store: StoreProtocol = request.app.state.store
        data = await store.get_admin_metrics()
        return AdminMetricsResponse(**data)

    # ------------------------------------------------------------------
    # Fan Chat (Rate Limit 5/10s -> 429, Moderation -> 422)
    # ------------------------------------------------------------------

    @app.get("/api/matches/{match_id}/chat")
    async def get_chat_messages(
        match_id: str,
        request: Request,
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        store: StoreProtocol = request.app.state.store
        match = await store.get_match(match_id)
        if not match:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")
        messages = await store.get_recent_chat_messages(match_id, limit=limit)
        return {"match_id": match_id, "messages": messages}

    @app.post(
        "/api/matches/{match_id}/chat",
        response_model=ChatMessage,
        status_code=status.HTTP_201_CREATED,
    )
    async def post_chat_message(
        match_id: str,
        payload: ChatCreateRequest,
        request: Request,
        user: UserProfile = Depends(get_current_user),
    ) -> ChatMessage:
        store: StoreProtocol = request.app.state.store
        hub: RedisHub = request.app.state.hub
        ai_service: AIService = request.app.state.ai_service
        settings: Settings = request.app.state.settings

        match = await store.get_match(match_id)
        if not match:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")

        text = payload.text.strip()
        if not text:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Chat message cannot be empty.",
            )

        # Redis sliding-window rate limiter: 5 messages / 10 seconds per user
        rl_key = f"rl:chat:{match_id}:{user.id}"
        allowed, _, retry_ms = await hub.check_rate_limit(
            key=rl_key,
            max_requests=settings.chat_rate_limit_count,
            window_seconds=settings.chat_rate_limit_window_seconds,
        )
        if not allowed:
            retry_after_sec = max(1, (retry_ms + 999) // 1000)
            return JSONResponse(  # type: ignore[return-value]
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={
                    "detail": f"Rate limit exceeded: max {settings.chat_rate_limit_count} messages per {settings.chat_rate_limit_window_seconds}s."
                },
                headers={"Retry-After": str(retry_after_sec)},
            )

        # Pre-filter + Tier 1/2 LLM moderation
        is_safe, reason = await ai_service.moderate_chat(text)
        if not is_safe:
            if reason and "temporarily unavailable" in reason.lower():
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=reason,
                )
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=reason or "Message blocked by moderation policy.",
            )

        msg = await store.add_chat_message(
            match_id=match_id,
            user_id=user.id,
            user_name=user.name,
            text=text,
        )
        ws_ev = WsChatMessageEvent(
            type="chat_message",
            match_id=match_id,
            id=msg.id,
            user_id=msg.user_id,
            user_name=msg.user_name,
            text=msg.text,
            created_at=msg.created_at,
        )
        await hub.publish_event(match_id, ws_ev.model_dump())
        return msg

    # ------------------------------------------------------------------
    # Grounded AI Q&A ("Ask the Match")
    # ------------------------------------------------------------------

    @app.post("/api/matches/{match_id}/ask", response_model=AskResponse, response_model_exclude_none=True)
    async def ask_match(
        match_id: str,
        payload: AskRequest,
        request: Request,
    ) -> AskResponse:
        store: StoreProtocol = request.app.state.store
        hub: RedisHub = request.app.state.hub
        ai_service: AIService = request.app.state.ai_service
        auth_service: AuthService = request.app.state.auth_service
        settings: Settings = request.app.state.settings
        match = await store.get_match(match_id)
        if not match:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")

        # Rate-limit per authenticated user ID when available, else trusted client IP
        rl_subject = resolve_client_ip(
            peer_host=request.client.host if request.client else "unknown",
            headers=request.headers,
            trusted_proxies=settings.trusted_proxies_set,
        )
        auth_header = request.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            try:
                user = await auth_service.verify_token(auth_header[7:].strip())
                rl_subject = f"user:{user.id}"
            except HTTPException:
                pass

        rl_key = f"rl:ask:{match_id}:{rl_subject}"
        allowed, _, retry_ms = await hub.check_rate_limit(
            key=rl_key,
            max_requests=settings.ask_rate_limit_count,
            window_seconds=settings.ask_rate_limit_window_seconds,
        )
        if not allowed:
            retry_after_sec = max(1, (retry_ms + 999) // 1000)
            return JSONResponse(  # type: ignore[return-value]
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={
                    "detail": f"Rate limit exceeded: max {settings.ask_rate_limit_count} questions per {settings.ask_rate_limit_window_seconds}s."
                },
                headers={"Retry-After": str(retry_after_sec)},
            )

        ball_cache: CurrentGameBallCache = request.app.state.ball_cache
        balls, _ = await _load_current_game_balls(store, ball_cache, match)
        stats = compute_match_stats(match, balls)
        res = await ai_service.ask_match(payload.question.strip(), stats)
        return AskResponse(answer=res.answer, grounded=res.grounded, model_tier=None)

    # ------------------------------------------------------------------
    # Admin Simulation Control
    # ------------------------------------------------------------------

    @app.post("/api/matches/{match_id}/simulate", response_model=SimulateResponse)
    async def simulate_match(
        match_id: str,
        request: Request,
        _admin: UserProfile = Depends(require_admin),
    ) -> SimulateResponse:
        store: StoreProtocol = request.app.state.store
        simulator: BallSimulator = request.app.state.simulator
        match = await store.get_match(match_id)
        if not match:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")

        payload: dict[str, Any] = {}
        try:
            raw_body = await request.body()
            if raw_body:
                import json

                parsed = json.loads(raw_body)
                if isinstance(parsed, dict):
                    payload = parsed
        except Exception:
            payload = {}

        action = str(payload.get("action") or "").strip().lower()
        outcome = str(payload.get("outcome") or "").strip().upper()

        if action == "stop":
            stopped = await simulator.stop(match_id)
            return SimulateResponse(
                status="stopped",
                match_id=match_id,
                message=(
                    "Ball simulator stopped."
                    if stopped
                    else "Simulator was already stopped."
                ),
            )

        if action == "status":
            running = await simulator.is_running_shared(match_id)
            return SimulateResponse(
                status="running" if running else "stopped",
                match_id=match_id,
                message=(
                    "Simulator is actively emitting deliveries."
                    if running
                    else "Simulator is currently paused."
                ),
            )

        if outcome in ("0", "1", "2", "3", "4", "6", "W"):
            ev = await simulator.emit_single_ball(match_id, forced_outcome=outcome)
            if ev is None:
                if await store.get_match(match_id) is None:
                    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Simulator is busy emitting another delivery. Please retry.",
                )
            label = "Wicket (W)" if outcome == "W" else f"{outcome} run(s)"
            return SimulateResponse(
                status="ok",
                match_id=match_id,
                message=f"Simulated {label}: {ev.bowler} to {ev.batter} ({ev.over_num}.{ev.ball_in_over}) — {ev.scoreboard.runs}/{ev.scoreboard.wickets}.",
            )

        started = await simulator.start(match_id)
        if not started:
            return SimulateResponse(
                status="running",
                match_id=match_id,
                message="Simulator is already running for this match.",
            )
        return SimulateResponse(
            status="started",
            match_id=match_id,
            message="Ball simulator started — live deliveries are now streaming.",
        )

    # ------------------------------------------------------------------
    # Gap-Free WebSocket: WS /ws?matchId=<id>&since=<seq>
    # Protocol: subscribe -> buffer -> DB query seq > since -> drain -> live dedup
    # ------------------------------------------------------------------

    @app.websocket("/ws")
    async def websocket_endpoint(
        websocket: WebSocket,
        matchId: str | None = Query(default=None),
        since: str = Query(default="0"),
    ) -> None:
        await websocket.accept()
        settings: Settings = websocket.app.state.settings
        store: StoreProtocol = websocket.app.state.store
        hub: RedisHub = websocket.app.state.hub
        ball_cache: CurrentGameBallCache = websocket.app.state.ball_cache

        if not matchId or not _MATCH_ID_RE.match(matchId.strip()):
            err = WsErrorEvent(code="invalid_match_id", message="matchId must be 1-64 alphanumeric, dash, or underscore characters.")
            await websocket.send_json(err.model_dump())
            await websocket.close(code=1008)
            return

        match_id = matchId.strip()
        since_raw = since.strip()
        if len(since_raw) > 10 or not since_raw.isdigit():
            err = WsErrorEvent(code="invalid_since", message="since must be a non-negative integer.")
            await websocket.send_json(err.model_dump())
            await websocket.close(code=1008)
            return
        since_seq = int(since_raw)
        if since_seq < 0 or since_seq > _MAX_SINCE_SEQ:
            err = WsErrorEvent(code="invalid_since", message="since is out of allowed range.")
            await websocket.send_json(err.model_dump())
            await websocket.close(code=1008)
            return

        peer_host = websocket.client.host if websocket.client else "unknown"
        client_ip = resolve_client_ip(
            peer_host=peer_host,
            headers=websocket.headers,
            trusted_proxies=settings.trusted_proxies_set,
        )
        if ws_conns_by_ip[client_ip] >= settings.ws_max_connections_per_ip:
            err = WsErrorEvent(code="too_many_connections", message="Too many concurrent WebSocket connections.")
            await websocket.send_json(err.model_dump())
            await websocket.close(code=1008)
            return

        ws_conns_by_ip[client_ip] += 1
        viewer_conn_id = f"ws-{uuid.uuid4().hex[:12]}"
        registered_viewer = False
        heartbeat_task: asyncio.Task[None] | None = None
        last_sent_seq = since_seq

        try:
            match = await store.get_match(match_id)
            if not match:
                err = WsErrorEvent(code="not_found", message=f"Match '{match_id}' not found.")
                await websocket.send_json(err.model_dump())
                await websocket.close(code=1008)
                return

            viewer_ttl = settings.viewer_ttl_seconds
            heartbeat_interval = settings.viewer_heartbeat_interval_seconds
            heartbeat_sleep = getattr(
                websocket.app.state, "viewer_heartbeat_sleep", asyncio.sleep
            )
            await hub.register_viewer(match_id, viewer_conn_id, ttl_seconds=viewer_ttl)
            registered_viewer = True
            heartbeat_task = asyncio.create_task(
                run_viewer_heartbeat(
                    hub=hub,
                    match_id=match_id,
                    conn_id=viewer_conn_id,
                    interval_seconds=heartbeat_interval,
                    ttl_seconds=viewer_ttl,
                    sleep_fn=heartbeat_sleep,
                )
            )
            # Step 1 & 2: Subscribe FIRST and buffer all incoming events into `queue`
            async with hub.subscribe(match_id) as queue:
                # Step 3: Query authoritative store.
                # since=0 replays the current game only; since>0 replays every retained ball after since.
                current_match = await store.get_match(match_id) or match
                pre_query_last_seq = await store.get_last_seq(match_id)

                async def _send_ball_event(ball: Any, sb: Scoreboard) -> None:
                    nonlocal last_sent_seq
                    ev = WsBallEvent(
                        type="ball",
                        match_id=match_id,
                        game_no=ball.game_no,
                        seq=ball.seq,
                        innings=ball.innings,
                        over_num=ball.over_num,
                        ball_in_over=ball.ball_in_over,
                        is_legal=ball.is_legal,
                        runs=ball.runs,
                        extras=ball.extras,
                        extra_type=ball.extra_type,
                        is_wicket=ball.is_wicket,
                        wicket_type=ball.wicket_type,
                        batter=ball.batter,
                        bowler=ball.bowler,
                        commentary=ball.commentary,
                        created_at=ball.created_at,
                        scoreboard=sb,
                    )
                    await websocket.send_json(ev.model_dump())
                    last_sent_seq = max(last_sent_seq, ball.seq)

                async def _replay_with_incremental_scoreboard(
                    match_obj: Any,
                    prefix_balls: list[Any],
                    balls_to_send: list[Any],
                ) -> None:
                    trackers_by_game: dict[int, IncrementalScoreboard] = {}

                    def _tracker_for(game_no: int) -> IncrementalScoreboard:
                        tracker = trackers_by_game.get(game_no)
                        if tracker is None:
                            tracker = IncrementalScoreboard(match_obj, game_no=game_no)
                            trackers_by_game[game_no] = tracker
                        return tracker

                    for b in prefix_balls:
                        _tracker_for(b.game_no).apply_ball(b)
                    for ball in balls_to_send:
                        tracker = _tracker_for(ball.game_no)
                        tracker.apply_ball(ball)
                        sb = tracker.snapshot(last_seq_override=ball.seq)
                        await _send_ball_event(ball, sb)

                if since_seq == 0:
                    replay_balls, _ = await _load_current_game_balls(
                        store,
                        ball_cache,
                        current_match,
                        pre_query_last_seq=pre_query_last_seq,
                    )
                    tracker = IncrementalScoreboard(
                        current_match, game_no=current_match.current_game_no
                    )
                    for ball in replay_balls:
                        tracker.apply_ball(ball)
                        await _send_ball_event(
                            ball, tracker.snapshot(last_seq_override=ball.seq)
                        )
                    if not replay_balls:
                        last_sent_seq = max(last_sent_seq, pre_query_last_seq)
                else:
                    covered = ball_cache.get_balls_since_if_covered(
                        match_id,
                        current_match.current_game_no,
                        pre_query_last_seq,
                        since_seq,
                    )
                    if covered is not None:
                        prefix_balls, replay_balls = covered
                    else:
                        version = ball_cache.get_version(match_id)
                        all_balls = await store.get_balls_since(match_id, 0)
                        ball_cache.set_game_balls(
                            match_id,
                            current_match.current_game_no,
                            all_balls,
                            expected_version=version,
                            observed_last_seq=pre_query_last_seq,
                        )
                        prefix_balls = []
                        replay_balls = []
                        for b in all_balls:
                            if b.seq <= since_seq:
                                prefix_balls.append(b)
                            else:
                                replay_balls.append(b)
                    await _replay_with_incremental_scoreboard(
                        current_match, prefix_balls, replay_balls
                    )

                async def _resync_from_store(reason: str = "") -> None:
                    if reason == "redis_reconnected":
                        ball_cache.invalidate(match_id)
                    resync_match = await store.get_match(match_id) or current_match
                    version = ball_cache.get_version(match_id)
                    resync_last_seq = await store.get_last_seq(match_id)
                    all_current = await store.get_balls_since(match_id, 0)
                    ball_cache.set_game_balls(
                        match_id,
                        resync_match.current_game_no,
                        all_current,
                        expected_version=version,
                        observed_last_seq=resync_last_seq,
                    )
                    prefix: list[Any] = []
                    missing: list[Any] = []
                    for b in all_current:
                        if b.seq <= last_sent_seq:
                            prefix.append(b)
                        else:
                            missing.append(b)
                    await _replay_with_incremental_scoreboard(
                        resync_match, prefix, missing
                    )

                # Step 4: Drain buffered events with strict ball seq dedup
                while not queue.empty():
                    event = queue.get_nowait()
                    if event.get("type") == "_resync":
                        await _resync_from_store(str(event.get("reason") or ""))
                        continue
                    if event.get("type") == "ball":
                        ev_seq = int(event.get("seq", 0))
                        if ev_seq <= last_sent_seq:
                            continue
                        last_sent_seq = ev_seq
                    await websocket.send_json(sanitize_ws_event(event))

                # Signal end of replay/buffer drain so clients only animate
                # and trigger alerts for genuine live events arriving afterward.
                replay_done = WsReplayCompleteEvent(
                    type="replay_complete",
                    match_id=match_id,
                    game_no=current_match.current_game_no,
                    last_seq=last_sent_seq,
                )
                await websocket.send_json(replay_done.model_dump())

                # Step 5: Stream live events + watch client disconnect / frame size
                async def _recv_guard() -> None:
                    try:
                        while True:
                            msg = await websocket.receive_text()
                            if len(msg.encode("utf-8")) > settings.max_ws_message_bytes:
                                err_ev = WsErrorEvent(
                                    code="message_too_large",
                                    message="Incoming WebSocket frame exceeds max allowed size.",
                                )
                                await websocket.send_json(err_ev.model_dump())
                                await websocket.close(code=1009)
                                return
                    except WebSocketDisconnect:
                        return

                async def _send_live() -> None:
                    nonlocal last_sent_seq
                    try:
                        while True:
                            event = await queue.get()
                            if event.get("type") == "_resync":
                                await _resync_from_store(str(event.get("reason") or ""))
                                continue
                            if event.get("type") == "ball":
                                ev_seq = int(event.get("seq", 0))
                                if ev_seq <= last_sent_seq:
                                    continue
                                last_sent_seq = ev_seq
                            await websocket.send_json(sanitize_ws_event(event))
                    except WebSocketDisconnect:
                        return

                recv_task = asyncio.create_task(_recv_guard())
                send_task = asyncio.create_task(_send_live())
                try:
                    done, pending = await asyncio.wait(
                        {recv_task, send_task},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for task in pending:
                        task.cancel()
                    if pending:
                        await asyncio.wait(pending)
                    for task in done:
                        if task.cancelled():
                            continue
                        exc = task.exception()
                        if exc and not isinstance(exc, (WebSocketDisconnect, asyncio.CancelledError)):
                            raise exc
                finally:
                    for t in (recv_task, send_task):
                        if not t.done():
                            t.cancel()
        except WebSocketDisconnect:
            return
        except Exception as exc:
            logger.debug("WebSocket closed for %s: %s", match_id, exc)
            try:
                await websocket.close()
            except Exception:
                pass
        finally:
            if heartbeat_task is not None:
                if not heartbeat_task.done():
                    heartbeat_task.cancel()
                try:
                    await heartbeat_task
                except asyncio.CancelledError:
                    pass
                except Exception as exc:
                    logger.debug(
                        "Viewer heartbeat task ended with error for %s (%s): %s",
                        match_id,
                        viewer_conn_id,
                        exc,
                    )
            if registered_viewer:
                await hub.remove_viewer(match_id, viewer_conn_id)
            if ws_conns_by_ip[client_ip] <= 1:
                ws_conns_by_ip.pop(client_ip, None)
            else:
                ws_conns_by_ip[client_ip] -= 1

    return app


app = create_app()
