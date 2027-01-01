"""T14 Always on by default tests:
- Defaults in Settings, docker-compose.yml (api-1, api-2), and .env.example are
  SIMULATOR_AUTO_START=true and SIMULATOR_INTERVAL_SECONDS=2.0.
- Auto-started app emits balls on 'demo' with inter-ball gaps <= 3.0 s.
- While auto-running with 0 viewers (across an over boundary and innings summary),
  0 AI calls are made and template commentary / deterministic summary are persisted.
"""

from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path
from typing import Any

import pytest
import yaml

from backend.ai_service import AIService
from backend.config import Settings
from backend.main import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        values[key.strip()] = val.strip()
    return values


def _extract_compose_default(raw_value: Any) -> str:
    text = str(raw_value).strip()
    match = re.fullmatch(r"\$\{[A-Z0-9_]+:-([^}]*)\}", text)
    if match:
        return match.group(1)
    return text


def test_t14_defaults_in_settings_compose_and_env_example(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SIMULATOR_AUTO_START", raising=False)
    monkeypatch.delenv("SIMULATOR_INTERVAL_SECONDS", raising=False)

    settings = Settings(_env_file=None)
    assert settings.simulator_auto_start is True
    assert settings.simulator_interval_seconds == 2.0

    monkeypatch.setenv("SIMULATOR_AUTO_START", "false")
    monkeypatch.setenv("SIMULATOR_INTERVAL_SECONDS", "1.5")
    overridden = Settings(_env_file=None)
    assert overridden.simulator_auto_start is False
    assert overridden.simulator_interval_seconds == 1.5

    compose_path = REPO_ROOT / "docker-compose.yml"
    compose = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    services = compose["services"]
    for svc_name in ("api-1", "api-2"):
        env = services[svc_name]["environment"]
        assert "SIMULATOR_AUTO_START" in env, (
            f"{svc_name} missing SIMULATOR_AUTO_START in docker-compose.yml"
        )
        assert "SIMULATOR_INTERVAL_SECONDS" in env, (
            f"{svc_name} missing SIMULATOR_INTERVAL_SECONDS in docker-compose.yml"
        )
        auto_default = _extract_compose_default(env["SIMULATOR_AUTO_START"]).lower()
        interval_default = float(_extract_compose_default(env["SIMULATOR_INTERVAL_SECONDS"]))
        assert auto_default == "true", (
            f"{svc_name} SIMULATOR_AUTO_START default expected 'true', got {auto_default!r}"
        )
        assert interval_default == 2.0, (
            f"{svc_name} SIMULATOR_INTERVAL_SECONDS default expected 2.0, got {interval_default!r}"
        )

    env_example = _parse_env_file(REPO_ROOT / ".env.example")
    assert env_example.get("SIMULATOR_AUTO_START", "").lower() == "true", (
        f".env.example SIMULATOR_AUTO_START expected 'true', got {env_example.get('SIMULATOR_AUTO_START')!r}"
    )
    assert "SIMULATOR_INTERVAL_SECONDS" in env_example, (
        ".env.example missing SIMULATOR_INTERVAL_SECONDS"
    )
    assert float(env_example["SIMULATOR_INTERVAL_SECONDS"]) == 2.0, (
        f".env.example SIMULATOR_INTERVAL_SECONDS expected 2.0, got {env_example['SIMULATOR_INTERVAL_SECONDS']!r}"
    )


def test_t14_auto_started_app_emits_balls_within_3_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SIMULATOR_AUTO_START", raising=False)
    monkeypatch.delenv("SIMULATOR_INTERVAL_SECONDS", raising=False)

    async def scenario() -> None:
        # Leave simulator_auto_start and simulator_interval_seconds at real Settings defaults.
        settings = Settings(
            _env_file=None,
            storage_mode="memory",
            use_memory_store=True,
            redis_url="",
            gemini_api_key="",
            require_shared_store=False,
        )
        assert settings.simulator_auto_start is True
        assert settings.simulator_interval_seconds == 2.0

        app = create_app(settings_override=settings)
        ball_events: list[tuple[float, dict[str, Any]]] = []
        t_start = time.monotonic()

        async with app.router.lifespan_context(app):
            assert app.state.simulator.is_running("demo") is True
            assert await app.state.hub.get_viewer_count("demo") == 0

            async with app.state.hub.subscribe("demo") as queue:
                deadline = time.monotonic() + 12.0
                while len(ball_events) < 4:
                    remaining = deadline - time.monotonic()
                    assert remaining > 0, (
                        f"Timed out waiting for 4 auto-emitted balls; got {len(ball_events)}"
                    )
                    ev = await asyncio.wait_for(queue.get(), timeout=remaining)
                    if ev.get("type") == "ball":
                        ball_events.append((time.monotonic(), ev))

        seqs = [int(ev["seq"]) for _, ev in ball_events]
        assert all(ev["match_id"] == "demo" for _, ev in ball_events)
        assert seqs == list(range(seqs[0], seqs[0] + len(seqs)))
        assert ball_events[0][0] - t_start <= 3.0, (
            f"First ball took {ball_events[0][0] - t_start:.3f}s (> 3.0s)"
        )
        gaps = [
            t_curr - t_prev
            for (t_prev, _), (t_curr, _) in zip(ball_events, ball_events[1:])
        ]
        assert all(gap <= 3.0 for gap in gaps), (
            f"Inter-ball gaps exceeded 3.0s: {[round(g, 3) for g in gaps]}"
        )

    asyncio.run(scenario())


def test_t14_zero_viewers_auto_running_makes_zero_ai_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SIMULATOR_AUTO_START", raising=False)

    ai_calls: list[str] = []

    async def spy_call_tier(self: AIService, *args: Any, **kwargs: Any) -> tuple[str | None, str | None]:
        ai_calls.append("_call_tier")
        raise AssertionError("AI _call_tier must not be called with 0 viewers")

    async def spy_batch_commentary(self: AIService, *args: Any, **kwargs: Any) -> dict[int, str]:
        ai_calls.append("generate_batch_commentary")
        raise AssertionError("AI generate_batch_commentary must not be called with 0 viewers")

    async def spy_single_commentary(self: AIService, *args: Any, **kwargs: Any) -> str:
        ai_calls.append("generate_commentary")
        raise AssertionError("AI generate_commentary must not be called with 0 viewers")

    async def spy_innings_summary(self: AIService, *args: Any, **kwargs: Any) -> dict[str, Any]:
        ai_calls.append("generate_innings_summary")
        raise AssertionError("AI generate_innings_summary must not be called with 0 viewers")

    monkeypatch.setattr(AIService, "_call_tier", spy_call_tier)
    monkeypatch.setattr(AIService, "generate_batch_commentary", spy_batch_commentary)
    monkeypatch.setattr(AIService, "generate_commentary", spy_single_commentary)
    monkeypatch.setattr(AIService, "generate_innings_summary", spy_innings_summary)

    async def scenario() -> None:
        settings = Settings(
            _env_file=None,
            storage_mode="memory",
            use_memory_store=True,
            redis_url="",
            gemini_api_key="test-key-never-called",
            simulator_interval_seconds=0.2,
            require_shared_store=False,
        )
        assert settings.simulator_auto_start is True

        app = create_app(settings_override=settings)
        commentary_updates: list[dict[str, Any]] = []
        summary_events: list[dict[str, Any]] = []

        async with app.router.lifespan_context(app):
            assert app.state.simulator.is_running("demo") is True
            assert await app.state.hub.get_viewer_count("demo") == 0

            async with app.state.hub.subscribe("demo") as queue:
                # 1. Let the auto-started simulator cross over 0 naturally with 0 viewers.
                deadline = time.monotonic() + 8.0
                over_completed = False
                while not over_completed:
                    remaining = deadline - time.monotonic()
                    assert remaining > 0, "Timed out waiting for auto-started over completion"
                    ev = await asyncio.wait_for(queue.get(), timeout=remaining)
                    if ev.get("type") == "commentary_update":
                        commentary_updates.append(ev)
                    elif ev.get("type") == "innings_summary":
                        summary_events.append(ev)
                    elif ev.get("type") == "ball" and int(ev["over_num"]) >= 1:
                        over_completed = True

                # Drain background tasks triggered by over completion.
                bg = list(app.state.simulator._bg_tasks)
                if bg:
                    await asyncio.gather(*bg, return_exceptions=False)

                # 2. Force remaining wickets in innings 1 to cross innings summary boundary
                # while the simulator stays auto-running with 0 viewers.
                for _ in range(12):
                    existing_summaries = await app.state.store.get_innings_summaries(
                        "demo", game_no=1
                    )
                    if existing_summaries:
                        break
                    ev = await app.state.simulator.emit_single_ball("demo", forced_outcome="W")
                    if ev is not None and (
                        ev.scoreboard.innings == 2 or ev.scoreboard.wickets >= 10
                    ):
                        break

                bg = list(app.state.simulator._bg_tasks)
                if bg:
                    await asyncio.gather(*bg, return_exceptions=False)

                while not queue.empty():
                    ev = queue.get_nowait()
                    if ev.get("type") == "commentary_update":
                        commentary_updates.append(ev)
                    elif ev.get("type") == "innings_summary":
                        summary_events.append(ev)

                assert await app.state.hub.get_viewer_count("demo") == 0
                balls = await app.state.store.get_game_balls("demo", game_no=1)
                assert len(balls) >= 7
                assert all(bool(b.commentary and b.commentary.strip()) for b in balls)

                summaries = await app.state.store.get_innings_summaries("demo", game_no=1)
                assert len(summaries) == 1
                assert summaries[0].get("highlights"), "Deterministic innings summary missing"
                assert len(summary_events) == 1

        assert ai_calls == [], f"Expected 0 AI calls with 0 viewers, got {ai_calls}"
        assert commentary_updates == [], (
            f"Expected 0 commentary_update events with 0 viewers, got {len(commentary_updates)}"
        )

    asyncio.run(scenario())
