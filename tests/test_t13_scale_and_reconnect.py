"""T13 Scale and reconnect tests.

Covers:
1. One Redis subscription per match per server with in-memory fanout and cleanup.
2. Redis fanout reconnect resync + cache invalidation and concurrent subscribe cancel safety.
3. Current-game ball cache avoiding DB reloads on reconnect (since=0 and in-game since>0),
   updating on ball publish / commentary update, invalidating on game_no rollover / prune,
   falling back to retained history across games (T01), and detecting out-of-band appends.
4. IncrementalScoreboard matching full compute_scoreboard at every delivery and O(N) WS replay.
5. 50 concurrent clients with 10 reconnecting mid-stream: zero gaps, zero duplicates,
   and T10 sanitize_ws_event invariant preserved.
6. Subscribe-then-query-then-drain ordering across the replay-to-live boundary.
7. Ball cache version guard preventing stale populate from clobbering concurrent updates.
"""

from __future__ import annotations

import asyncio
import json
import socket
from collections import defaultdict
from typing import Any
from unittest.mock import patch

import pytest
import uvicorn
import websockets
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.cricket import compute_scoreboard
from backend.main import create_app
from backend.redis_hub import RedisHub, channel_for_match
from shared.contracts import Ball, Match


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def _wait_for_port(host: str, port: int, timeout: float = 10.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        try:
            reader, writer = await asyncio.open_connection(host, port)
            writer.close()
            await writer.wait_closed()
            return
        except OSError:
            await asyncio.sleep(0.05)
    raise RuntimeError(f"Server did not open {host}:{port} within {timeout}s")


def _make_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "storage_mode": "memory",
        "use_memory_store": True,
        "redis_url": "redis://127.0.0.1:6399/0",
        "gemini_api_key": "",
        "simulator_auto_start": False,
        "simulator_interval_seconds": 0.25,
        "require_shared_store": False,
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


class _FakePubSub:
    def __init__(
        self,
        owner: "_FakeRedis",
        *,
        subscribe_gate: asyncio.Event | None = None,
        fail_once_on_get_message: bool = False,
    ) -> None:
        self._owner = owner
        self._subscribe_gate = subscribe_gate
        self._fail_once = fail_once_on_get_message
        self._channel: str | None = None
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.closed = False

    async def subscribe(self, channel: str) -> None:
        self._owner.subscribe_started.set()
        if self._subscribe_gate is not None:
            await self._subscribe_gate.wait()
        self._channel = channel
        self._owner.subscribe_calls.append(channel)
        self._owner.active_pubsubs[channel].append(self)

    async def get_message(
        self, ignore_subscribe_messages: bool = True, timeout: float = 0.5
    ) -> dict[str, Any] | None:
        del ignore_subscribe_messages
        if self._fail_once:
            self._fail_once = False
            raise ConnectionError("simulated transient redis drop")
        try:
            return await asyncio.wait_for(self._queue.get(), timeout=timeout)
        except asyncio.TimeoutError:
            return None

    async def unsubscribe(self, channel: str) -> None:
        self._owner.unsubscribe_calls.append(channel)
        subs = self._owner.active_pubsubs.get(channel)
        if subs and self in subs:
            subs.remove(self)

    async def aclose(self) -> None:
        self.closed = True
        self._owner.aclose_calls += 1


class _FakeRedis:
    def __init__(
        self,
        *,
        subscribe_gate: asyncio.Event | None = None,
        fail_first_pubsub_once: bool = False,
    ) -> None:
        self.subscribe_calls: list[str] = []
        self.unsubscribe_calls: list[str] = []
        self.aclose_calls = 0
        self.pubsub_created = 0
        self.active_pubsubs: dict[str, list[_FakePubSub]] = defaultdict(list)
        self.subscribe_gate = subscribe_gate
        self.fail_first_pubsub_once = fail_first_pubsub_once
        self.subscribe_started = asyncio.Event()

    def pubsub(self) -> _FakePubSub:
        self.pubsub_created += 1
        fail_once = self.fail_first_pubsub_once and self.pubsub_created == 1
        gate = self.subscribe_gate if self.pubsub_created == 1 else None
        return _FakePubSub(
            self,
            subscribe_gate=gate,
            fail_once_on_get_message=fail_once,
        )

    async def publish(self, channel: str, payload: str) -> int:
        subs = list(self.active_pubsubs.get(channel, ()))
        for ps in subs:
            await ps._queue.put({"type": "message", "channel": channel, "data": payload})
        return len(subs)

    async def aclose(self) -> None:
        return None


def test_t13_single_redis_subscription_per_match_fanout_and_cleanup() -> None:
    async def scenario() -> None:
        fake = _FakeRedis()
        hub = RedisHub("")
        hub._client = fake
        hub._using_redis = True

        demo_channel = channel_for_match("demo")
        other_channel = channel_for_match("other")

        demo_ready = asyncio.Event()
        other_ready = asyncio.Event()
        demo_release = [asyncio.Event() for _ in range(10)]
        other_release = [asyncio.Event() for _ in range(2)]
        demo_queues: list[asyncio.Queue[dict[str, Any]]] = []
        other_queues: list[asyncio.Queue[dict[str, Any]]] = []

        async def _hold_sub(
            match_id: str,
            release: asyncio.Event,
            bucket: list[asyncio.Queue[dict[str, Any]]],
            ready_count: int,
            ready_event: asyncio.Event,
        ) -> None:
            async with hub.subscribe(match_id) as q:
                bucket.append(q)
                if len(bucket) == ready_count:
                    ready_event.set()
                await release.wait()

        demo_tasks = [
            asyncio.create_task(
                _hold_sub("demo", demo_release[i], demo_queues, 10, demo_ready)
            )
            for i in range(10)
        ]
        other_tasks = [
            asyncio.create_task(
                _hold_sub("other", other_release[i], other_queues, 2, other_ready)
            )
            for i in range(2)
        ]

        try:
            await asyncio.wait_for(demo_ready.wait(), timeout=5)
            await asyncio.wait_for(other_ready.wait(), timeout=5)

            assert fake.subscribe_calls.count(demo_channel) == 1, (
                f"Expected 1 Redis subscribe for demo, got {fake.subscribe_calls}"
            )
            assert fake.subscribe_calls.count(other_channel) == 1, (
                f"Expected 1 Redis subscribe for other, got {fake.subscribe_calls}"
            )
            assert fake.pubsub_created == 2

            await hub.publish_event("demo", {"type": "ball", "seq": 1, "match_id": "demo"})
            for idx, q in enumerate(demo_queues):
                ev = await asyncio.wait_for(q.get(), timeout=2)
                assert ev["seq"] == 1, f"demo subscriber {idx} got wrong event: {ev}"
            await asyncio.sleep(0.05)
            for idx, q in enumerate(other_queues):
                assert q.empty(), f"other subscriber {idx} unexpectedly received demo event"

            # Disconnect 9 of 10 demo subscribers -> MUST NOT unsubscribe yet.
            for i in range(9):
                demo_release[i].set()
            await asyncio.gather(*demo_tasks[:9])
            await asyncio.sleep(0.05)
            assert fake.unsubscribe_calls.count(demo_channel) == 0, (
                f"Unsubscribed before last demo client left: {fake.unsubscribe_calls}"
            )

            # Disconnect the 10th demo subscriber -> MUST unsubscribe once.
            demo_release[9].set()
            await demo_tasks[9]
            assert fake.unsubscribe_calls.count(demo_channel) == 1
            assert fake.unsubscribe_calls.count(other_channel) == 0

            # A new demo client creates a fresh subscription.
            async with hub.subscribe("demo") as fresh_q:
                assert fake.subscribe_calls.count(demo_channel) == 2
                await hub.publish_event("demo", {"type": "ball", "seq": 2, "match_id": "demo"})
                ev = await asyncio.wait_for(fresh_q.get(), timeout=2)
                assert ev["seq"] == 2
            assert fake.unsubscribe_calls.count(demo_channel) == 2
        finally:
            for ev in demo_release + other_release:
                ev.set()
            await asyncio.gather(*demo_tasks, *other_tasks, return_exceptions=True)
            await hub.close()

    asyncio.run(scenario())


def test_t13_redis_fanout_reconnect_resync_and_cancel_safety() -> None:
    async def scenario() -> None:
        # Part A: transient drop triggers _resync on all subscribers + cache invalidation
        fake_drop = _FakeRedis(fail_first_pubsub_once=True)
        hub = RedisHub("")
        hub._client = fake_drop
        hub._using_redis = True
        invalidated: list[str] = []
        hub.set_cache_hooks(
            on_event=lambda m, e: None,
            on_invalidate=invalidated.append,
        )

        async with hub.subscribe("demo") as q1, hub.subscribe("demo") as q2:
            ev1 = await asyncio.wait_for(q1.get(), timeout=3)
            ev2 = await asyncio.wait_for(q2.get(), timeout=3)
            assert ev1 == {"type": "_resync", "reason": "redis_reconnected"}
            assert ev2 == {"type": "_resync", "reason": "redis_reconnected"}
            assert "demo" in invalidated
        await hub.close()

        # Part B: cancelling first subscriber mid-subscribe keeps second alive
        gate = asyncio.Event()
        fake_gate = _FakeRedis(subscribe_gate=gate)
        hub2 = RedisHub("")
        hub2._client = fake_gate
        hub2._using_redis = True
        c2_ready = asyncio.Event()
        c2_release = asyncio.Event()
        c2_events: list[dict[str, Any]] = []

        async def _c1() -> None:
            async with hub2.subscribe("demo") as _q:
                await asyncio.sleep(5)

        async def _c2() -> None:
            async with hub2.subscribe("demo") as q:
                c2_ready.set()
                ev = await asyncio.wait_for(q.get(), timeout=3)
                c2_events.append(ev)
                await c2_release.wait()

        t1 = asyncio.create_task(_c1())
        await asyncio.wait_for(fake_gate.subscribe_started.wait(), timeout=2)
        t2 = asyncio.create_task(_c2())
        await asyncio.sleep(0.05)

        t1.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t1

        gate.set()
        await asyncio.wait_for(c2_ready.wait(), timeout=3)
        assert fake_gate.subscribe_calls.count(channel_for_match("demo")) == 1

        await hub2.publish_event("demo", {"type": "ball", "seq": 99})
        await asyncio.sleep(0.05)
        c2_release.set()
        await t2
        assert [e["seq"] for e in c2_events] == [99]
        assert fake_gate.unsubscribe_calls.count(channel_for_match("demo")) == 1
        await hub2.close()

    asyncio.run(scenario())


def test_t13_current_game_ball_cache_avoids_db_reloads_and_invalidates_cleanly() -> None:
    settings = _make_settings()
    app = create_app(settings_override=settings)

    with TestClient(app) as client:
        store = app.state.store
        sim = app.state.simulator
        hub = app.state.hub

        orig_get_game_balls = store.get_game_balls
        orig_get_balls_since = store.get_balls_since
        counts = {"get_game_balls": 0, "get_balls_since": 0}

        async def _spy_get_game_balls(match_id: str, game_no: int) -> list[Ball]:
            counts["get_game_balls"] += 1
            return await orig_get_game_balls(match_id, game_no)

        async def _spy_get_balls_since(match_id: str, since_seq: int) -> list[Ball]:
            counts["get_balls_since"] += 1
            return await orig_get_balls_since(match_id, since_seq)

        store.get_game_balls = _spy_get_game_balls
        store.get_balls_since = _spy_get_balls_since

        # Seed 6 balls in game 1 (completes over 0).
        for outcome in ("1", "4", "0", "2", "6", "1"):
            ev = client.portal.call(sim.emit_single_ball, "demo", outcome)
            assert ev is not None

        # Cold connect with since=0 warms cache (1 get_game_balls load).
        counts["get_game_balls"] = 0
        counts["get_balls_since"] = 0
        with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
            msgs = [ws.receive_json() for _ in range(7)]
            assert [m["type"] for m in msgs] == ["ball"] * 6 + ["replay_complete"]
            assert [m["seq"] for m in msgs[:6]] == [1, 2, 3, 4, 5, 6]
        assert counts["get_game_balls"] == 1
        assert counts["get_balls_since"] == 0

        # Reconnect with since=0 -> MUST hit cache (0 DB history reloads).
        counts["get_game_balls"] = 0
        counts["get_balls_since"] = 0
        with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
            msgs = [ws.receive_json() for _ in range(7)]
            assert [m["type"] for m in msgs] == ["ball"] * 6 + ["replay_complete"]
            assert [m["seq"] for m in msgs[:6]] == [1, 2, 3, 4, 5, 6]
        assert counts == {"get_game_balls": 0, "get_balls_since": 0}, (
            f"Expected cache hit on since=0 reconnect, got DB calls: {counts}"
        )

        # Reconnect with since=3 (inside current game) -> MUST hit cache (0 DB reloads).
        counts["get_game_balls"] = 0
        counts["get_balls_since"] = 0
        with client.websocket_connect("/ws?matchId=demo&since=3") as ws:
            msgs = [ws.receive_json() for _ in range(4)]
            assert [m["type"] for m in msgs] == ["ball"] * 3 + ["replay_complete"]
            assert [m["seq"] for m in msgs[:3]] == [4, 5, 6]
        assert counts == {"get_game_balls": 0, "get_balls_since": 0}, (
            f"Expected cache hit on in-game since=3 reconnect, got DB calls: {counts}"
        )

        # Publish new ball (seq 7) and commentary_update for seq 2 -> cache updates in place.
        counts["get_game_balls"] = 0
        counts["get_balls_since"] = 0
        ev7 = client.portal.call(sim.emit_single_ball, "demo", "4")
        assert ev7 is not None and ev7.seq == 7
        client.portal.call(store.update_ball_commentary, "demo", 2, "Updated AI line!")
        client.portal.call(
            hub.publish_event,
            "demo",
            {
                "type": "commentary_update",
                "match_id": "demo",
                "game_no": 1,
                "seq": 2,
                "commentary": "Updated AI line!",
            },
        )
        counts["get_game_balls"] = 0
        counts["get_balls_since"] = 0
        with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
            msgs = [ws.receive_json() for _ in range(8)]
            assert [m["seq"] for m in msgs[:7]] == [1, 2, 3, 4, 5, 6, 7]
            assert msgs[1]["commentary"] == "Updated AI line!"
        assert counts == {"get_game_balls": 0, "get_balls_since": 0}

        # Out-of-band direct store.append_ball must NOT be hidden by stale cache.
        b8 = client.portal.call(
            store.append_ball,
            "demo",
            1,
            1,
            2,
            True,
            1,
            0,
            None,
            False,
            None,
            "R. Sharma",
            "P. Cummins",
            "Direct DB append",
        )
        assert b8.seq == 8
        with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
            msgs = [ws.receive_json() for _ in range(9)]
            assert [m["seq"] for m in msgs[:8]] == [1, 2, 3, 4, 5, 6, 7, 8]
            assert msgs[7]["commentary"] == "Direct DB append"

        # Roll over to game 2: since=0 returns game 2 only; since=3 falls back to retained history.
        client.portal.call(store.advance_match_game, "demo")
        ev9 = client.portal.call(sim.emit_single_ball, "demo", "6")
        assert ev9 is not None and ev9.game_no == 2 and ev9.seq == 9

        counts["get_game_balls"] = 0
        counts["get_balls_since"] = 0
        with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
            msgs = [ws.receive_json() for _ in range(2)]
            assert msgs[0]["game_no"] == 2 and msgs[0]["seq"] == 9
            assert msgs[1]["type"] == "replay_complete" and msgs[1]["game_no"] == 2

        # Reconnect again with since=0 in game 2 -> cache hit (0 DB reloads).
        counts["get_game_balls"] = 0
        counts["get_balls_since"] = 0
        with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
            msgs = [ws.receive_json() for _ in range(2)]
            assert msgs[0]["game_no"] == 2 and msgs[0]["seq"] == 9
        assert counts == {"get_game_balls": 0, "get_balls_since": 0}

        # since=3 spans retained game 1 -> MUST reload retained history via get_balls_since.
        counts["get_game_balls"] = 0
        counts["get_balls_since"] = 0
        with client.websocket_connect("/ws?matchId=demo&since=3") as ws:
            msgs = [ws.receive_json() for _ in range(7)]
            assert [m["seq"] for m in msgs[:6]] == [4, 5, 6, 7, 8, 9]
            assert msgs[6]["type"] == "replay_complete"
        assert counts["get_balls_since"] == 1

        # REST scoreboard also reuses warm current-game cache without DB reload.
        counts["get_game_balls"] = 0
        counts["get_balls_since"] = 0
        sb_resp = client.get("/api/matches/demo/scoreboard")
        assert sb_resp.status_code == 200
        assert sb_resp.json()["game_no"] == 2
        assert sb_resp.json()["last_seq"] == 9
        assert counts == {"get_game_balls": 0, "get_balls_since": 0}


def test_t13_ball_cache_version_guard_prevents_stale_overwrite() -> None:
    from backend.ball_cache import CurrentGameBallCache

    cache = CurrentGameBallCache()
    b1 = Ball(
        match_id="demo",
        game_no=1,
        seq=1,
        innings=1,
        over_num=0,
        ball_in_over=1,
        is_legal=True,
        runs=1,
        batter="R. Sharma",
        bowler="M. Starc",
        commentary="old 1",
    )
    b2_old = b1.model_copy(update={"seq": 2, "ball_in_over": 2, "commentary": "old 2"})
    b2_new = b2_old.model_copy(update={"commentary": "new 2"})
    b3 = b1.model_copy(update={"seq": 3, "ball_in_over": 3, "commentary": "live 3"})

    v0 = cache.get_version("demo")
    # Concurrent live events arrive before cold DB load commits.
    cache.apply_event("demo", {"type": "ball", **b1.model_dump()})
    cache.apply_event("demo", {"type": "ball", **b2_new.model_dump()})
    cache.apply_event("demo", {"type": "ball", **b3.model_dump()})
    cache.apply_event(
        "demo",
        {
            "type": "commentary_update",
            "match_id": "demo",
            "game_no": 1,
            "seq": 2,
            "commentary": "AI updated 2",
        },
    )

    # Stale DB snapshot [b1, b2_old] MUST NOT overwrite concurrent live state.
    assert not cache.set_game_balls("demo", 1, [b1, b2_old], expected_version=v0)

    # Seed cleanly at current version, then verify update and invalidation.
    v1 = cache.get_version("demo")
    assert cache.set_game_balls("demo", 1, [b1, b2_new, b3], expected_version=v1)
    cached = cache.get_current_game_balls("demo", 1, 3)
    assert cached is not None
    assert [b.seq for b in cached] == [1, 2, 3]

    # Commentary update arrives right before another stale load.
    v_before = cache.get_version("demo")
    cache.apply_event(
        "demo",
        {
            "type": "commentary_update",
            "match_id": "demo",
            "game_no": 1,
            "seq": 2,
            "commentary": "AI final 2",
        },
    )
    assert not cache.set_game_balls("demo", 1, [b1, b2_old, b3], expected_version=v_before)
    cached2 = cache.get_current_game_balls("demo", 1, 3)
    assert cached2 is not None and cached2[1].commentary == "AI final 2"

    # Gap in live ball seq invalidates cache instead of storing holes.
    b5 = b1.model_copy(update={"seq": 5, "ball_in_over": 5})
    cache.apply_event("demo", {"type": "ball", **b5.model_dump()})
    assert cache.get_current_game_balls("demo", 1, 5) is None


def test_t13_incremental_replay_scoreboard_matches_full_and_avoids_quadratic_calls() -> None:
    from backend.cricket import IncrementalScoreboard

    match = Match(id="demo", team_a="India", team_b="Australia", status="live", current_innings=1, current_game_no=1)
    # Build rich scenarios: extras, wickets, odd runs, over ends, chase win mid-over, non-roster, mixed roster.
    scenarios: list[tuple[str, Match, list[Ball]]] = []

    def _b(
        seq: int,
        innings: int,
        over_num: int,
        ball_in_over: int,
        batter: str,
        bowler: str,
        runs: int = 0,
        extras: int = 0,
        extra_type: str | None = None,
        is_legal: bool = True,
        is_wicket: bool = False,
        wicket_type: str | None = None,
        game_no: int = 1,
    ) -> Ball:
        return Ball(
            match_id="demo",
            game_no=game_no,
            seq=seq,
            innings=innings,  # type: ignore[arg-type]
            over_num=over_num,
            ball_in_over=ball_in_over,
            is_legal=is_legal,
            runs=runs,
            extras=extras,
            extra_type=extra_type,  # type: ignore[arg-type]
            is_wicket=is_wicket,
            wicket_type=wicket_type,
            batter=batter,
            bowler=bowler,
        )

    inn_and_chase = [
        _b(1, 1, 0, 1, "R. Sharma", "M. Starc", runs=1),
        _b(2, 1, 0, 1, "S. Gill", "M. Starc", extras=1, extra_type="wide", is_legal=False),
        _b(3, 1, 0, 2, "S. Gill", "M. Starc", runs=4, extras=1, extra_type="noball", is_legal=False),
        _b(4, 1, 0, 2, "S. Gill", "M. Starc", is_wicket=True, wicket_type="caught"),
        _b(5, 1, 0, 3, "V. Kohli", "M. Starc", extras=1, extra_type="bye"),
        _b(6, 1, 0, 4, "R. Sharma", "M. Starc", extras=2, extra_type="legbye"),
        _b(7, 1, 0, 5, "R. Sharma", "M. Starc", runs=6),
        _b(8, 1, 0, 6, "R. Sharma", "M. Starc", runs=0),
        _b(9, 1, 1, 1, "V. Kohli", "P. Cummins", is_wicket=True, wicket_type="run out"),
        # Simulate game ending early via all out (9 more wickets quickly in inn 1)
        *[_b(10 + i, 1, 1 + (i // 6), (i % 6) + 1, bname, "P. Cummins", is_wicket=True, wicket_type="bowled")
          for i, bname in enumerate(["S. Yadav", "R. Pant", "H. Pandya", "R. Jadeja", "A. Patel", "K. Yadav", "J. Bumrah", "M. Siraj"])],
        # Innings 2 chase target = 16 -> won mid-over on ball 4!
        _b(18, 2, 0, 1, "T. Head", "J. Bumrah", runs=6),
        _b(19, 2, 0, 2, "T. Head", "J. Bumrah", runs=4),
        _b(20, 2, 0, 3, "T. Head", "J. Bumrah", runs=1),
        _b(21, 2, 0, 4, "D. Warner", "J. Bumrah", runs=6),
    ]
    scenarios.append(("full_extras_and_midover_chase", match, inn_and_chase))

    # Non-roster and mixed roster scenarios
    mixed_roster = [
        _b(1, 1, 0, 1, "R. Sharma", "M. Starc", runs=1),
        _b(2, 1, 0, 2, "Guest Batter", "M. Starc", runs=4),
        _b(3, 1, 0, 3, "Guest Batter", "M. Starc", is_wicket=True, wicket_type="lbw"),
        _b(4, 1, 0, 4, "Another Guest", "M. Starc", runs=6),
    ]
    scenarios.append(("mixed_roster", match, mixed_roster))

    # Ignore balls from another game_no
    other_game = [
        _b(1, 1, 0, 1, "R. Sharma", "M. Starc", runs=4, game_no=1),
        _b(2, 1, 0, 1, "T. Head", "J. Bumrah", runs=6, game_no=2),
    ]
    scenarios.append(("other_game_filtered", match.model_copy(update={"current_game_no": 2}), other_game))

    for name, m, balls in scenarios:
        tracker = IncrementalScoreboard(m)
        # Empty snapshot check
        assert tracker.snapshot().model_dump() == compute_scoreboard(m, []).model_dump(), name
        prefix: list[Ball] = []
        for ball in balls:
            prefix.append(ball)
            tracker.apply_ball(ball)
            got = tracker.snapshot(last_seq_override=ball.seq)
            expected = compute_scoreboard(m, prefix, last_seq_override=ball.seq)
            assert got.model_dump() == expected.model_dump(), (
                f"{name} mismatch at seq={ball.seq}:\ngot={got}\nexp={expected}"
            )

    # Verify WS replay does NOT call compute_scoreboard O(N^2) times (0 calls during replay).
    settings = _make_settings()
    app = create_app(settings_override=settings)
    with TestClient(app) as client:
        sim = app.state.simulator
        for i in range(20):
            ev = client.portal.call(sim.emit_single_ball, "demo", ("1", "4", "0", "2", "6")[i % 5])
            assert ev is not None

        with patch("backend.main.compute_scoreboard", wraps=compute_scoreboard) as spy:
            with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
                msgs = [ws.receive_json() for _ in range(21)]
                assert [m["seq"] for m in msgs[:20]] == list(range(1, 21))
                assert msgs[20]["type"] == "replay_complete"
            assert spy.call_count == 0, (
                f"Expected WS replay to use IncrementalScoreboard (0 compute_scoreboard calls), got {spy.call_count}"
            )


def test_t13_50_clients_10_reconnecting_no_gaps_no_duplicates() -> None:
    async def scenario() -> None:
        total_clients = 50
        reconnect_indices = [0, 5, 10, 15, 20, 25, 30, 35, 40, 45]
        seed_balls = 6
        live_before_drop = 10
        missed_while_offline = 6
        live_after_reconnect = 8
        total_balls = seed_balls + live_before_drop + missed_while_offline + live_after_reconnect

        port = _find_free_port()
        app = create_app(settings_override=_make_settings())
        config = uvicorn.Config(
            app=app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            ws="websockets-sansio",
        )
        server = uvicorn.Server(config)
        server_task = asyncio.create_task(server.serve())
        base_url = f"ws://127.0.0.1:{port}/ws?matchId=demo"

        sockets: dict[int, Any] = {}
        received_seqs: dict[int, list[int]] = {i: [] for i in range(total_clients)}
        post_reconnect_phase: dict[int, dict[str, list[int]]] = {
            i: {"before_complete": [], "after_complete": []} for i in reconnect_indices
        }
        saw_private_user_id: list[str] = []

        async def _emit_batch(count: int, offset: int) -> None:
            outcomes = ("0", "1", "2", "3", "4", "6")
            for k in range(count):
                ev = await app.state.simulator.emit_single_ball(
                    "demo", forced_outcome=outcomes[(offset + k) % len(outcomes)]
                )
                assert ev is not None

        async def _read_until_seq(
            idx: int, target_seq: int, *, record_replay_split: bool = False
        ) -> None:
            ws = sockets[idx]
            saw_replay_complete = False
            while not received_seqs[idx] or received_seqs[idx][-1] < target_seq:
                raw = await asyncio.wait_for(ws.recv(), timeout=10)
                if "secret-t10-leak" in raw:
                    saw_private_user_id.append(f"client {idx}: {raw}")
                ev = json.loads(raw)
                if ev.get("type") == "ball":
                    seq = int(ev["seq"])
                    received_seqs[idx].append(seq)
                    if record_replay_split:
                        bucket = (
                            "after_complete" if saw_replay_complete else "before_complete"
                        )
                        post_reconnect_phase[idx][bucket].append(seq)
                elif ev.get("type") == "replay_complete":
                    saw_replay_complete = True
                elif ev.get("type") == "error":
                    raise AssertionError(f"client {idx} received WS error: {ev}")

        try:
            await _wait_for_port("127.0.0.1", port)
            await _emit_batch(seed_balls, 0)

            async def _connect_initial(idx: int) -> None:
                ws = await websockets.connect(f"{base_url}&since=0", open_timeout=10, proxy=None)
                sockets[idx] = ws
                while True:
                    raw = await asyncio.wait_for(ws.recv(), timeout=10)
                    ev = json.loads(raw)
                    if ev.get("type") == "ball":
                        received_seqs[idx].append(int(ev["seq"]))
                    elif ev.get("type") == "replay_complete":
                        return
                    elif ev.get("type") == "error":
                        raise AssertionError(f"client {idx} connect error: {ev}")

            await asyncio.gather(*(_connect_initial(i) for i in range(total_clients)))

            # Live phase 1: all 50 receive seq 7..16 + raw T10 leaderboard_update check.
            t1 = seed_balls + live_before_drop
            await _emit_batch(live_before_drop, seed_balls)
            await app.state.hub.publish_event(
                "demo",
                {
                    "type": "leaderboard_update",
                    "match_id": "demo",
                    "game_no": 1,
                    "innings": 1,
                    "over": 1,
                    "leaderboard": [
                        {
                            "rank": 1,
                            "user_id": "secret-t10-leak",
                            "user_name": "Alice",
                            "points": 10,
                            "predictions_scored": 1,
                            "is_self": True,
                        }
                    ],
                },
            )
            await asyncio.gather(*(_read_until_seq(i, t1) for i in range(total_clients)))

            # Disconnect 10 clients mid-stream.
            await asyncio.gather(*(sockets.pop(i).close() for i in reconnect_indices))

            # Emit 6 balls while those 10 clients are offline (seq 17..22).
            t2 = t1 + missed_while_offline
            await _emit_batch(missed_while_offline, t1)

            # Reconnect the 10 clients with since=<their last seen seq>.
            async def _reconnect(idx: int) -> None:
                last = received_seqs[idx][-1]
                assert last == t1
                ws = await websockets.connect(
                    f"{base_url}&since={last}", open_timeout=10, proxy=None
                )
                sockets[idx] = ws
                saw_rc = False
                while not saw_rc:
                    raw = await asyncio.wait_for(ws.recv(), timeout=10)
                    ev = json.loads(raw)
                    if ev.get("type") == "ball":
                        seq = int(ev["seq"])
                        received_seqs[idx].append(seq)
                        post_reconnect_phase[idx]["before_complete"].append(seq)
                    elif ev.get("type") == "replay_complete":
                        assert int(ev["last_seq"]) == t2
                        saw_rc = True
                    elif ev.get("type") == "error":
                        raise AssertionError(f"client {idx} reconnect error: {ev}")

            await asyncio.gather(*(_reconnect(i) for i in reconnect_indices))

            # Live phase 2: emit seq 23..30 while all 50 are connected again.
            await _emit_batch(live_after_reconnect, t2)

            async def _finish_client(idx: int) -> None:
                ws = sockets[idx]
                while received_seqs[idx][-1] < total_balls:
                    raw = await asyncio.wait_for(ws.recv(), timeout=10)
                    if "secret-t10-leak" in raw:
                        saw_private_user_id.append(f"client {idx}: {raw}")
                    ev = json.loads(raw)
                    if ev.get("type") == "ball":
                        seq = int(ev["seq"])
                        received_seqs[idx].append(seq)
                        if idx in post_reconnect_phase:
                            post_reconnect_phase[idx]["after_complete"].append(seq)
                    elif ev.get("type") == "error":
                        raise AssertionError(f"client {idx} live error: {ev}")

            await asyncio.gather(*(_finish_client(i) for i in range(total_clients)))

            expected = list(range(1, total_balls + 1))
            for idx in range(total_clients):
                assert received_seqs[idx] == expected, (
                    f"client {idx} gap/dup: got {received_seqs[idx]}"
                )
            for idx in reconnect_indices:
                assert post_reconnect_phase[idx]["before_complete"] == list(range(t1 + 1, t2 + 1))
                assert post_reconnect_phase[idx]["after_complete"] == list(
                    range(t2 + 1, total_balls + 1)
                )
            assert not saw_private_user_id, f"T10 leak detected: {saw_private_user_id[:3]}"
        finally:
            await asyncio.gather(*(ws.close() for ws in sockets.values()), return_exceptions=True)
            server.should_exit = True
            await asyncio.wait_for(server_task, timeout=10)

    asyncio.run(scenario())


def test_t13_subscribe_then_query_then_drain_ordering_no_gap_or_dup() -> None:
    async def scenario() -> None:
        settings = _make_settings()
        app = create_app(settings_override=settings)
        port = _find_free_port()
        config = uvicorn.Config(
            app=app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            ws="websockets-sansio",
        )
        server = uvicorn.Server(config)
        server_task = asyncio.create_task(server.serve())
        ws = None
        try:
            await _wait_for_port("127.0.0.1", port)
            sim = app.state.simulator
            store = app.state.store

            await sim.emit_single_ball("demo", forced_outcome="1")
            await sim.emit_single_ball("demo", forced_outcome="4")

            query_entered = asyncio.Event()
            release_query = asyncio.Event()
            orig_get_game_balls = store.get_game_balls

            async def _paused_get_game_balls(match_id: str, game_no: int) -> list[Ball]:
                rows = await orig_get_game_balls(match_id, game_no)
                if not query_entered.is_set():
                    query_entered.set()
                    await release_query.wait()
                return rows

            store.get_game_balls = _paused_get_game_balls

            async def _open_ws() -> Any:
                return await websockets.connect(
                    f"ws://127.0.0.1:{port}/ws?matchId=demo&since=0",
                    open_timeout=10,
                    proxy=None,
                )

            ws_task = asyncio.create_task(_open_ws())
            await asyncio.wait_for(query_entered.wait(), timeout=5)
            # Emit balls 3 and 4 while WS replay query is paused (after subscribe!).
            await sim.emit_single_ball("demo", forced_outcome="2")
            await sim.emit_single_ball("demo", forced_outcome="6")
            release_query.set()

            ws = await asyncio.wait_for(ws_task, timeout=5)
            before_complete: list[int] = []
            while True:
                ev = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                if ev["type"] == "ball":
                    before_complete.append(int(ev["seq"]))
                elif ev["type"] == "replay_complete":
                    assert ev["last_seq"] == 4
                    break

            assert before_complete == [1, 2, 3, 4]

            # Emit live ball 5 -> arrives right after replay_complete.
            await sim.emit_single_ball("demo", forced_outcome="0")
            live_ev = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
            assert live_ev["type"] == "ball" and live_ev["seq"] == 5
        finally:
            if ws is not None:
                await ws.close()
            server.should_exit = True
            await asyncio.wait_for(server_task, timeout=10)

    asyncio.run(scenario())
