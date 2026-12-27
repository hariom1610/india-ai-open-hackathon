"""Multi-server integration tests using real Redis and local Supabase/Postgres.

Requires:
  REDIS_URL (e.g. redis://127.0.0.1:6379/0)
  TEST_DATABASE_URL (local Supabase Postgres stack ONLY — never production)

Run explicitly when local services are up:
  pytest tests/test_multiserver_integration.py -v
"""

from __future__ import annotations

import asyncio
import os

import httpx
import pytest

from backend.config import Settings
from backend.main import create_app

REDIS_URL = os.environ.get("REDIS_URL", "").strip()
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "").strip()

pytestmark = pytest.mark.skipif(
    not (REDIS_URL and TEST_DATABASE_URL),
    reason="Requires live REDIS_URL and local TEST_DATABASE_URL (local Supabase stack).",
)


def _make_server_settings() -> Settings:
    return Settings(
        _env_file=None,
        storage_mode="supabase",
        use_memory_store=False,
        database_url=TEST_DATABASE_URL,
        redis_url=REDIS_URL,
        require_shared_store=True,
        gemini_api_key="",  # zero real AI spend in integration tests
        simulator_auto_start=False,
        simulator_interval_seconds=0.3,
    )


def test_multiserver_shared_pause_and_match_restart():
    async def scenario():
        settings = _make_server_settings()
        app1 = create_app(settings_override=settings)
        app2 = create_app(settings_override=settings)

        async with app1.router.lifespan_context(app1), app2.router.lifespan_context(app2):
            # Pause from server 1 -> server 2 sees paused state via Redis
            await app1.state.simulator.start("demo")
            await app1.state.simulator.stop("demo")
            assert await app2.state.simulator.is_running_shared("demo") is False

            # Zero viewers -> viewer count 0 across both servers
            assert await app1.state.hub.get_viewer_count("demo") == 0
            assert await app2.state.hub.get_viewer_count("demo") == 0

            # Viewer on server 1 is visible on server 2
            await app1.state.hub.register_viewer("demo", "itest-conn-1", ttl_seconds=30)
            assert await app2.state.hub.get_viewer_count("demo") >= 1
            await app1.state.hub.remove_viewer("demo", "itest-conn-1")

            # Shared match state via Postgres across both servers
            t1 = httpx.ASGITransport(app=app1)
            t2 = httpx.ASGITransport(app=app2)
            async with (
                httpx.AsyncClient(transport=t1, base_url="http://api1") as c1,
                httpx.AsyncClient(transport=t2, base_url="http://api2") as c2,
            ):
                r1 = await c1.get("/api/matches/demo/scoreboard")
                r2 = await c2.get("/api/matches/demo/scoreboard")
                assert r1.status_code == 200 and r2.status_code == 200
                assert r1.json()["last_seq"] == r2.json()["last_seq"]

    asyncio.run(scenario())
