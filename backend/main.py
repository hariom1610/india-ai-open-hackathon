"""Krikbuzz Live FastAPI Backend — REST API, Gap-Free WebSocket & Tiered AI."""

from __future__ import annotations

import asyncio
import logging
import re
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.ai_service import AIService
from backend.auth import AuthService, get_current_user, require_admin
from backend.config import Settings, get_settings
from backend.cricket import compute_match_stats, compute_scoreboard
from backend.llm_limiter import LLMRateLimiter
from backend.redis_hub import RedisHub
from backend.simulator import BallSimulator
from backend.store import DuplicatePredictionError, StoreProtocol, create_store
from shared.contracts import (
    AskRequest,
    AskResponse,
    AuthResponse,
    BallsResponse,
    ChatCreateRequest,
    ChatMessage,
    HealthResponse,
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
    WsBallEvent,
    WsChatMessageEvent,
    WsErrorEvent,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)

_MATCH_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_MAX_SINCE_SEQ = 10_000_000


def create_app(settings_override: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings = settings_override or get_settings()
        store: StoreProtocol = create_store(settings)
        await store.init()

        hub = RedisHub(settings.redis_url)
        await hub.init()

        limiter = LLMRateLimiter(
            small_model=settings.small_model_name,
            mid_model=settings.mid_model_name,
            big_model=settings.big_model_name,
            redis_client=hub.redis_client,
        )
        ai_service = AIService(settings=settings, limiter=limiter)
        auth_service = AuthService(settings=settings, store=store)
        simulator = BallSimulator(
            settings=settings,
            store=store,
            hub=hub,
            ai_service=ai_service,
        )

        app.state.settings = settings
        app.state.store = store
        app.state.hub = hub
        app.state.limiter = limiter
        app.state.ai_service = ai_service
        app.state.auth_service = auth_service
        app.state.simulator = simulator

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
    async def health_quota(request: Request) -> QuotaHealthResponse:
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
        match = await store.get_match(match_id)
        if not match:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")
        balls = await store.get_all_balls(match_id)
        return compute_scoreboard(match, balls)

    @app.get("/api/matches/{match_id}/summaries")
    async def get_match_summaries(match_id: str, request: Request) -> dict[str, Any]:
        store: StoreProtocol = request.app.state.store
        match = await store.get_match(match_id)
        if not match:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")
        summaries = await store.get_innings_summaries(match_id)
        return {"match_id": match_id, "summaries": summaries}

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

        balls = await store.get_all_balls(match_id)
        # Lock predictions once any ball in that (innings, over_num) has been bowled
        # or if that innings has already progressed past the requested over.
        if balls:
            current_innings = balls[-1].innings
            if payload.innings < current_innings:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Prediction locked: innings has already completed.",
                )
            inn_balls = [b for b in balls if b.innings == payload.innings]
            if inn_balls:
                max_over_started = max(b.over_num for b in inn_balls)
                if payload.over <= max_over_started:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Prediction locked: over {payload.over} has already started.",
                    )

        try:
            return await store.create_prediction(
                match_id=match_id,
                user_id=user.id,
                innings=payload.innings,
                over_num=payload.over,
                bucket=payload.bucket,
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
        preds = await store.get_user_predictions(match_id, user.id)
        return {"match_id": match_id, "predictions": preds}

    @app.get("/api/matches/{match_id}/leaderboard", response_model=LeaderboardResponse)
    async def get_leaderboard(match_id: str, request: Request) -> LeaderboardResponse:
        store: StoreProtocol = request.app.state.store
        match = await store.get_match(match_id)
        if not match:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")
        entries = await store.get_leaderboard(match_id)
        return LeaderboardResponse(match_id=match_id, leaderboard=entries)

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

        # Pre-filter + Tier 1 LLM moderation
        is_safe, reason = await ai_service.moderate_chat(text)
        if not is_safe:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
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

    @app.post("/api/matches/{match_id}/ask", response_model=AskResponse)
    async def ask_match(
        match_id: str,
        payload: AskRequest,
        request: Request,
    ) -> AskResponse:
        store: StoreProtocol = request.app.state.store
        ai_service: AIService = request.app.state.ai_service
        match = await store.get_match(match_id)
        if not match:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")

        balls = await store.get_all_balls(match_id)
        stats = compute_match_stats(match, balls)
        return await ai_service.ask_match(payload.question.strip(), stats)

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
            running = simulator.is_running(match_id)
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
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")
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

        client_ip = websocket.client.host if websocket.client else "unknown"
        if ws_conns_by_ip[client_ip] >= settings.ws_max_connections_per_ip:
            err = WsErrorEvent(code="too_many_connections", message="Too many concurrent WebSocket connections.")
            await websocket.send_json(err.model_dump())
            await websocket.close(code=1008)
            return

        match = await store.get_match(match_id)
        if not match:
            err = WsErrorEvent(code="not_found", message=f"Match '{match_id}' not found.")
            await websocket.send_json(err.model_dump())
            await websocket.close(code=1008)
            return

        ws_conns_by_ip[client_ip] += 1
        last_sent_seq = since_seq

        try:
            # Step 1 & 2: Subscribe FIRST and buffer all incoming events into `queue`
            async with hub.subscribe(match_id) as queue:
                # Step 3: Query authoritative store for seq > since ORDER BY seq ASC
                all_balls = await store.get_all_balls(match_id)
                replay_prefix = [b for b in all_balls if b.seq <= since_seq]
                replay_balls = [b for b in all_balls if b.seq > since_seq]

                running_balls = list(replay_prefix)
                for ball in replay_balls:
                    running_balls.append(ball)
                    sb = compute_scoreboard(match, running_balls)
                    ev = WsBallEvent(
                        type="ball",
                        match_id=match_id,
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

                # Step 4: Drain buffered events with strict ball seq dedup
                while not queue.empty():
                    event = queue.get_nowait()
                    if event.get("type") == "ball":
                        ev_seq = int(event.get("seq", 0))
                        if ev_seq <= last_sent_seq:
                            continue
                        last_sent_seq = ev_seq
                    await websocket.send_json(event)

                # Step 5: Stream live events + watch client disconnect / frame size
                async def _recv_guard() -> None:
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

                async def _send_live() -> None:
                    nonlocal last_sent_seq
                    while True:
                        event = await queue.get()
                        if event.get("type") == "ball":
                            ev_seq = int(event.get("seq", 0))
                            if ev_seq <= last_sent_seq:
                                continue
                            last_sent_seq = ev_seq
                        await websocket.send_json(event)

                recv_task = asyncio.create_task(_recv_guard())
                send_task = asyncio.create_task(_send_live())
                try:
                    done, pending = await asyncio.wait(
                        {recv_task, send_task},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for task in pending:
                        task.cancel()
                    await asyncio.gather(*pending, return_exceptions=True)
                    for task in done:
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
            if ws_conns_by_ip[client_ip] <= 1:
                ws_conns_by_ip.pop(client_ip, None)
            else:
                ws_conns_by_ip[client_ip] -= 1

    return app


app = create_app()
