"""Regression tests for replay_complete, Ask score grounding, and stop after match_switch."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi.testclient import TestClient

from backend.ai_service import AIService
from backend.config import Settings
from backend.cricket import compute_match_stats, compute_scoreboard
from backend.llm_limiter import LLMRateLimiter
from backend.main import create_app
from backend.redis_hub import RedisHub
from backend.simulator import BallSimulator
from backend.store import MemoryStore


def _make_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "storage_mode": "memory",
        "use_memory_store": True,
        "redis_url": "redis://127.0.0.1:6399/0",
        "gemini_api_key": "",
        "simulator_auto_start": False,
        "simulator_interval_seconds": 0.25,
        "chat_rate_limit_count": 5,
        "chat_rate_limit_window_seconds": 10,
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def test_ws_emits_replay_complete_after_replay_and_reconnect():
    settings = _make_settings()
    app = create_app(settings_override=settings)

    with TestClient(app) as client:
        store = app.state.store
        sim = app.state.simulator
        loop = asyncio.get_event_loop() if False else None
        # Emit 2 balls through the store
        with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
            msg = ws.receive_json()
            assert msg["type"] == "replay_complete"
            assert msg["match_id"] == "demo"
            assert msg["last_seq"] == 0

        # Emit balls directly via portal
        client.portal.call(sim.emit_single_ball, "demo", "4")
        client.portal.call(sim.emit_single_ball, "demo", "6")

        # Reconnect with since=0 -> both replayed balls MUST arrive before replay_complete
        with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
            events = [ws.receive_json(), ws.receive_json(), ws.receive_json()]
            assert [e["type"] for e in events] == ["ball", "ball", "replay_complete"]
            assert [events[0]["seq"], events[1]["seq"]] == [1, 2]
            assert events[2]["last_seq"] == 2

        # Reconnect with since=1 -> only ball 2 replayed, then replay_complete
        with client.websocket_connect("/ws?matchId=demo&since=1") as ws:
            events = [ws.receive_json(), ws.receive_json()]
            assert [e["type"] for e in events] == ["ball", "replay_complete"]
            assert events[0]["seq"] == 2
            assert events[1]["last_seq"] == 2


def test_stop_on_switched_match_run_stops_parent_simulator_task():
    async def scenario():
        settings = _make_settings(simulator_interval_seconds=0.2)
        store = MemoryStore()
        await store.init()
        hub = RedisHub("")
        ai = AIService(settings=settings, limiter=LLMRateLimiter())
        sim = BallSimulator(settings=settings, store=store, hub=hub, ai_service=ai)

        # Start under base id "demo"
        await sim.start("demo")
        assert sim.is_running("demo") is True

        # Simulate active run switch to demo-run-12345
        sim._active_match_ids["demo"] = "demo-run-12345"

        # Stopping using the switched run id MUST stop the underlying "demo" task
        stopped = await sim.stop("demo-run-12345")
        assert stopped is True
        assert sim.is_running("demo") is False
        assert sim.is_running("demo-run-12345") is False
        assert await sim.is_running_shared("demo") is False
        assert await sim.is_running_shared("demo-run-12345") is False

    asyncio.run(scenario())


def test_ask_match_score_and_run_rate_always_match_scoreboard_with_two_decimals():
    async def scenario():
        settings = _make_settings(gemini_api_key="dummy-unused-key")
        store = MemoryStore()
        await store.init()
        match = await store.get_match("demo")
        assert match is not None

        # 19 runs in 2.0 overs (12 legal balls) -> CRR 9.50 (trailing zero required!)
        runs_seq = [4, 1, 0, 2, 1, 0, 6, 1, 0, 2, 1, 1]
        for i, r in enumerate(runs_seq, start=1):
            await store.append_ball(
                match_id="demo",
                innings=1,
                over_num=(i - 1) // 6,
                ball_in_over=((i - 1) % 6) + 1,
                is_legal=True,
                runs=r,
                extras=0,
                extra_type=None,
                is_wicket=False,
                wicket_type=None,
                batter="R. Sharma",
                bowler="M. Starc",
            )

        balls = await store.get_all_balls("demo")
        sb = compute_scoreboard(match, balls)
        stats = compute_match_stats(match, balls)
        assert sb.runs == 19
        assert sb.wickets == 0
        assert sb.run_rate == 9.5

        ai = AIService(settings=settings, limiter=LLMRateLimiter())
        # Even if an LLM client were attached, factual score/run-rate bypasses it
        res = await ai.ask_match("What is the current score and run rate?", stats)
        assert res.grounded is True
        assert "19/0" in res.answer
        assert "9.50" in res.answer

    asyncio.run(scenario())


def test_forced_instant_delivery_preempts_auto_tick_and_lands_exact_next_ball():
    async def scenario():
        settings = _make_settings(simulator_interval_seconds=1.5)
        store = MemoryStore()
        await store.init()
        hub = RedisHub("")
        ai = AIService(settings=settings, limiter=LLMRateLimiter())
        sim = BallSimulator(settings=settings, store=store, hub=hub, ai_service=ai)

        # Seed 4 balls (0.1 through 0.4)
        for i in range(1, 5):
            await store.append_ball(
                match_id="demo",
                innings=1,
                over_num=0,
                ball_in_over=i,
                is_legal=True,
                runs=1,
                extras=0,
                extra_type=None,
                is_wicket=False,
                wicket_type=None,
                batter="R. Sharma",
                bowler="M. Starc",
            )

        # Fire forced "4" right before a concurrent automatic tick tries to bowl
        forced_ev = await sim.emit_single_ball("demo", forced_outcome="4")
        auto_ev = await sim.emit_single_ball("demo", forced_outcome=None)

        assert forced_ev is not None
        assert forced_ev.seq == 5
        assert forced_ev.ball_in_over == 5
        assert forced_ev.runs == 4
        # Auto tick must yield immediately so no random ball sneaks right after
        assert auto_ev is None

    asyncio.run(scenario())
