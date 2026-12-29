"""Phase 1 reproduction tests for Match Reliability bugs.

Each test reproduces one reported bug before the fix is applied.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

from backend.ai_service import AIService
from backend.config import Settings
from backend.cricket import MatchSimCursor
from backend.llm_limiter import LLMRateLimiter
from backend.main import create_app
from backend.redis_hub import RedisHub
from backend.simulator import BallSimulator
from backend.store import MemoryStore
from shared.contracts import Ball, Match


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


def _run_async(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# Bug 1: Match restart reuses ball seq starting at 1 (causes client freeze)
# ---------------------------------------------------------------------------


def test_bug1_match_restart_keeps_demo_id_increments_game_no_and_seq():
    async def scenario():
        settings = _make_settings()
        store = MemoryStore()
        await store.init()
        hub = RedisHub("")
        ai = AIService(settings=settings, limiter=LLMRateLimiter())
        sim = BallSimulator(settings=settings, store=store, hub=hub, ai_service=ai)

        # Seed a completed 2nd innings (10 wickets in innings 2) on match "demo" game 1
        for i in range(1, 11):
            await store.append_ball(
                match_id="demo",
                innings=2,
                over_num=(i - 1) // 6,
                ball_in_over=((i - 1) % 6) + 1,
                is_legal=True,
                runs=0,
                extras=0,
                extra_type=None,
                is_wicket=True,
                wicket_type="bowled",
                batter=f"Batter {i}",
                bowler="J. Bumrah",
            )

        events: list[dict[str, Any]] = []
        async with hub.subscribe("demo") as q:
            ev = await sim.emit_single_ball("demo", forced_outcome="4")
            assert ev is not None
            await asyncio.sleep(0.05)
            while not q.empty():
                events.append(q.get_nowait())

        # Match ID stays 'demo' forever; no match_switch event; seq strictly increases
        matches = await store.list_matches()
        assert [m.id for m in matches] == ["demo"]
        assert matches[0].current_game_no == 2
        assert matches[0].status == "live"
        assert matches[0].current_innings == 1

        assert ev.match_id == "demo"
        assert ev.game_no == 2
        assert ev.seq == 11
        assert ev.innings == 1
        assert ev.scoreboard.status == "live"
        assert ev.scoreboard.runs == 4

        switch_events = [e for e in events if e.get("type") == "match_switch"]
        assert switch_events == []

        # Game 1 balls are still retained alongside game 2 balls
        all_retained = await store.get_balls_since("demo", 0)
        assert len(all_retained) == 11
        assert [b.seq for b in all_retained] == list(range(1, 12))
        assert len(await store.get_game_balls("demo", 1)) == 10
        assert len(await store.get_game_balls("demo", 2)) == 1

    _run_async(scenario())


# ---------------------------------------------------------------------------
# Bug 2: Pause fails with two API servers because the other takes over
# ---------------------------------------------------------------------------


def test_bug2_pause_persists_in_shared_hub_across_two_simulators():
    async def scenario():
        settings = _make_settings(simulator_interval_seconds=0.2)
        store = MemoryStore()
        await store.init()
        shared_hub = RedisHub("")  # shared between both simulator instances
        ai = AIService(settings=settings, limiter=LLMRateLimiter())

        sim1 = BallSimulator(settings=settings, store=store, hub=shared_hub, ai_service=ai)
        sim2 = BallSimulator(settings=settings, store=store, hub=shared_hub, ai_service=ai)

        assert hasattr(shared_hub, "set_simulator_state"), "RedisHub must store shared simulator running/paused state"

        await sim1.start("demo")
        await asyncio.sleep(0.35)
        await sim1.stop("demo")

        count_after_stop = len(await store.get_all_balls("demo"))

        # Even if sim2's loop runs after sim1 stops, it must see paused state and NOT bowl
        await sim2.start("demo") if False else None
        # Directly run sim2's background loop briefly as would happen on replica 2
        stop_ev = asyncio.Event()
        task2 = asyncio.create_task(sim2._run_loop("demo", stop_ev))
        await asyncio.sleep(0.45)
        stop_ev.set()
        task2.cancel()
        await asyncio.gather(task2, return_exceptions=True)

        count_later = len(await store.get_all_balls("demo"))
        assert count_later == count_after_stop, (
            f"Replica 2 resumed bowling after sim1 paused ({count_after_stop} -> {count_later})"
        )

    _run_async(scenario())


# ---------------------------------------------------------------------------
# Bug 3: Instant balls desync auto simulator (strike rotation & lock)
# ---------------------------------------------------------------------------


def test_bug3_cursor_rebuilds_exact_strike_rotation_from_saved_balls():
    # Ball 1: R. Sharma hits 1 run -> strike rotates to S. Gill (idx 1), non-striker R. Sharma (idx 0)
    # Ball 2: S. Gill hits 2 runs -> S. Gill stays on strike (idx 1)
    # Ball 3: S. Gill is out -> V. Kohli (idx 2) comes in on strike, R. Sharma stays non-striker (idx 0)
    balls = [
        Ball(
            match_id="demo", seq=1, innings=1, over_num=0, ball_in_over=1,
            is_legal=True, runs=1, batter="R. Sharma", bowler="M. Starc",
        ),
        Ball(
            match_id="demo", seq=2, innings=1, over_num=0, ball_in_over=2,
            is_legal=True, runs=2, batter="S. Gill", bowler="M. Starc",
        ),
        Ball(
            match_id="demo", seq=3, innings=1, over_num=0, ball_in_over=3,
            is_legal=True, runs=0, is_wicket=True, wicket_type="bowled",
            batter="S. Gill", bowler="M. Starc",
        ),
    ]
    cursor = MatchSimCursor.from_balls(balls)
    assert cursor.striker_idx == 2, f"Expected V. Kohli (idx 2) on strike, got {cursor.striker_idx}"
    assert cursor.non_striker_idx == 0, f"Expected R. Sharma (idx 0) non-striker, got {cursor.non_striker_idx}"
    assert cursor.next_batter_idx == 3


def test_bug3_cursor_swaps_strike_at_end_of_over():
    # 6 legal dots in over 0 -> strike swaps at over end from idx 0 to idx 1
    balls = [
        Ball(
            match_id="demo", seq=i, innings=1, over_num=0, ball_in_over=i,
            is_legal=True, runs=0, batter="R. Sharma", bowler="M. Starc",
        )
        for i in range(1, 7)
    ]
    cursor = MatchSimCursor.from_balls(balls)
    assert cursor.striker_idx == 1, f"Expected over-end strike swap to idx 1, got {cursor.striker_idx}"
    assert cursor.non_striker_idx == 0


# ---------------------------------------------------------------------------
# Bug 4: Per-IP WebSocket limit sees Nginx address instead of trusted client IP
# ---------------------------------------------------------------------------


def test_bug4_resolve_client_ip_trusts_only_configured_proxies():
    from backend import main as main_mod

    assert hasattr(main_mod, "resolve_client_ip"), "Missing resolve_client_ip helper"

    # Trusted proxy (e.g. Nginx container IP) -> uses X-Real-IP
    ip = main_mod.resolve_client_ip(
        peer_host="172.18.0.5",
        headers={"x-real-ip": "203.0.113.42", "x-forwarded-for": "203.0.113.42, 172.18.0.5"},
        trusted_proxies={"172.18.0.5", "127.0.0.1"},
    )
    assert ip == "203.0.113.42"

    # Untrusted direct client spoofing X-Real-IP / X-Forwarded-For -> ignores headers
    spoofed = main_mod.resolve_client_ip(
        peer_host="198.51.100.7",
        headers={"x-real-ip": "203.0.113.99", "x-forwarded-for": "10.0.0.1"},
        trusted_proxies={"172.18.0.5", "127.0.0.1"},
    )
    assert spoofed == "198.51.100.7"


# ---------------------------------------------------------------------------
# Bug 5: First load missing scoreboard, chat history & innings summaries
# ---------------------------------------------------------------------------


def test_bug5_frontend_hydrate_fetches_scoreboard_chat_and_summaries():
    api_ts = Path("frontend/src/lib/api.ts").read_text(encoding="utf-8")
    hook_ts = Path("frontend/src/lib/useMatchSocket.ts").read_text(encoding="utf-8")

    assert "getScoreboard(" in api_ts
    assert "getChatMessages(" in api_ts
    assert "getSummaries(" in api_ts

    assert "api.getScoreboard(" in hook_ts
    assert "api.getChatMessages(" in hook_ts
    assert "api.getSummaries(" in hook_ts


# ---------------------------------------------------------------------------
# Bug 6: Two servers without a database hold different data
# ---------------------------------------------------------------------------


def test_bug6_multi_server_requires_database_and_redis():
    async def scenario():
        settings = _make_settings(
            storage_mode="auto",
            use_memory_store=False,
            database_url="",
            redis_url="",
            require_shared_store=True,
        )
        app = create_app(settings_override=settings)
        with pytest.raises(RuntimeError, match="DATABASE_URL|database|Postgres"):
            async with app.router.lifespan_context(app):
                pass

    _run_async(scenario())


# ---------------------------------------------------------------------------
# Bug 7: Dropped Redis subscription & full client queue leave gaps
# ---------------------------------------------------------------------------


def test_bug7_queue_overflow_emits_resync_signal():
    async def scenario():
        hub = RedisHub("")
        async with hub.subscribe("demo", max_queue_size=2) as q:
            await hub.publish_event("demo", {"type": "ball", "seq": 1})
            await hub.publish_event("demo", {"type": "ball", "seq": 2})
            # 3rd event overflows queue of size 2
            await hub.publish_event("demo", {"type": "ball", "seq": 3})

            items = []
            while not q.empty():
                items.append(q.get_nowait())

        assert any(i.get("type") == "_resync" for i in items), (
            f"Expected _resync signal on queue overflow, got {items}"
        )

    _run_async(scenario())


def test_bug7_redis_pubsub_error_triggers_reconnect_and_resync():
    async def scenario():
        hub = RedisHub("redis://fake:6379/0")

        class FakePubSub:
            def __init__(self, fail_once: bool):
                self.fail_once = fail_once
                self.subscribed = False
                self.calls = 0

            async def subscribe(self, channel: str):
                self.subscribed = True

            async def get_message(self, ignore_subscribe_messages=True, timeout=0.5):
                self.calls += 1
                if self.fail_once and self.calls == 1:
                    raise ConnectionError("Redis connection dropped")
                await asyncio.sleep(0.05)
                return None

            async def unsubscribe(self, channel: str):
                self.subscribed = False

            async def aclose(self):
                return None

        created: list[FakePubSub] = []

        class FakeRedis:
            def pubsub(self):
                ps = FakePubSub(fail_once=len(created) == 0)
                created.append(ps)
                return ps

        hub._client = FakeRedis()
        hub._using_redis = True

        async with hub.subscribe("demo") as q:
            await asyncio.sleep(0.6)
            items = []
            while not q.empty():
                items.append(q.get_nowait())

        assert len(created) >= 2, "RedisHub must recreate pubsub after connection drop"
        assert any(i.get("type") == "_resync" for i in items), (
            f"Expected _resync signal after Redis reconnect, got {items}"
        )

    _run_async(scenario())
