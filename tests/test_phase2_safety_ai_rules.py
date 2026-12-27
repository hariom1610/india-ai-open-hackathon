"""Phase 2 reproduction tests for Safety, AI, and Game Rules."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend.ai_service import AIService
from backend.config import Settings
from backend.cricket import MAX_OVERS_PER_INNINGS, compute_scoreboard
from backend.llm_limiter import LLMRateLimiter
from backend.main import create_app
from backend.redis_hub import RedisHub
from backend.simulator import BallSimulator
from backend.store import MemoryStore
from shared.contracts import Ball, Match

TEST_ADMIN_EMAIL = "qa-admin@example.com"
TEST_ADMIN_PASSWORD = "AdminQaPassword123!"
TEST_FAN_PASSWORD = "FanQaPassword123!"


def _make_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "storage_mode": "memory",
        "use_memory_store": True,
        "redis_url": "redis://127.0.0.1:6399/0",
        "gemini_api_key": "",
        "simulator_auto_start": False,
        "simulator_interval_seconds": 1.0,
        "admin_email": TEST_ADMIN_EMAIL,
        "admin_password": TEST_ADMIN_PASSWORD,
        "chat_rate_limit_count": 5,
        "chat_rate_limit_window_seconds": 10,
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def _run_async(coro):
    return asyncio.run(coro)


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# 1. Moderation fail-closed when AI unavailable or out of quota
# ---------------------------------------------------------------------------


def test_p2_1_moderation_holds_or_rejects_when_ai_unavailable():
    async def scenario():
        settings = _make_settings(gemini_api_key="fake-key-for-test")
        limiter = LLMRateLimiter()
        ai = AIService(settings=settings, limiter=limiter)
        # Simulate AI unavailable / exhausted returning (None, None)
        async def fake_call_tier(*args, **kwargs):
            return None, None
        ai._call_tier = fake_call_tier  # type: ignore[method-assign]

        allowed, reason = await ai.moderate_chat("Great match today!")
        assert allowed is False, "Message must NOT be posted when AI moderation is unavailable/out of quota"
        assert reason is not None and reason.strip() != ""

    _run_async(scenario())


# ---------------------------------------------------------------------------
# 2. AI commentary only for fours, sixes, wickets, and over ends
# ---------------------------------------------------------------------------


def test_p2_2_ai_commentary_only_for_key_events():
    async def scenario():
        settings = _make_settings(gemini_api_key="fake-key-for-test")
        limiter = LLMRateLimiter()
        ai = AIService(settings=settings, limiter=limiter)

        calls: list[str] = []

        async def spy_call_tier(tier, *args, **kwargs):
            calls.append(tier)
            return "AI commentary line!", tier

        ai._call_tier = spy_call_tier  # type: ignore[method-assign]

        dot_ball = Ball(
            match_id="demo", seq=1, innings=1, over_num=0, ball_in_over=1,
            is_legal=True, runs=0, batter="R. Sharma", bowler="M. Starc",
        )
        single = Ball(
            match_id="demo", seq=2, innings=1, over_num=0, ball_in_over=2,
            is_legal=True, runs=1, batter="R. Sharma", bowler="M. Starc",
        )
        four = Ball(
            match_id="demo", seq=3, innings=1, over_num=0, ball_in_over=3,
            is_legal=True, runs=4, batter="R. Sharma", bowler="M. Starc",
        )
        six = Ball(
            match_id="demo", seq=4, innings=1, over_num=0, ball_in_over=4,
            is_legal=True, runs=6, batter="R. Sharma", bowler="M. Starc",
        )
        wicket = Ball(
            match_id="demo", seq=5, innings=1, over_num=0, ball_in_over=5,
            is_legal=True, runs=0, is_wicket=True, wicket_type="bowled",
            batter="R. Sharma", bowler="M. Starc",
        )
        over_end_dot = Ball(
            match_id="demo", seq=6, innings=1, over_num=0, ball_in_over=6,
            is_legal=True, runs=0, batter="V. Kohli", bowler="M. Starc",
        )

        # Dot and single (mid-over) must NOT call LLM
        await ai.generate_commentary(dot_ball, over_completed=False)
        await ai.generate_commentary(single, over_completed=False)
        assert len(calls) == 0, f"Expected 0 LLM calls for dot/single, got {calls}"

        # 4, 6, wicket, and over end DO call LLM
        await ai.generate_commentary(four, over_completed=False)
        await ai.generate_commentary(six, over_completed=False)
        await ai.generate_commentary(wicket, over_completed=False)
        await ai.generate_commentary(over_end_dot, over_completed=True)
        assert len(calls) == 4, f"Expected 4 LLM calls for 4/6/W/over-end, got {calls}"

    _run_async(scenario())


# ---------------------------------------------------------------------------
# 3. AI fallback behavior matches ARCHITECTURE.md (Tier 1 -> Tier 2 overflow)
# ---------------------------------------------------------------------------


def test_p2_3_commentary_and_moderation_cascade_tier1_to_tier2():
    async def scenario():
        settings = _make_settings(gemini_api_key="fake-key-for-test")
        limiter = LLMRateLimiter()
        ai = AIService(settings=settings, limiter=limiter)

        tried_tiers: list[str] = []

        async def tier2_only(tier, *args, **kwargs):
            tried_tiers.append(tier)
            if tier == "tier2":
                return '{"allow":true}', "tier2"
            return None, None

        ai._call_tier = tier2_only  # type: ignore[method-assign]

        allowed, _ = await ai.moderate_chat("Nice cover drive!")
        assert allowed is True
        assert tried_tiers == ["tier1", "tier2"], f"Expected Tier 1 -> Tier 2 cascade, got {tried_tiers}"

        tried_tiers.clear()

        async def tier2_commentary(tier, *args, **kwargs):
            tried_tiers.append(tier)
            if tier == "tier2":
                return "Tier 2 commentary on the six!", "tier2"
            return None, None

        ai._call_tier = tier2_commentary  # type: ignore[method-assign]
        six = Ball(
            match_id="demo", seq=1, innings=1, over_num=0, ball_in_over=1,
            is_legal=True, runs=6, batter="R. Sharma", bowler="M. Starc",
        )
        text = await ai.generate_commentary(six, over_completed=False)
        assert text == "Tier 2 commentary on the six!"
        assert tried_tiers == ["tier1", "tier2"], f"Expected Tier 1 -> Tier 2 cascade, got {tried_tiers}"

    _run_async(scenario())


# ---------------------------------------------------------------------------
# 4. Rate-limit Ask the Match per user or IP
# ---------------------------------------------------------------------------


def test_p2_4_ask_match_is_rate_limited():
    async def scenario():
        settings = _make_settings(ask_rate_limit_count=3, ask_rate_limit_window_seconds=60)
        app = create_app(settings_override=settings)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                for i in range(3):
                    r = await client.post("/api/matches/demo/ask", json={"question": f"Score check {i}?"})
                    assert r.status_code == 200
                r4 = await client.post("/api/matches/demo/ask", json={"question": "One too many?"})
                assert r4.status_code == 429
                assert "Retry-After" in r4.headers

    _run_async(scenario())


# ---------------------------------------------------------------------------
# 5. AI quota endpoint is admin-only
# ---------------------------------------------------------------------------


def test_p2_5_quota_endpoint_is_admin_only():
    async def scenario():
        settings = _make_settings()
        app = create_app(settings_override=settings)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # Unauthenticated -> 401
                r_unauth = await client.get("/api/health/quota")
                assert r_unauth.status_code == 401

                # Fan -> 403
                fan = await client.post(
                    "/api/auth/signup",
                    json={"email": "qfan@example.com", "password": TEST_FAN_PASSWORD, "name": "Fan"},
                )
                r_fan = await client.get("/api/health/quota", headers=_auth_header(fan.json()["token"]))
                assert r_fan.status_code == 403

                # Admin -> 200
                admin = await client.post(
                    "/api/auth/login",
                    json={"email": TEST_ADMIN_EMAIL, "password": TEST_ADMIN_PASSWORD},
                )
                r_admin = await client.get("/api/health/quota", headers=_auth_header(admin.json()["token"]))
                assert r_admin.status_code == 200
                assert "tiers" in r_admin.json()

    _run_async(scenario())


# ---------------------------------------------------------------------------
# 6. Score predictions on mid-over innings end & recover unscored on restart
# ---------------------------------------------------------------------------


def test_p2_6_recover_unscored_predictions_after_restart():
    async def scenario():
        settings = _make_settings()
        store = MemoryStore()
        await store.init()
        hub = RedisHub("")
        ai = AIService(settings=settings, limiter=LLMRateLimiter())
        sim = BallSimulator(settings=settings, store=store, hub=hub, ai_service=ai)

        user = await store.create_local_user("rec@example.com", TEST_FAN_PASSWORD, "Recover Fan", "fan")
        await store.create_prediction("demo", user.id, 1, 0, "0-5")

        # Simulate innings ending mid-over (only 3 balls bowled, 3 runs -> "0-5") with 10 wickets
        for i in range(1, 11):
            await store.append_ball(
                match_id="demo", innings=1, over_num=0, ball_in_over=min(i, 6),
                is_legal=True, runs=0, extras=0, extra_type=None,
                is_wicket=True, wicket_type="bowled", batter=f"B{i}", bowler="M. Starc",
            )

        assert hasattr(sim, "recover_unscored_predictions"), "BallSimulator must recover unscored predictions"
        scored_count = await sim.recover_unscored_predictions("demo")
        assert scored_count == 1
        preds = await store.get_user_predictions("demo", user.id)
        assert preds[0].scored is True
        assert preds[0].points == 10

    _run_async(scenario())


# ---------------------------------------------------------------------------
# 7. Reject predictions for overs or innings that can't be played
# ---------------------------------------------------------------------------


def test_p2_7_reject_unplayable_over_and_completed_match_predictions():
    async def scenario():
        settings = _make_settings()
        app = create_app(settings_override=settings)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                fan = await client.post(
                    "/api/auth/signup",
                    json={"email": "pfan@example.com", "password": TEST_FAN_PASSWORD, "name": "Pred Fan"},
                )
                tok = fan.json()["token"]

                # Over >= MAX_OVERS_PER_INNINGS (20) must be rejected
                r_high = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth_header(tok),
                    json={"innings": 1, "over": MAX_OVERS_PER_INNINGS, "bucket": "6-10"},
                )
                assert r_high.status_code in (400, 422, 409)

                # Completed match predictions must be rejected
                await app.state.store.update_match_state("demo", "completed", 2)
                r_done = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth_header(tok),
                    json={"innings": 2, "over": 5, "bucket": "6-10"},
                )
                assert r_done.status_code == 409

    _run_async(scenario())


# ---------------------------------------------------------------------------
# 8. End match when target is reached or overs/wickets run out & show result
# ---------------------------------------------------------------------------


def test_p2_8_scoreboard_computes_match_result_when_target_reached():
    match = Match(id="demo", team_a="India", team_b="Australia", status="live", current_innings=2)
    balls = [
        # Innings 1: 10 runs in 1 ball, then 10 wickets (all out for 10)
        Ball(match_id="demo", seq=1, innings=1, over_num=0, ball_in_over=1, is_legal=True, runs=6, batter="R. Sharma", bowler="M. Starc"),
        Ball(match_id="demo", seq=2, innings=1, over_num=0, ball_in_over=2, is_legal=True, runs=4, batter="R. Sharma", bowler="M. Starc"),
        # Innings 2: Australia scores 11 -> chases down target 11 with 10 wickets in hand
        Ball(match_id="demo", seq=3, innings=2, over_num=0, ball_in_over=1, is_legal=True, runs=6, batter="T. Head", bowler="J. Bumrah"),
        Ball(match_id="demo", seq=4, innings=2, over_num=0, ball_in_over=2, is_legal=True, runs=6, batter="T. Head", bowler="J. Bumrah"),
    ]
    sb = compute_scoreboard(match, balls)
    assert sb.status == "completed", f"Expected completed when target reached, got {sb.status}"
    assert sb.result is not None and "Australia won by 10 wickets" in sb.result


# ---------------------------------------------------------------------------
# 9. Frontend signs user out on 401
# ---------------------------------------------------------------------------


def test_p2_9_frontend_signs_out_on_401():
    api_ts = Path("frontend/src/lib/api.ts").read_text(encoding="utf-8")
    client_tsx = Path("frontend/src/components/MatchClient.tsx").read_text(encoding="utf-8")
    assert "clearStoredAuth()" in api_ts
    assert "krikbuzz:auth-expired" in api_ts or "onAuthExpired" in api_ts
    assert "krikbuzz:auth-expired" in client_tsx or "onAuthExpired" in client_tsx


# ---------------------------------------------------------------------------
# 10. Handle signup with email confirmation enabled (empty access_token)
# ---------------------------------------------------------------------------


def test_p2_10_auth_response_supports_email_confirmation_required():
    from shared.contracts import AuthResponse, UserProfile

    resp = AuthResponse(
        token="",
        user=UserProfile(id="u1", email="c@example.com", name="Confirm", role="fan"),
        email_confirmation_required=True,
        message="Please check your email to confirm your account.",
    )
    assert resp.email_confirmation_required is True
    assert resp.message is not None
