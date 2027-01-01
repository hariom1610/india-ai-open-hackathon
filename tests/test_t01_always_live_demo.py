"""T01 Always-live demo tests: permanent 'demo' ID, game_no isolation, monotonic seq,
5-game retention/pruning, WS replay rules, emit lock enforcement, atomic Postgres SQL,
stuck-completed recovery, and 3-full-game simulation.
"""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from backend.ai_service import AIService
from backend.config import Settings
from backend.cricket import compute_match_stats
from backend.llm_limiter import LLMRateLimiter
from backend.main import create_app
from backend.redis_hub import RedisHub
from backend.simulator import BallSimulator
from backend.store import RETAINED_GAMES_COUNT, MemoryStore, PostgresStore

TEST_FAN_PASSWORD = "FanT01Password123!"


def _make_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "storage_mode": "memory",
        "use_memory_store": True,
        "redis_url": "redis://127.0.0.1:6399/0",
        "gemini_api_key": "",
        "simulator_auto_start": False,
        "simulator_interval_seconds": 0.25,
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _play_full_game(
    sim: BallSimulator,
    store: MemoryStore,
    innings1_outcomes: list[str],
    innings2_outcomes: list[str],
) -> list[Any]:
    events = []
    for out in innings1_outcomes:
        ev = await sim.emit_single_ball("demo", forced_outcome=out)
        assert ev is not None
        events.append(ev)
    for out in innings2_outcomes:
        ev = await sim.emit_single_ball("demo", forced_outcome=out)
        assert ev is not None
        events.append(ev)
    # Wait briefly for any queued scoring/summary background tasks
    await asyncio.sleep(0.05)
    return events


def test_t01_three_full_games_on_demo_strict_seq_and_game2_predictions():
    async def scenario():
        settings = _make_settings()
        app = create_app(settings_override=settings)

        async with app.router.lifespan_context(app):
            store = app.state.store
            sim = app.state.simulator
            hub = app.state.hub
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                fan = await client.post(
                    "/api/auth/signup",
                    json={
                        "email": "t01-fan@example.com",
                        "password": TEST_FAN_PASSWORD,
                        "name": "Always Live Fan",
                    },
                )
                assert fan.status_code == 201
                token = fan.json()["token"]

                # Predict innings 1, over 0 in Game 1
                p1 = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth_header(token),
                    json={"innings": 1, "over": 0, "bucket": "0-5"},
                )
                assert p1.status_code == 201
                assert p1.json()["game_no"] == 1

                # Subscribe to verify NO match_switch event is ever published
                seen_events: list[dict[str, Any]] = []
                async with hub.subscribe("demo") as q:
                    # Game 1: Inn 1 = 10 wickets (0 runs), Inn 2 = 1 four (chase won mid-over!)
                    g1_events = await _play_full_game(
                        sim, store, ["W"] * 10, ["4"]
                    )
                    assert g1_events[-1].game_no == 1
                    assert g1_events[-1].scoreboard.status == "completed"

                    # Game 2 starts on next ball: ID stays 'demo', status returns to 'live'
                    p1_g2_first = await sim.emit_single_ball("demo", forced_outcome="6")
                    assert p1_g2_first is not None
                    assert p1_g2_first.match_id == "demo"
                    assert p1_g2_first.game_no == 2
                    assert p1_g2_first.scoreboard.status == "live"
                    assert p1_g2_first.scoreboard.runs == 6
                    assert p1_g2_first.scoreboard.innings == 1

                    # Wait for scoring of Game 1 prediction
                    await asyncio.sleep(0.05)

                    # Predictions lock uses current game (Game 2) only: over 0 is locked,
                    # over 1 is OPEN even though Game 1 already completed!
                    p_g2_over0 = await client.post(
                        "/api/matches/demo/predictions",
                        headers=_auth_header(token),
                        json={"innings": 1, "over": 0, "bucket": "6-10"},
                    )
                    assert p_g2_over0.status_code == 409

                    p_g2_over1 = await client.post(
                        "/api/matches/demo/predictions",
                        headers=_auth_header(token),
                        json={"innings": 1, "over": 1, "bucket": "0-5"},
                    )
                    assert p_g2_over1.status_code == 201
                    assert p_g2_over1.json()["game_no"] == 2

                    # Finish Game 2 (10 wickets in inn 1, then 2 sixes in inn 2 to chase 7)
                    g2_rest = await _play_full_game(
                        sim, store, ["W"] * 10, ["6", "6"]
                    )
                    assert g2_rest[-1].game_no == 2
                    assert g2_rest[-1].scoreboard.status == "completed"

                    # Game 3: Inn 1 = 10 wickets (4 runs), Inn 2 = 10 wickets (0 runs)
                    g3_events = await _play_full_game(
                        sim, store, ["4", *(["W"] * 10)], ["W"] * 10
                    )
                    assert g3_events[0].game_no == 3
                    assert g3_events[0].scoreboard.status == "live"
                    assert g3_events[0].scoreboard.runs == 4
                    assert g3_events[-1].game_no == 3
                    assert g3_events[-1].scoreboard.status == "completed"

                    while not q.empty():
                        seen_events.append(q.get_nowait())

                # Verify NO match_switch events and only ONE match ('demo')
                assert not any(e.get("type") == "match_switch" for e in seen_events)
                matches = await store.list_matches()
                assert [m.id for m in matches] == ["demo"]
                assert matches[0].current_game_no == 3

                # seq strictly increases across all 3 games
                all_balls_resp = await client.get("/api/matches/demo/balls?since=0")
                assert all_balls_resp.status_code == 200
                all_balls = all_balls_resp.json()["balls"]
                seqs = [b["seq"] for b in all_balls]
                assert len(seqs) == 11 + 13 + 21
                assert seqs == list(range(1, len(seqs) + 1))

                # Scoreboard, stats and Ask use current game (Game 3) only
                sb_resp = await client.get("/api/matches/demo/scoreboard")
                assert sb_resp.status_code == 200
                sb = sb_resp.json()
                assert sb["match_id"] == "demo"
                assert sb["game_no"] == 3
                assert sb["runs"] == 0
                assert sb["wickets"] == 10
                assert sb["last_seq"] == seqs[-1]

                stats = compute_match_stats(matches[0], await store.get_all_balls("demo"))
                assert stats["game_no"] == 3
                assert stats["runs"] == 0

                ask_resp = await client.post(
                    "/api/matches/demo/ask",
                    json={"question": "What is the current score?"},
                )
                assert ask_resp.status_code == 200
                assert "0/10" in ask_resp.json()["answer"]

                # Predictions for same (innings=1, over=0) work in Game 3 after advancing!
                g4_first = await sim.emit_single_ball("demo", forced_outcome="0")
                assert g4_first is not None and g4_first.game_no == 4
                assert g4_first.scoreboard.status == "live"

                # Recover Game 4 -> Game 4 over 0 is already started, so advance to Game 5 clean start
                await store.advance_match_game("demo")
                p_g5_over0 = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth_header(token),
                    json={"innings": 1, "over": 0, "bucket": "0-5"},
                )
                assert p_g5_over0.status_code == 201
                assert p_g5_over0.json()["game_no"] == 5

    asyncio.run(scenario())


def test_t01_game2_allows_same_fan_same_innings_over_prediction():
    async def scenario():
        settings = _make_settings()
        app = create_app(settings_override=settings)
        async with app.router.lifespan_context(app):
            store = app.state.store
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                fan = await client.post(
                    "/api/auth/signup",
                    json={
                        "email": "sameover@example.com",
                        "password": TEST_FAN_PASSWORD,
                        "name": "Repeat Fan",
                    },
                )
                token = fan.json()["token"]

                r1 = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth_header(token),
                    json={"innings": 1, "over": 0, "bucket": "0-5"},
                )
                assert r1.status_code == 201
                assert r1.json()["game_no"] == 1

                # Advance to game 2 -> same (innings=1, over=0) succeeds!
                await store.advance_match_game("demo")
                r2 = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth_header(token),
                    json={"innings": 1, "over": 0, "bucket": "11+"},
                )
                assert r2.status_code == 201
                assert r2.json()["game_no"] == 2

                # Duplicate inside game 2 still rejected with 409
                r2_dup = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth_header(token),
                    json={"innings": 1, "over": 0, "bucket": "6-10"},
                )
                assert r2_dup.status_code == 409

    asyncio.run(scenario())


def test_t01_retains_last_5_games_and_prunes_older_ones():
    async def scenario():
        store = MemoryStore()
        await store.init()
        user = await store.create_local_user("prune@example.com", TEST_FAN_PASSWORD, "Prune Fan", "fan")

        for g in range(1, 8):
            if g > 1:
                await store.advance_match_game("demo")
            await store.append_ball(
                match_id="demo",
                innings=1,
                over_num=0,
                ball_in_over=1,
                is_legal=True,
                runs=g,
                extras=0,
                extra_type=None,
                is_wicket=False,
                wicket_type=None,
                batter="R. Sharma",
                bowler="M. Starc",
            )
            await store.create_prediction("demo", user.id, 1, 0, "0-5")
            await store.save_innings_summary("demo", 1, {"bullets": [f"Game {g}"]})

        assert RETAINED_GAMES_COUNT == 5
        retained_balls = await store.get_balls_since("demo", 0)
        assert sorted({b.game_no for b in retained_balls}) == [3, 4, 5, 6, 7]
        assert [b.seq for b in retained_balls] == [3, 4, 5, 6, 7]

        # GET balls?since=4 returns every retained ball after 4
        after_4 = await store.get_balls_since("demo", 4)
        assert [b.seq for b in after_4] == [5, 6, 7]

        # Predictions & summaries for games 1 and 2 were pruned
        unscored = await store.get_all_unscored_predictions("demo")
        assert sorted(p.game_no for p in unscored) == [3, 4, 5, 6, 7]
        assert await store.get_innings_summaries("demo", game_no=1) == []
        assert await store.get_innings_summaries("demo", game_no=2) == []
        assert len(await store.get_innings_summaries("demo", game_no=3)) == 1
        assert len(await store.get_innings_summaries("demo", game_no=7)) == 1

    asyncio.run(scenario())


def test_t01_ws_since_0_replays_current_game_only_and_since_gt_0_replays_all_after():
    settings = _make_settings()
    app = create_app(settings_override=settings)

    with TestClient(app) as client:
        store = app.state.store
        # Game 1: 3 balls (seq 1..3)
        for i in range(1, 4):
            client.portal.call(
                store.append_ball,
                "demo", 1, 0, i, True, i, 0, None, False, None, "R. Sharma", "M. Starc",
            )
        # Advance to Game 2: 2 balls (seq 4..5)
        client.portal.call(store.advance_match_game, "demo")
        for i in range(1, 3):
            client.portal.call(
                store.append_ball,
                "demo", 1, 0, i, True, 4, 0, None, False, None, "V. Kohli", "P. Cummins",
            )

        # WS since=0 replays Game 2 only (seqs 4, 5)
        with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
            ev1, ev2, done = ws.receive_json(), ws.receive_json(), ws.receive_json()
            assert [ev1["type"], ev2["type"], done["type"]] == [
                "ball",
                "ball",
                "replay_complete",
            ]
            assert [(ev1["game_no"], ev1["seq"]), (ev2["game_no"], ev2["seq"])] == [
                (2, 4),
                (2, 5),
            ]
            assert ev1["scoreboard"]["runs"] == 4
            assert ev2["scoreboard"]["runs"] == 8
            assert done["game_no"] == 2
            assert done["last_seq"] == 5

        # WS since=1 replays everything retained after seq 1 (Game 1 seqs 2,3 + Game 2 seqs 4,5)
        with client.websocket_connect("/ws?matchId=demo&since=1") as ws:
            events = [ws.receive_json() for _ in range(5)]
            assert [e["type"] for e in events] == [
                "ball",
                "ball",
                "ball",
                "ball",
                "replay_complete",
            ]
            assert [(e["game_no"], e["seq"]) for e in events[:4]] == [
                (1, 2),
                (1, 3),
                (2, 4),
                (2, 5),
            ]
            # Scoreboard for Game 1 seq=2 includes Game 1 seq=1 (1 run) + seq=2 (2 runs) = 3
            assert events[0]["scoreboard"]["runs"] == 3
            assert events[1]["scoreboard"]["runs"] == 6
            # Scoreboard resets for Game 2 seq=4 -> 4 runs, then 8 runs
            assert events[2]["scoreboard"]["runs"] == 4
            assert events[3]["scoreboard"]["runs"] == 8
            assert events[4]["last_seq"] == 5


def test_t01_never_emits_ball_without_holding_emit_lock():
    async def scenario():
        settings = _make_settings()
        store = MemoryStore()
        await store.init()
        hub = RedisHub("")
        ai = AIService(settings=settings, limiter=LLMRateLimiter())
        sim = BallSimulator(settings=settings, store=store, hub=hub, ai_service=ai)

        # Simulate another server permanently holding the emit lock
        acquired_by_other = await hub.acquire_lock(
            "lock:simulator:emit:demo", "other-server", ttl_ms=10_000
        )
        assert acquired_by_other is True

        ev = await sim.emit_single_ball("demo", forced_outcome=None)
        assert ev is None
        assert await store.get_balls_since("demo", 0) == []

        # Releasing the lock lets emit proceed
        await hub.release_lock("lock:simulator:emit:demo", "other-server")
        ev2 = await sim.emit_single_ball("demo", forced_outcome="4")
        assert ev2 is not None
        assert ev2.seq == 1

    asyncio.run(scenario())


def test_t01_concurrent_emit_from_two_simulators_allocates_strict_unique_seq():
    async def scenario():
        settings = _make_settings()
        store = MemoryStore()
        await store.init()
        hub = RedisHub("")
        ai = AIService(settings=settings, limiter=LLMRateLimiter())
        sim1 = BallSimulator(settings=settings, store=store, hub=hub, ai_service=ai)
        sim2 = BallSimulator(settings=settings, store=store, hub=hub, ai_service=ai)

        results = await asyncio.gather(
            sim1.emit_single_ball("demo", forced_outcome="1"),
            sim2.emit_single_ball("demo", forced_outcome="2"),
            sim1.emit_single_ball("demo", forced_outcome="4"),
            sim2.emit_single_ball("demo", forced_outcome="6"),
        )
        emitted = [r for r in results if r is not None]
        assert len(emitted) == 4
        seqs = sorted(b.seq for b in await store.get_balls_since("demo", 0))
        assert seqs == [1, 2, 3, 4]

    asyncio.run(scenario())


def test_t01_recover_stuck_completed_demo_database_on_startup(monkeypatch):
    async def scenario():
        settings = _make_settings()
        # Pre-seed stuck-completed DB state before running real app lifespan startup
        store = MemoryStore()
        await store.init()
        user = await store.create_local_user("stuck@example.com", TEST_FAN_PASSWORD, "Stuck Fan", "fan")
        await store.create_prediction("demo", user.id, 1, 0, "0-5")
        for i in range(1, 11):
            await store.append_ball(
                match_id="demo", innings=1, over_num=(i - 1) // 6, ball_in_over=((i - 1) % 6) + 1,
                is_legal=True, runs=0, extras=0, extra_type=None,
                is_wicket=True, wicket_type="bowled", batter=f"A{i}", bowler="M. Starc",
            )
        for i in range(1, 11):
            await store.append_ball(
                match_id="demo", innings=2, over_num=(i - 1) // 6, ball_in_over=((i - 1) % 6) + 1,
                is_legal=True, runs=0, extras=0, extra_type=None,
                is_wicket=True, wicket_type="bowled", batter=f"B{i}", bowler="J. Bumrah",
            )
        await store.update_match_state("demo", "completed", 2)

        monkeypatch.setattr("backend.main.create_store", lambda _settings: store)
        app = create_app(settings_override=settings)
        async with app.router.lifespan_context(app):
            sim = app.state.simulator
            match = await store.get_match("demo")
            assert match is not None
            assert match.id == "demo"
            assert match.status == "live"
            assert match.current_innings == 1
            assert match.current_game_no == 2
            assert await store.get_last_seq("demo") == 20
            assert len(await store.get_game_balls("demo", 1)) == 20
            assert len(await store.get_game_balls("demo", 2)) == 0

            # Game 1 unscored prediction was settled on startup recovery
            g1_preds = await store.get_user_predictions("demo", user.id, game_no=1)
            assert len(g1_preds) == 1 and g1_preds[0].scored is True

            # Game 2 first ball gets seq=21
            ev = await sim.emit_single_ball("demo", forced_outcome="1")
            assert ev is not None
            assert ev.game_no == 2
            assert ev.seq == 21
            assert ev.scoreboard.status == "live"

            # Also recover stuck completed match with zero balls
            await store.update_match_state("demo", "completed", 2)
            await store.advance_match_game("demo")  # game 3 with 0 balls
            await store.update_match_state("demo", "completed", 2)
            assert await sim.recover_completed_match("demo") is True
            m3 = await store.get_match("demo")
            assert m3 is not None and m3.status == "live" and m3.current_innings == 1
            assert m3.current_game_no == 3

    asyncio.run(scenario())


def test_t01_next_game_starts_within_3_seconds_in_run_loop():
    async def scenario():
        settings = _make_settings(simulator_interval_seconds=3.0)
        store = MemoryStore()
        await store.init()
        hub = RedisHub("")
        ai = AIService(settings=settings, limiter=LLMRateLimiter())
        sim = BallSimulator(settings=settings, store=store, hub=hub, ai_service=ai)

        # Seed innings 1 (10 wickets, 2 runs) and 9 wickets of innings 2
        await store.append_ball(
            match_id="demo", innings=1, over_num=0, ball_in_over=1,
            is_legal=True, runs=2, extras=0, extra_type=None,
            is_wicket=False, wicket_type=None, batter="R. Sharma", bowler="M. Starc",
        )
        for i in range(1, 11):
            await store.append_ball(
                match_id="demo", innings=1, over_num=i // 6, ball_in_over=(i % 6) + 1,
                is_legal=True, runs=0, extras=0, extra_type=None,
                is_wicket=True, wicket_type="bowled", batter=f"A{i}", bowler="M. Starc",
            )
        for i in range(1, 10):
            await store.append_ball(
                match_id="demo", innings=2, over_num=(i - 1) // 6, ball_in_over=((i - 1) % 6) + 1,
                is_legal=True, runs=0, extras=0, extra_type=None,
                is_wicket=True, wicket_type="bowled", batter=f"B{i}", bowler="J. Bumrah",
            )

        # Emit the final wicket ending game 1, then run loop and time until game 2 ball arrives
        final_g1 = await sim.emit_single_ball("demo", forced_outcome="W")
        assert final_g1 is not None and final_g1.scoreboard.status == "completed"

        t0 = time.monotonic()
        await sim.start("demo")
        g2_balls = []
        while time.monotonic() - t0 < 2.9:
            g2_balls = await store.get_game_balls("demo", 2)
            if g2_balls:
                break
            await asyncio.sleep(0.05)
        elapsed = time.monotonic() - t0
        await sim.stop("demo")

        assert len(g2_balls) >= 1, f"Expected game 2 ball within 3s, waited {elapsed:.2f}s"
        assert g2_balls[0].seq == final_g1.seq + 1
        assert elapsed <= 3.0

    asyncio.run(scenario())


def test_t01_postgres_store_uses_atomic_seq_and_game_no_queries():
    async def scenario():
        queries: list[tuple[str, tuple[Any, ...]]] = []

        class FakeConn:
            @asynccontextmanager
            async def transaction(self):
                yield

            async def fetchrow(self, sql: str, *args: Any):
                queries.append((sql, args))
                if "UPDATE public.matches" in sql and "last_seq" in sql:
                    return {"last_seq": 42, "current_game_no": 2}
                if "INSERT INTO public.balls" in sql:
                    return {
                        "id": 99,
                        "match_id": args[0],
                        "game_no": args[1],
                        "seq": args[2],
                        "innings": args[3],
                        "over_num": args[4],
                        "ball_in_over": args[5],
                        "is_legal": args[6],
                        "runs": args[7],
                        "extras": args[8],
                        "extra_type": args[9],
                        "is_wicket": args[10],
                        "wicket_type": args[11],
                        "batter": args[12],
                        "bowler": args[13],
                        "commentary": args[14],
                        "created_at": None,
                    }
                if "UPDATE public.matches" in sql and "current_game_no = current_game_no + 1" in sql:
                    return {
                        "id": args[0],
                        "team_a": "India",
                        "team_b": "Australia",
                        "status": "live",
                        "current_innings": 1,
                        "current_game_no": 3,
                        "created_at": None,
                    }
                return None

            async def execute(self, sql: str, *args: Any):
                queries.append((sql, args))
                return "DELETE 0"

        class FakePool:
            @asynccontextmanager
            async def acquire(self):
                yield FakeConn()

        pg = PostgresStore("postgresql://fake/db")
        pg._pool = FakePool()

        ball = await pg.append_ball(
            match_id="demo",
            innings=1,
            over_num=0,
            ball_in_over=1,
            is_legal=True,
            runs=4,
            extras=0,
            extra_type=None,
            is_wicket=False,
            wicket_type=None,
            batter="R. Sharma",
            bowler="M. Starc",
        )
        assert ball.seq == 42
        assert ball.game_no == 2
        assert "UPDATE public.matches" in queries[0][0] and "last_seq" in queries[0][0]
        assert "game_no" in queries[1][0]

        queries.clear()
        advanced = await pg.advance_match_game("demo")
        assert advanced is not None
        assert advanced.current_game_no == 3
        assert advanced.status == "live"
        delete_sqls = [q[0] for q in queries if q[0].startswith("DELETE FROM")]
        assert len(delete_sqls) == 3
        assert all("game_no < $2" in s for s in delete_sqls)

    asyncio.run(scenario())


def test_t01_migration_002_is_idempotent_and_updates_unique_keys():
    sql = Path("supabase/migrations/002_game_no.sql").read_text(encoding="utf-8")
    assert "ADD COLUMN IF NOT EXISTS current_game_no" in sql
    assert "ADD COLUMN IF NOT EXISTS last_seq" in sql
    assert "UNIQUE (match_id, game_no, seq)" in sql
    assert "UNIQUE (match_id, game_no, user_id, innings, over_num)" in sql
    assert "UNIQUE (match_id, game_no, innings)" in sql
    assert "WHERE m.id = 'demo'" in sql and "m.status = 'completed'" in sql
