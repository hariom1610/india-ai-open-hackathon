"""T10 tests: hide user_ids in public WebSocket leaderboard_update events while preserving 'You' highlight."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app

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


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _run_async(coro):
    return asyncio.run(coro)


def _assert_public_leaderboard_event_sanitized(
    ev: dict[str, Any], secret_user_ids: list[str]
) -> None:
    assert ev["type"] == "leaderboard_update"
    raw = json.dumps(ev)
    for uid in secret_user_ids:
        assert uid not in raw, f"Raw user_id leaked in WS leaderboard_update: {raw}"
    entries = ev["leaderboard"]
    assert isinstance(entries, list)
    assert len(entries) >= 1
    for entry in entries:
        assert "user_id" not in entry, f"user_id key leaked in entry: {entry}"
        assert entry.get("is_self") is False, f"Broadcast event set is_self=True: {entry}"


def test_t10_over_complete_ws_leaderboard_update_omits_user_id_and_rest_sets_is_self():
    settings = _make_settings()
    app = create_app(settings_override=settings)

    with TestClient(app) as client:
        admin_login = client.post(
            "/api/auth/login",
            json={"email": TEST_ADMIN_EMAIL, "password": TEST_ADMIN_PASSWORD},
        )
        assert admin_login.status_code == 200
        admin_tok = admin_login.json()["token"]

        fan_a = client.post(
            "/api/auth/signup",
            json={"email": "t10-a@example.com", "password": TEST_FAN_PASSWORD, "name": "Priya"},
        ).json()
        fan_b = client.post(
            "/api/auth/signup",
            json={"email": "t10-b@example.com", "password": TEST_FAN_PASSWORD, "name": "Rohan"},
        ).json()

        a_id, a_tok = fan_a["user"]["id"], fan_a["token"]
        b_id, b_tok = fan_b["user"]["id"], fan_b["token"]

        p_a = client.post(
            "/api/matches/demo/predictions",
            headers=_auth(a_tok),
            json={"innings": 1, "over": 0, "bucket": "6-10"},
        )
        p_b = client.post(
            "/api/matches/demo/predictions",
            headers=_auth(b_tok),
            json={"innings": 1, "over": 0, "bucket": "0-5"},
        )
        assert p_a.status_code == 201
        assert p_b.status_code == 201

        with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
            replay = ws.receive_json()
            assert replay["type"] == "replay_complete"

            for _ in range(6):
                sim = client.post(
                    "/api/matches/demo/simulate",
                    headers=_auth(admin_tok),
                    json={"outcome": "1"},
                )
                assert sim.status_code == 200

            lb_event = None
            for _ in range(25):
                ev = ws.receive_json()
                if ev.get("type") == "leaderboard_update":
                    lb_event = ev
                    break

            assert lb_event is not None, "Expected leaderboard_update after over completion"
            _assert_public_leaderboard_event_sanitized(lb_event, [a_id, b_id])
            assert [(e["user_name"], e["points"]) for e in lb_event["leaderboard"]] == [
                ("Priya", 10),
                ("Rohan", 3),
            ]

        # Authenticated REST keeps "You" highlight (is_self) without leaking any user_id
        lb_a_resp = client.get("/api/matches/demo/leaderboard", headers=_auth(a_tok))
        assert lb_a_resp.status_code == 200
        assert a_id not in lb_a_resp.text
        assert b_id not in lb_a_resp.text
        lb_a = lb_a_resp.json()["leaderboard"]
        assert all("user_id" not in e for e in lb_a)
        assert [(e["user_name"], e["is_self"]) for e in lb_a] == [
            ("Priya", True),
            ("Rohan", False),
        ]

        lb_b_resp = client.get("/api/matches/demo/leaderboard", headers=_auth(b_tok))
        assert lb_b_resp.status_code == 200
        assert a_id not in lb_b_resp.text
        assert b_id not in lb_b_resp.text
        lb_b = lb_b_resp.json()["leaderboard"]
        assert all("user_id" not in e for e in lb_b)
        assert [(e["user_name"], e["is_self"]) for e in lb_b] == [
            ("Priya", False),
            ("Rohan", True),
        ]

        lb_anon_resp = client.get("/api/matches/demo/leaderboard")
        assert lb_anon_resp.status_code == 200
        assert a_id not in lb_anon_resp.text
        assert b_id not in lb_anon_resp.text
        lb_anon = lb_anon_resp.json()["leaderboard"]
        assert all("user_id" not in e and e["is_self"] is False for e in lb_anon)


def test_t10_settlement_and_recovery_ws_leaderboard_updates_omit_user_id():
    async def scenario():
        settings = _make_settings()
        app = create_app(settings_override=settings)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                fan = (
                    await client.post(
                        "/api/auth/signup",
                        json={"email": "t10-settle@example.com", "password": TEST_FAN_PASSWORD, "name": "Dev"},
                    )
                ).json()
                fan_id, fan_tok = fan["user"]["id"], fan["token"]

                pred = await client.post(
                    "/api/matches/demo/predictions",
                    headers=_auth(fan_tok),
                    json={"innings": 1, "over": 0, "bucket": "0-5"},
                )
                assert pred.status_code == 201

                async with app.state.hub.subscribe("demo") as queue:
                    # Mid-over all-out triggers _settle_innings_predictions -> _settle_prediction_batch
                    for _ in range(10):
                        ev = await app.state.simulator.emit_single_ball("demo", forced_outcome="W")
                        assert ev is not None

                    pending_tasks = list(app.state.simulator._bg_tasks)
                    if pending_tasks:
                        await asyncio.gather(*pending_tasks, return_exceptions=True)

                    settle_events = []
                    while not queue.empty():
                        item = queue.get_nowait()
                        if item.get("type") == "leaderboard_update":
                            settle_events.append(item)

                    assert len(settle_events) >= 1
                    for ev in settle_events:
                        _assert_public_leaderboard_event_sanitized(ev, [fan_id])

                    # Recovery path: submit for innings 2 over 0, complete over directly in store, then recover
                    pred2 = await client.post(
                        "/api/matches/demo/predictions",
                        headers=_auth(fan_tok),
                        json={"innings": 2, "over": 0, "bucket": "6-10"},
                    )
                    assert pred2.status_code == 201

                    for b_idx in range(1, 7):
                        await app.state.store.append_ball(
                            match_id="demo",
                            game_no=1,
                            innings=2,
                            over_num=0,
                            ball_in_over=b_idx,
                            is_legal=True,
                            runs=1,
                            extras=0,
                            extra_type=None,
                            is_wicket=False,
                            wicket_type=None,
                            batter="S. Iyer",
                            bowler="M. Starc",
                        )

                    recovered = await app.state.simulator.recover_unscored_predictions("demo")
                    assert recovered == 1

                    recovery_events = []
                    while not queue.empty():
                        item = queue.get_nowait()
                        if item.get("type") == "leaderboard_update":
                            recovery_events.append(item)

                    assert len(recovery_events) == 1
                    _assert_public_leaderboard_event_sanitized(recovery_events[0], [fan_id])

    _run_async(scenario())


def test_t10_ws_endpoint_strips_user_id_from_raw_hub_leaderboard_event():
    settings = _make_settings()
    app = create_app(settings_override=settings)
    secret_uid = "secret-raw-user-id-999"

    with TestClient(app) as client:
        with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
            replay = ws.receive_json()
            assert replay["type"] == "replay_complete"

            assert client.portal is not None
            client.portal.call(
                app.state.hub.publish_event,
                "demo",
                {
                    "type": "leaderboard_update",
                    "match_id": "demo",
                    "game_no": 1,
                    "innings": 1,
                    "over": 0,
                    "leaderboard": [
                        {
                            "rank": 1,
                            "user_id": secret_uid,
                            "user_name": "Legacy Producer",
                            "points": 10,
                            "predictions_scored": 1,
                            "is_self": True,
                        }
                    ],
                },
            )

            ev = ws.receive_json()
            _assert_public_leaderboard_event_sanitized(ev, [secret_uid])
            assert ev["leaderboard"][0]["user_name"] == "Legacy Producer"


def test_t10_duplicate_names_highlight_only_authenticated_user():
    settings = _make_settings()
    app = create_app(settings_override=settings)

    with TestClient(app) as client:
        admin_tok = client.post(
            "/api/auth/login",
            json={"email": TEST_ADMIN_EMAIL, "password": TEST_ADMIN_PASSWORD},
        ).json()["token"]

        alex_1 = client.post(
            "/api/auth/signup",
            json={"email": "alex1@example.com", "password": TEST_FAN_PASSWORD, "name": "Alex"},
        ).json()
        alex_2 = client.post(
            "/api/auth/signup",
            json={"email": "alex2@example.com", "password": TEST_FAN_PASSWORD, "name": "Alex"},
        ).json()

        a1_id, a1_tok = alex_1["user"]["id"], alex_1["token"]
        a2_id, a2_tok = alex_2["user"]["id"], alex_2["token"]

        assert client.post(
            "/api/matches/demo/predictions",
            headers=_auth(a1_tok),
            json={"innings": 1, "over": 0, "bucket": "0-5"},
        ).status_code == 201
        assert client.post(
            "/api/matches/demo/predictions",
            headers=_auth(a2_tok),
            json={"innings": 1, "over": 0, "bucket": "6-10"},
        ).status_code == 201

        with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
            assert ws.receive_json()["type"] == "replay_complete"
            for _ in range(6):
                assert client.post(
                    "/api/matches/demo/simulate",
                    headers=_auth(admin_tok),
                    json={"outcome": "1"},
                ).status_code == 200

            lb_event = None
            for _ in range(25):
                ev = ws.receive_json()
                if ev.get("type") == "leaderboard_update":
                    lb_event = ev
                    break

            assert lb_event is not None
            _assert_public_leaderboard_event_sanitized(lb_event, [a1_id, a2_id])

        # Alex 2 scored 10 (exact 6-10), Alex 1 scored 3 (adjacent 0-5)
        lb_for_a1 = client.get("/api/matches/demo/leaderboard", headers=_auth(a1_tok))
        assert a1_id not in lb_for_a1.text and a2_id not in lb_for_a1.text
        assert [(e["rank"], e["points"], e["is_self"]) for e in lb_for_a1.json()["leaderboard"]] == [
            (1, 10, False),
            (2, 3, True),
        ]

        lb_for_a2 = client.get("/api/matches/demo/leaderboard", headers=_auth(a2_tok))
        assert a1_id not in lb_for_a2.text and a2_id not in lb_for_a2.text
        assert [(e["rank"], e["points"], e["is_self"]) for e in lb_for_a2.json()["leaderboard"]] == [
            (1, 10, True),
            (2, 3, False),
        ]
