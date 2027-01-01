"""T08 tests: predict the next open over only, reject past/started/future overs,
and settle or void all pending predictions when an innings or game ends.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx

from backend.ai_service import AIService
from backend.config import Settings
from backend.cricket import compute_scoreboard
from backend.llm_limiter import LLMRateLimiter
from backend.main import create_app
from backend.redis_hub import RedisHub
from backend.simulator import BallSimulator
from backend.store import MemoryStore, PostgresStore

TEST_FAN_PASSWORD = "FanT08Password123!"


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


async def _signup(client: httpx.AsyncClient, email: str, name: str) -> str:
    resp = await client.post(
        "/api/auth/signup",
        json={"email": email, "password": TEST_FAN_PASSWORD, "name": name},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["token"]


def test_t08_accepts_only_open_innings_and_over_across_match_states():
    async def scenario():
        settings = _make_settings()
        app = create_app(settings_override=settings)
        async with app.router.lifespan_context(app):
            store = app.state.store
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                tok_a = await _signup(client, "t08a@example.com", "Fan A")
                tok_b = await _signup(client, "t08b@example.com", "Fan B")
                tok_c = await _signup(client, "t08c@example.com", "Fan C")
                tok_d = await _signup(client, "t08d@example.com", "Fan D")

                # 1. Fresh game (no balls): only (1, 0) is open
                for bad in ((1, 1), (1, 2), (2, 0)):
                    r = await client.post(
                        "/api/matches/demo/predictions",
                        headers=_auth_header(tok_a),
                        json={"innings": bad[0], "over": bad[1], "bucket": "6-10"},
                    )
                    assert r.status_code in (400, 409, 422), f"Expected reject for {bad}, got {r.status_code}: {r.text}"

                r_over20 = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth_header(tok_a),
                    json={"innings": 1, "over": 20, "bucket": "6-10"},
                )
                assert r_over20.status_code == 422

                r_ok0 = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth_header(tok_a),
                    json={"innings": 1, "over": 0, "bucket": "6-10"},
                )
                assert r_ok0.status_code == 201, r_ok0.text

                # 2. After 1 wide in (1, 0): only (1, 1) is open
                await store.append_ball(
                    match_id="demo", innings=1, over_num=0, ball_in_over=0,
                    is_legal=False, runs=0, extras=1, extra_type="wide",
                    is_wicket=False, wicket_type=None, batter="R. Sharma", bowler="M. Starc",
                )
                for bad in ((1, 0), (1, 2), (1, 3), (2, 0)):
                    r = await client.post(
                        "/api/matches/demo/predictions",
                        headers=_auth_header(tok_b),
                        json={"innings": bad[0], "over": bad[1], "bucket": "0-5"},
                    )
                    assert r.status_code in (400, 409, 422), f"Expected reject for {bad}, got {r.status_code}: {r.text}"

                r_ok1 = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth_header(tok_b),
                    json={"innings": 1, "over": 1, "bucket": "0-5"},
                )
                assert r_ok1.status_code == 201, r_ok1.text

                # 3. Innings 1 all-out in over 1 (10 wickets): only (2, 0) is open
                for i in range(1, 11):
                    ov = 0 if i <= 6 else 1
                    bi = i if i <= 6 else i - 6
                    await store.append_ball(
                        match_id="demo", innings=1, over_num=ov, ball_in_over=bi,
                        is_legal=True, runs=0, extras=0, extra_type=None,
                        is_wicket=True, wicket_type="bowled", batter=f"B{i}", bowler="M. Starc",
                    )
                for bad in ((1, 1), (1, 2), (2, 1), (2, 2)):
                    r = await client.post(
                        "/api/matches/demo/predictions",
                        headers=_auth_header(tok_c),
                        json={"innings": bad[0], "over": bad[1], "bucket": "6-10"},
                    )
                    assert r.status_code in (400, 409, 422), f"Expected reject for {bad}, got {r.status_code}: {r.text}"

                r_ok20 = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth_header(tok_c),
                    json={"innings": 2, "over": 0, "bucket": "6-10"},
                )
                assert r_ok20.status_code == 201, r_ok20.text

                # 4. Innings 2 over 19 started -> predictions closed
                await store.append_ball(
                    match_id="demo", innings=2, over_num=19, ball_in_over=1,
                    is_legal=True, runs=0, extras=0, extra_type=None,
                    is_wicket=False, wicket_type=None, batter="T. Head", bowler="J. Bumrah",
                )
                r_closed = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth_header(tok_d),
                    json={"innings": 2, "over": 19, "bucket": "0-5"},
                )
                assert r_closed.status_code == 409

    asyncio.run(scenario())


def test_t08_rejects_when_scoreboard_completed_even_if_match_row_still_live():
    async def scenario():
        settings = _make_settings()
        app = create_app(settings_override=settings)
        async with app.router.lifespan_context(app):
            store = app.state.store
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                tok = await _signup(client, "t08done@example.com", "Late Fan")

                # Innings 1: 6 runs, 10 wickets; Innings 2: 8 runs (target 7 reached!)
                await store.append_ball(
                    match_id="demo", innings=1, over_num=0, ball_in_over=1,
                    is_legal=True, runs=6, extras=0, extra_type=None,
                    is_wicket=False, wicket_type=None, batter="R. Sharma", bowler="M. Starc",
                )
                await store.append_ball(
                    match_id="demo", innings=2, over_num=0, ball_in_over=1,
                    is_legal=True, runs=4, extras=0, extra_type=None,
                    is_wicket=False, wicket_type=None, batter="T. Head", bowler="J. Bumrah",
                )
                await store.append_ball(
                    match_id="demo", innings=2, over_num=0, ball_in_over=2,
                    is_legal=True, runs=4, extras=0, extra_type=None,
                    is_wicket=False, wicket_type=None, batter="T. Head", bowler="J. Bumrah",
                )
                # Leave match.status == "live" deliberately (crash window noted in T03)
                match = await store.get_match("demo")
                assert match is not None and match.status == "live"
                sb = compute_scoreboard(match, await store.get_game_balls("demo", 1))
                assert sb.status == "completed"

                r = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth_header(tok),
                    json={"innings": 2, "over": 1, "bucket": "0-5"},
                )
                assert r.status_code == 409
                assert "completed" in r.json()["detail"].lower()

    asyncio.run(scenario())


def test_t08_mid_over_all_out_settles_started_over_and_voids_unplayed_over():
    async def scenario():
        settings = _make_settings()
        app = create_app(settings_override=settings)
        async with app.router.lifespan_context(app):
            store = app.state.store
            sim = app.state.simulator
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                tok_a = await _signup(client, "allout-a@example.com", "Alpha")
                tok_b = await _signup(client, "allout-b@example.com", "Beta")
                tok_c = await _signup(client, "allout-c@example.com", "Gamma")

                # Over 0: 6 wickets (0.1..0.6). Alpha predicts (1, 1) after 0.1.
                e0 = await sim.emit_single_ball("demo", forced_outcome="W")
                assert e0 is not None
                p_alpha = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth_header(tok_a),
                    json={"innings": 1, "over": 1, "bucket": "0-5"},
                )
                assert p_alpha.status_code == 201
                for _ in range(5):
                    assert await sim.emit_single_ball("demo", forced_outcome="W") is not None

                # Over 1: 1.1 is 1 run -> open becomes (1, 2). Beta predicts (1, 2).
                assert await sim.emit_single_ball("demo", forced_outcome="1") is not None
                p_beta = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth_header(tok_b),
                    json={"innings": 1, "over": 2, "bucket": "0-5"},
                )
                assert p_beta.status_code == 201

                # 1.2..1.5 are 4 wickets -> 10 wickets all out mid-over at 1.5!
                for _ in range(4):
                    ev = await sim.emit_single_ball("demo", forced_outcome="W")
                    assert ev is not None
                await asyncio.sleep(0.05)

                # Zero pending predictions may remain for innings 1
                pending_g1 = await store.get_all_unscored_predictions("demo", game_no=1)
                assert pending_g1 == [], f"Expected no pending predictions after all-out, got {pending_g1}"

                alpha_preds = (
                    await client.get(
                        "/api/matches/demo/predictions/me",
                        headers=_auth_header(tok_a),
                    )
                ).json()["predictions"]
                assert len(alpha_preds) == 1
                assert alpha_preds[0]["scored"] is True
                assert alpha_preds[0]["status"] == "scored"
                assert alpha_preds[0]["points"] == 10
                assert alpha_preds[0]["void_reason"] is None

                beta_preds = (
                    await client.get(
                        "/api/matches/demo/predictions/me",
                        headers=_auth_header(tok_b),
                    )
                ).json()["predictions"]
                assert len(beta_preds) == 1
                assert beta_preds[0]["scored"] is True
                assert beta_preds[0]["status"] == "void"
                assert beta_preds[0]["points"] == 0
                assert beta_preds[0]["void_reason"] == "innings_ended"

                # Voided predictions do not inflate leaderboard scored counts
                lb = (await client.get("/api/matches/demo/leaderboard")).json()["leaderboard"]
                assert [(e["user_name"], e["points"], e["predictions_scored"]) for e in lb] == [
                    ("Alpha", 10, 1)
                ]

                # Innings 2 over 0 is now open and valid after Innings 1 ended all-out
                p_gamma = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth_header(tok_c),
                    json={"innings": 2, "over": 0, "bucket": "0-5"},
                )
                assert p_gamma.status_code == 201

    asyncio.run(scenario())


def test_t08_mid_over_chase_win_settles_started_over_and_voids_future_over():
    async def scenario():
        settings = _make_settings()
        app = create_app(settings_override=settings)
        async with app.router.lifespan_context(app):
            store = app.state.store
            sim = app.state.simulator
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                tok_a = await _signup(client, "chase-a@example.com", "Chaser")
                tok_b = await _signup(client, "chase-b@example.com", "Waiter")

                # Innings 1: 4 runs, then 10 wickets (target = 5)
                assert await sim.emit_single_ball("demo", forced_outcome="4") is not None
                for _ in range(10):
                    assert await sim.emit_single_ball("demo", forced_outcome="W") is not None

                # Chaser predicts (2, 0, "6-10") before innings 2 starts
                p_a = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth_header(tok_a),
                    json={"innings": 2, "over": 0, "bucket": "6-10"},
                )
                assert p_a.status_code == 201

                # 2.0.1 = 1 run -> open becomes (2, 1); Waiter predicts (2, 1, "0-5")
                assert await sim.emit_single_ball("demo", forced_outcome="1") is not None
                p_b = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth_header(tok_b),
                    json={"innings": 2, "over": 1, "bucket": "0-5"},
                )
                assert p_b.status_code == 201

                # 2.0.2 = 6 runs -> target 5 reached mid-over (total 7 runs in over 0 -> "6-10")
                win_ev = await sim.emit_single_ball("demo", forced_outcome="6")
                assert win_ev is not None and win_ev.scoreboard.status == "completed"
                await asyncio.sleep(0.05)

                pending_g1 = await store.get_all_unscored_predictions("demo", game_no=1)
                assert pending_g1 == [], f"Expected no pending predictions after chase win, got {pending_g1}"

                a_preds = (
                    await client.get("/api/matches/demo/predictions/me", headers=_auth_header(tok_a))
                ).json()["predictions"]
                assert a_preds[0]["scored"] is True
                assert a_preds[0]["status"] == "scored"
                assert a_preds[0]["points"] == 10

                b_preds = (
                    await client.get("/api/matches/demo/predictions/me", headers=_auth_header(tok_b))
                ).json()["predictions"]
                assert b_preds[0]["scored"] is True
                assert b_preds[0]["status"] == "void"
                assert b_preds[0]["points"] == 0
                assert b_preds[0]["void_reason"] == "match_ended"

                lb = (await client.get("/api/matches/demo/leaderboard")).json()["leaderboard"]
                assert [(e["user_name"], e["points"], e["predictions_scored"]) for e in lb] == [
                    ("Chaser", 10, 1)
                ]

    asyncio.run(scenario())


def test_t08_recover_unscored_predictions_voids_unplayed_and_scores_played():
    async def scenario():
        settings = _make_settings()
        store = MemoryStore()
        await store.init()
        hub = RedisHub("")
        ai = AIService(settings=settings, limiter=LLMRateLimiter())
        sim = BallSimulator(settings=settings, store=store, hub=hub, ai_service=ai)

        u1 = await store.create_local_user("r1@example.com", TEST_FAN_PASSWORD, "R1", "fan")
        u2 = await store.create_local_user("r2@example.com", TEST_FAN_PASSWORD, "R2", "fan")
        u3 = await store.create_local_user("r3@example.com", TEST_FAN_PASSWORD, "R3", "fan")

        # Innings 1 all-out in over 1 (6 wickets in over 0, 1 run + 4 wickets in over 1)
        for i in range(1, 7):
            await store.append_ball("demo", 1, 0, i, True, 0, 0, None, True, "bowled", f"A{i}", "M. Starc")
        await store.append_ball("demo", 1, 1, 1, True, 1, 0, None, False, None, "A7", "P. Cummins")
        for i in range(2, 6):
            await store.append_ball("demo", 1, 1, i, True, 0, 0, None, True, "bowled", f"A{i + 5}", "P. Cummins")

        await store.create_prediction("demo", u1.id, 1, 1, "0-5")  # played (1 run) -> 10 pts
        await store.create_prediction("demo", u2.id, 1, 2, "0-5")  # unplayed -> void, 0 pts
        await store.create_prediction("demo", u3.id, 2, 0, "0-5")  # innings 2 not started -> stays pending

        settled = await sim.recover_unscored_predictions("demo")
        assert settled == 2

        p1 = (await store.get_user_predictions("demo", u1.id))[0]
        p2 = (await store.get_user_predictions("demo", u2.id))[0]
        p3 = (await store.get_user_predictions("demo", u3.id))[0]
        assert (p1.scored, p1.status, p1.points) == (True, "scored", 10)
        assert (p2.scored, p2.status, p2.points, p2.void_reason) == (True, "void", 0, "innings_ended")
        assert (p3.scored, p3.status, p3.points) == (False, "pending", None)

        # Completed match with 0 balls also voids pending predictions instead of leaving them stuck
        # (and settles leftover Game 1 p3 from the earlier game after direct advance_match_game)
        await store.advance_match_game("demo")
        await store.create_prediction("demo", u1.id, 1, 0, "0-5")
        await store.update_match_state("demo", "completed", 2)
        assert await sim.recover_unscored_predictions("demo") == 2
        assert await store.get_all_unscored_predictions("demo") == []
        g1_p3 = (await store.get_user_predictions("demo", u3.id, game_no=1))[0]
        assert (g1_p3.scored, g1_p3.status, g1_p3.points, g1_p3.void_reason) == (
            True,
            "void",
            0,
            "match_ended",
        )
        g2_p1 = (await store.get_user_predictions("demo", u1.id, game_no=2))[0]
        assert (g2_p1.scored, g2_p1.status, g2_p1.points, g2_p1.void_reason) == (
            True,
            "void",
            0,
            "match_ended",
        )

    asyncio.run(scenario())


def test_t08_postgres_store_void_and_leaderboard_queries_match_memory():
    async def scenario():
        executed: list[tuple[str, tuple[Any, ...]]] = []

        class FakeConn:
            async def execute(self, sql: str, *args: Any):
                executed.append((sql, args))
                return "UPDATE 1"

            async def fetch(self, sql: str, *args: Any):
                executed.append((sql, args))
                return []

        class FakePool:
            @asynccontextmanager
            async def acquire(self):
                yield FakeConn()

        pg = PostgresStore("postgresql://fake/db")
        pg._pool = FakePool()

        await pg.score_prediction_record(11, 10)
        await pg.void_prediction_record(12, reason="match_ended")
        await pg.get_leaderboard("demo", game_no=1)
        await pg.get_all_time_leaderboard()

        assert "status = 'scored'" in executed[0][0]
        assert "scored = FALSE" in executed[0][0]
        assert "points = 0" in executed[1][0]
        assert "status = 'void'" in executed[1][0]
        assert "void_reason = $2" in executed[1][0]
        assert executed[1][1] == (12, "match_ended")
        assert "status <> 'void'" in executed[2][0]
        assert "status <> 'void'" in executed[3][0]

    asyncio.run(scenario())


def test_t08_migration_003_is_idempotent():
    sql = Path("supabase/migrations/003_prediction_status.sql").read_text(encoding="utf-8")
    assert "ADD COLUMN IF NOT EXISTS status" in sql
    assert "ADD COLUMN IF NOT EXISTS void_reason" in sql
    assert "predictions_status_check" in sql
    assert "WHERE scored = TRUE" in sql and "status = 'pending'" in sql


def test_t08_predict_tab_removes_future_buttons_and_renders_void_state():
    src = Path("frontend/src/components/PredictTab.tsx").read_text(encoding="utf-8")
    assert 'label: "+1"' not in src
    assert 'label: "+2"' not in src
    assert "quickOvers" not in src
    assert 'id="pred-innings"' not in src
    assert 'id="pred-over"' not in src
    assert 'pred.status === "void"' in src
