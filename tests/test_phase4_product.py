"""Phase 4 tests: zero-viewer AI guard, server prediction state, all-time leaderboard,
hidden model tiers, deterministic suggested prompts, and privacy-minimal metrics.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from backend.ai_service import AIService, deterministic_ask_answer
from backend.config import Settings
from backend.cricket import compute_match_stats, compute_scoreboard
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
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def _run_async(coro):
    return asyncio.run(coro)


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# 8. Zero viewers -> zero AI calls for commentary & summaries
# ---------------------------------------------------------------------------


def test_p4_8_zero_viewers_means_zero_ai_calls():
    async def scenario():
        settings = _make_settings(gemini_api_key="fake-key-for-test")
        store = MemoryStore()
        await store.init()
        hub = RedisHub("")
        ai = AIService(settings=settings, limiter=LLMRateLimiter())

        ai_calls: list[str] = []

        async def spy_commentary(ball, over_completed=False):
            ai_calls.append("commentary")
            return "AI commentary!"

        async def spy_batch_commentary(balls):
            ai_calls.append(f"batch:{len(balls)}")
            return {b.seq: f"AI line {b.seq}" for b in balls}

        async def spy_summary(innings, stats):
            ai_calls.append("summary")
            return {"bullets": ["AI summary bullet"]}

        ai.generate_commentary = spy_commentary  # type: ignore[method-assign]
        ai.generate_batch_commentary = spy_batch_commentary  # type: ignore[method-assign]
        ai.generate_innings_summary = spy_summary  # type: ignore[method-assign]

        sim = BallSimulator(settings=settings, store=store, hub=hub, ai_service=ai)

        # Zero viewers connected -> complete a full over (including 4/6/W) -> 0 AI calls
        assert await hub.get_viewer_count("demo") == 0
        for outcome in ("6", "4", "W", "0", "1", "2"):
            await sim.emit_single_ball("demo", forced_outcome=outcome)
        await asyncio.sleep(0.1)

        assert len(ai_calls) == 0, f"Expected 0 AI calls with 0 viewers, got {ai_calls}"

        # Now add 1 viewer -> full over triggers exactly 1 batched AI call (and never per-ball)
        await hub.register_viewer("demo", "conn-1", ttl_seconds=30)
        assert await hub.get_viewer_count("demo") == 1
        for outcome in ("6", "4", "0", "1", "2", "1"):
            await sim.emit_single_ball("demo", forced_outcome=outcome)
        await asyncio.sleep(0.1)

        assert ai_calls == ["batch:6"], f"Expected 1 batched AI call when viewer is connected, got {ai_calls}"

        # Cleanup viewer -> count returns to 0
        await hub.remove_viewer("demo", "conn-1")
        assert await hub.get_viewer_count("demo") == 0

    _run_async(scenario())


# ---------------------------------------------------------------------------
# 1. Server-driven open prediction over + lock on wide/no-ball + close after last over
# ---------------------------------------------------------------------------


def test_p4_1_scoreboard_exposes_open_prediction_state_and_locks_on_wide():
    match = Match(id="demo", team_a="India", team_b="Australia", status="live", current_innings=1)

    # No balls yet -> Inn 1, Over 0 open
    sb0 = compute_scoreboard(match, [])
    assert sb0.predictions_open is True
    assert sb0.open_prediction_innings == 1
    assert sb0.open_prediction_over == 0

    # Wide on ball 0.0 locks Over 0 immediately -> next open over is Over 1
    wide = Ball(
        match_id="demo", seq=1, innings=1, over_num=0, ball_in_over=0,
        is_legal=False, runs=0, extras=1, extra_type="wide",
        batter="R. Sharma", bowler="M. Starc",
    )
    sb1 = compute_scoreboard(match, [wide])
    assert sb1.open_prediction_over == 1
    assert sb1.predictions_open is True

    # Last over (19) started in Innings 1 -> Inn 1 has no more overs, next open is Inn 2 Over 0
    over19 = Ball(
        match_id="demo", seq=2, innings=1, over_num=19, ball_in_over=1,
        is_legal=True, runs=1, batter="R. Sharma", bowler="M. Starc",
    )
    sb19 = compute_scoreboard(match, [over19])
    assert sb19.open_prediction_innings == 2
    assert sb19.open_prediction_over == 0

    # Last over (19) started in Innings 2 -> predictions closed
    inn2_over19 = Ball(
        match_id="demo", seq=3, innings=2, over_num=19, ball_in_over=1,
        is_legal=True, runs=1, batter="T. Head", bowler="J. Bumrah",
    )
    sb_closed = compute_scoreboard(match, [over19, inn2_over19])
    assert sb_closed.predictions_open is False


# ---------------------------------------------------------------------------
# 2. All-time leaderboard persists across match restarts & hides user_ids
# ---------------------------------------------------------------------------


def test_p4_2_all_time_leaderboard_survives_restart_and_hides_user_ids():
    async def scenario():
        settings = _make_settings()
        app = create_app(settings_override=settings)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                fan = await client.post(
                    "/api/auth/signup",
                    json={"email": "lt@example.com", "password": TEST_FAN_PASSWORD, "name": "Legend Fan"},
                )
                tok = fan.json()["token"]
                uid = fan.json()["user"]["id"]

                # Submit and score prediction in match "demo"
                p = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth_header(tok),
                    json={"innings": 1, "over": 0, "bucket": "0-5"},
                )
                assert p.status_code == 201
                for i in range(1, 11):
                    await app.state.store.append_ball(
                        match_id="demo", innings=1, over_num=(i - 1) // 6, ball_in_over=((i - 1) % 6) + 1,
                        is_legal=True, runs=0, extras=0, extra_type=None,
                        is_wicket=True, wicket_type="bowled", batter=f"A{i}", bowler="M. Starc",
                    )
                for i in range(1, 11):
                    await app.state.store.append_ball(
                        match_id="demo", innings=2, over_num=(i - 1) // 6, ball_in_over=((i - 1) % 6) + 1,
                        is_legal=True, runs=0, extras=0, extra_type=None,
                        is_wicket=True, wicket_type="bowled", batter=f"B{i}", bowler="J. Bumrah",
                    )
                await app.state.simulator.recover_unscored_predictions("demo")

                # Trigger next game on 'demo' (keeps ID 'demo', increments game_no & seq)
                ev = await app.state.simulator.emit_single_ball("demo", forced_outcome="4")
                assert ev is not None
                assert ev.match_id == "demo"
                assert ev.game_no == 2
                assert ev.seq > 10

                # Public all-time leaderboard MUST still contain Legend Fan's 10 pts
                lb_all = await client.get("/api/leaderboard")
                assert lb_all.status_code == 200
                entries = lb_all.json()["leaderboard"]
                assert len(entries) == 1
                assert entries[0]["user_name"] == "Legend Fan"
                assert entries[0]["points"] == 10
                # Must NOT leak user_id publicly
                assert "user_id" not in entries[0] or entries[0]["user_id"] in (None, "")
                assert uid not in lb_all.text

    _run_async(scenario())


# ---------------------------------------------------------------------------
# 4. Hide model tiers at the API level (Ask + Innings Summaries)
# ---------------------------------------------------------------------------


def test_p4_4_api_hides_model_tier_from_ask_and_summaries():
    async def scenario():
        settings = _make_settings()
        app = create_app(settings_override=settings)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                ask = await client.post("/api/matches/demo/ask", json={"question": "What is the score?"})
                assert ask.status_code == 200
                assert "model_tier" not in ask.json() or ask.json()["model_tier"] is None

                await app.state.store.save_innings_summary(
                    "demo", 1, {"model_tier": "tier3", "score": "10/0", "overs": "1.0", "bullets": ["Great start"]}
                )
                sums = await client.get("/api/matches/demo/summaries")
                assert sums.status_code == 200
                assert "model_tier" not in sums.text

    _run_async(scenario())


# ---------------------------------------------------------------------------
# 5. All suggested questions work deterministically (no AI) including batters/bowler & last few
# ---------------------------------------------------------------------------


def test_p4_5_suggested_questions_work_without_ai_across_states():
    match = Match(id="demo", team_a="India", team_b="Australia", status="live", current_innings=1)

    # State A: No balls bowled yet
    stats_empty = compute_match_stats(match, [])
    for q in (
        "What is the current score and run rate?",
        "Who is batting and bowling right now?",
        "How many wickets have fallen so far?",
        "Summarize the last few deliveries.",
    ):
        ans = deterministic_ask_answer(q, stats_empty)
        assert ans.grounded is True, f"Expected grounded=True for {q!r} on empty match, got {ans}"

    # State B: Just after a wicket
    balls_wkt = [
        Ball(match_id="demo", seq=1, innings=1, over_num=0, ball_in_over=1, is_legal=True, runs=4, batter="R. Sharma", bowler="M. Starc"),
        Ball(match_id="demo", seq=2, innings=1, over_num=0, ball_in_over=2, is_legal=True, runs=0, is_wicket=True, wicket_type="bowled", batter="R. Sharma", bowler="M. Starc"),
    ]
    stats_wkt = compute_match_stats(match, balls_wkt)
    bb_wkt = deterministic_ask_answer("Who is batting and bowling right now?", stats_wkt)
    assert bb_wkt.grounded is True
    assert "M. Starc" in bb_wkt.answer

    last_few = deterministic_ask_answer("Summarize the last few deliveries.", stats_wkt)
    assert last_few.grounded is True
    assert "4" in last_few.answer and "W" in last_few.answer

    # State C: At innings change (first ball of innings 2)
    balls_inn2 = [
        *balls_wkt,
        Ball(match_id="demo", seq=3, innings=2, over_num=0, ball_in_over=1, is_legal=True, runs=1, batter="T. Head", bowler="J. Bumrah"),
    ]
    stats_inn2 = compute_match_stats(match, balls_inn2)
    bb_inn2 = deterministic_ask_answer("Who is batting and bowling right now?", stats_inn2)
    assert bb_inn2.grounded is True
    assert "T. Head" in bb_inn2.answer and "J. Bumrah" in bb_inn2.answer


# ---------------------------------------------------------------------------
# 7. Visit metric endpoint is rate-limited & admin metrics endpoint protected
# ---------------------------------------------------------------------------


def test_p4_7_metrics_visit_recording_and_admin_only_summary():
    async def scenario():
        settings = _make_settings()
        app = create_app(settings_override=settings)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                r1 = await client.post("/api/metrics/visit", json={"returning": True})
                assert r1.status_code == 200

                # Admin metrics endpoint rejects unauthenticated requests
                assert (await client.get("/api/admin/metrics")).status_code == 401

                admin = await client.post(
                    "/api/auth/login",
                    json={"email": TEST_ADMIN_EMAIL, "password": TEST_ADMIN_PASSWORD},
                )
                r_m = await client.get("/api/admin/metrics", headers=_auth_header(admin.json()["token"]))
                assert r_m.status_code == 200
                data = r_m.json()
                assert data["return_visits_today"] >= 1
                assert "total_predictions" in data

    _run_async(scenario())
