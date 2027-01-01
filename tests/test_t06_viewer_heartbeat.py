"""T06 Viewer heartbeat tests: viewer stays counted past 5 minutes via periodic
20s refresh and drops to zero cleanly on WebSocket disconnect.
"""

from __future__ import annotations

import asyncio
import json
import socket
from types import SimpleNamespace
from typing import Any

import pytest
import uvicorn
import websockets

from backend.config import Settings
from backend.main import create_app, run_viewer_heartbeat
from backend.redis_hub import RedisHub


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


class ControlledClock:
    """Deterministic fake clock plus barrier-controlled async sleep."""

    def __init__(self, start_mono: float = 1000.0, start_wall: float = 1_700_000_000.0) -> None:
        self._start_mono = start_mono
        self._mono = start_mono
        self._wall = start_wall
        self.sleep_delays: list[float] = []
        self.completed_sleeps = 0
        self.cancelled_sleeps = 0
        self._sleeping = asyncio.Event()
        self._release: asyncio.Event | None = None

    @property
    def elapsed(self) -> float:
        return self._mono - self._start_mono

    def monotonic(self) -> float:
        return self._mono

    def time(self) -> float:
        return self._wall

    def advance(self, seconds: float) -> None:
        self._mono += seconds
        self._wall += seconds

    async def wait_until_sleeping(self, timeout: float = 1.0) -> bool:
        try:
            await asyncio.wait_for(self._sleeping.wait(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False

    def release_next_sleep(self) -> None:
        assert self._release is not None, "No heartbeat sleep is waiting to be released"
        release = self._release
        self._release = None
        self._sleeping.clear()
        release.set()

    async def sleep(self, delay: float) -> None:
        self.sleep_delays.append(delay)
        release = asyncio.Event()
        self._release = release
        self._sleeping.set()
        try:
            await release.wait()
            self.completed_sleeps += 1
        except asyncio.CancelledError:
            self.cancelled_sleeps += 1
            self._sleeping.clear()
            self._release = None
            raise


def _make_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "storage_mode": "memory",
        "use_memory_store": True,
        "redis_url": "redis://127.0.0.1:6399/0",
        "gemini_api_key": "",
        "simulator_auto_start": False,
        "simulator_interval_seconds": 1.0,
        "require_shared_store": False,
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def test_t06_viewer_stays_counted_after_5_minutes_and_zero_after_disconnect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = ControlledClock()
    fake_time = SimpleNamespace(monotonic=clock.monotonic, time=clock.time)
    monkeypatch.setattr("backend.redis_hub.time", fake_time)

    async def scenario() -> None:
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
        url = f"ws://127.0.0.1:{port}/ws?matchId=demo&since=0"

        try:
            await _wait_for_port("127.0.0.1", port)
            app.state.viewer_heartbeat_sleep = clock.sleep

            ws = await websockets.connect(url, open_timeout=10, proxy=None)
            try:
                # Wait until initial replay completes so viewer is definitely registered.
                while True:
                    raw = await asyncio.wait_for(ws.recv(), timeout=5)
                    ev = json.loads(raw)
                    if ev.get("type") == "replay_complete":
                        break

                assert await app.state.hub.get_viewer_count("demo") == 1

                # Advance 5 minutes (300 s) in 20 s heartbeat intervals.
                for step in range(1, 16):
                    parked = await clock.wait_until_sleeping(timeout=0.5)
                    clock.advance(19.0)
                    count_before = await app.state.hub.get_viewer_count("demo")
                    assert count_before == 1, (
                        f"Viewer expired at t={clock.elapsed:.0f}s (step {step}, expected 1, got {count_before})"
                    )
                    clock.advance(1.0)
                    if parked:
                        clock.release_next_sleep()
                        assert await clock.wait_until_sleeping(timeout=2.0), (
                            f"Heartbeat did not re-enter sleep after refresh at t={clock.elapsed:.0f}s"
                        )
                    count_after = await app.state.hub.get_viewer_count("demo")
                    assert count_after == 1, (
                        f"Viewer expired at t={clock.elapsed:.0f}s (step {step}, expected 1, got {count_after})"
                    )

                assert clock.elapsed == 300.0
                assert clock.completed_sleeps == 15
                assert all(d == 20.0 for d in clock.sleep_delays), (
                    f"Expected 20s heartbeat intervals, got {clock.sleep_delays}"
                )

                # Still counted 59 s after the 5-minute refresh.
                clock.advance(59.0)
                assert await app.state.hub.get_viewer_count("demo") == 1
            finally:
                await ws.close()

            # Wait briefly for server handler finally block to cancel heartbeat & remove viewer.
            deadline = asyncio.get_running_loop().time() + 2.0
            while asyncio.get_running_loop().time() < deadline:
                if await app.state.hub.get_viewer_count("demo") == 0 and clock.cancelled_sleeps == 1:
                    break
                await asyncio.sleep(0.02)

            assert await app.state.hub.get_viewer_count("demo") == 0
            assert clock.cancelled_sleeps == 1
            dangling = [
                t for t in asyncio.all_tasks()
                if not t.done() and "run_viewer_heartbeat" in repr(t.get_coro())
            ]
            assert not dangling, f"Dangling heartbeat tasks remain: {dangling}"
        finally:
            server.should_exit = True
            await asyncio.wait_for(server_task, timeout=10)

    asyncio.run(scenario())


def test_t06_config_defaults_and_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VIEWER_TTL_SECONDS", raising=False)
    monkeypatch.delenv("VIEWER_HEARTBEAT_INTERVAL_SECONDS", raising=False)
    defaults = Settings(_env_file=None)
    assert defaults.viewer_ttl_seconds == 60
    assert defaults.viewer_heartbeat_interval_seconds == 20.0

    monkeypatch.setenv("VIEWER_TTL_SECONDS", "90")
    monkeypatch.setenv("VIEWER_HEARTBEAT_INTERVAL_SECONDS", "15.5")
    custom = Settings(_env_file=None)
    assert custom.viewer_ttl_seconds == 90
    assert custom.viewer_heartbeat_interval_seconds == 15.5


def test_t06_heartbeat_recovers_from_transient_refresh_error() -> None:
    async def scenario() -> None:
        clock = ControlledClock()
        hub = RedisHub(
            "",
            wall_clock_fn=clock.time,
            monotonic_fn=clock.monotonic,
        )
        await hub.register_viewer("demo", "conn-err", ttl_seconds=60)

        original_register = hub.register_viewer
        attempts = 0

        async def flaky_register(match_id: str, conn_id: str, ttl_seconds: int = 60) -> None:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("transient Redis blip")
            await original_register(match_id, conn_id, ttl_seconds=ttl_seconds)

        hub.register_viewer = flaky_register  # type: ignore[method-assign]

        task = asyncio.create_task(
            run_viewer_heartbeat(
                hub=hub,
                match_id="demo",
                conn_id="conn-err",
                interval_seconds=20.0,
                ttl_seconds=60,
                sleep_fn=clock.sleep,
            )
        )
        try:
            for _ in range(15):
                assert await clock.wait_until_sleeping(timeout=2.0)
                clock.advance(20.0)
                clock.release_next_sleep()
            assert await clock.wait_until_sleeping(timeout=2.0)
            assert attempts == 15
            assert await hub.get_viewer_count("demo") == 1
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        assert clock.cancelled_sleeps == 1
        await hub.remove_viewer("demo", "conn-err")
        assert await hub.get_viewer_count("demo") == 0

    asyncio.run(scenario())


class _FakeSortedSetPipeline:
    def __init__(self, store: dict[str, dict[str, float]], expiries: dict[str, int]) -> None:
        self._store = store
        self._expiries = expiries
        self._ops: list[tuple[str, tuple[Any, ...]]] = []

    def zremrangebyscore(self, key: str, _min: str, max_score: float) -> _FakeSortedSetPipeline:
        self._ops.append(("zremrangebyscore", (key, max_score)))
        return self

    def zadd(self, key: str, mapping: dict[str, float]) -> _FakeSortedSetPipeline:
        self._ops.append(("zadd", (key, mapping)))
        return self

    def expire(self, key: str, seconds: int) -> _FakeSortedSetPipeline:
        self._ops.append(("expire", (key, seconds)))
        return self

    def zcard(self, key: str) -> _FakeSortedSetPipeline:
        self._ops.append(("zcard", (key,)))
        return self

    async def execute(self) -> list[Any]:
        results: list[Any] = []
        for op, args in self._ops:
            if op == "zremrangebyscore":
                key, max_score = args
                zset = self._store.setdefault(key, {})
                removed = [m for m, s in zset.items() if s <= max_score]
                for m in removed:
                    zset.pop(m, None)
                results.append(len(removed))
            elif op == "zadd":
                key, mapping = args
                zset = self._store.setdefault(key, {})
                zset.update(mapping)
                results.append(len(mapping))
            elif op == "expire":
                key, seconds = args
                self._expiries[key] = seconds
                results.append(True)
            elif op == "zcard":
                key = args[0]
                results.append(len(self._store.get(key, {})))
        return results


class _FakeAsyncRedis:
    def __init__(self) -> None:
        self.zsets: dict[str, dict[str, float]] = {}
        self.expiries: dict[str, int] = {}

    def pipeline(self) -> _FakeSortedSetPipeline:
        return _FakeSortedSetPipeline(self.zsets, self.expiries)

    async def zrem(self, key: str, member: str) -> int:
        zset = self.zsets.get(key)
        if zset and member in zset:
            del zset[member]
            return 1
        return 0


def test_t06_redis_and_memory_paths_use_injected_clock_and_prune_expired() -> None:
    async def scenario() -> None:
        clock = ControlledClock()

        # Memory mode: stale viewer pruned on register_viewer; active viewer refreshed past 5 minutes.
        mem_hub = RedisHub("", wall_clock_fn=clock.time, monotonic_fn=clock.monotonic)
        await mem_hub.register_viewer("demo", "stale", ttl_seconds=60)
        clock.advance(61.0)
        await mem_hub.register_viewer("demo", "active", ttl_seconds=60)
        assert "stale" not in mem_hub._mem_viewers.get("demo", {})
        assert await mem_hub.get_viewer_count("demo") == 1

        # Redis mode: heartbeat refreshes sorted set expiry past 5 minutes; remove drops to 0.
        redis_clock = ControlledClock()
        redis_hub = RedisHub("", wall_clock_fn=redis_clock.time, monotonic_fn=redis_clock.monotonic)
        fake_redis = _FakeAsyncRedis()
        redis_hub._client = fake_redis
        redis_hub._using_redis = True

        await redis_hub.register_viewer("demo", "ws-r1", ttl_seconds=60)
        assert fake_redis.expiries["viewers:demo"] == 90

        for _ in range(15):
            redis_clock.advance(20.0)
            await redis_hub.register_viewer("demo", "ws-r1", ttl_seconds=60)
            assert await redis_hub.get_viewer_count("demo") == 1

        assert redis_clock.elapsed == 300.0
        await redis_hub.remove_viewer("demo", "ws-r1")
        assert await redis_hub.get_viewer_count("demo") == 0

    asyncio.run(scenario())


def test_t06_disconnect_waits_for_inflight_heartbeat_and_missing_match_skips_registration() -> None:
    async def scenario() -> None:
        clock = ControlledClock()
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
        try:
            await _wait_for_port("127.0.0.1", port)
            hub = RedisHub("", wall_clock_fn=clock.time, monotonic_fn=clock.monotonic)
            app.state.hub = hub
            app.state.viewer_heartbeat_sleep = clock.sleep

            # Missing match must not register a viewer or start a heartbeat sleep.
            bad_url = f"ws://127.0.0.1:{port}/ws?matchId=does-not-exist&since=0"
            ws_bad = await websockets.connect(bad_url, open_timeout=10, proxy=None)
            err = json.loads(await asyncio.wait_for(ws_bad.recv(), timeout=5))
            assert err["type"] == "error" and err["code"] == "not_found"
            await ws_bad.close()
            assert clock.sleep_delays == []
            assert await hub.get_viewer_count("does-not-exist") == 0

            # In-flight refresh at disconnect must be cancelled & awaited before remove_viewer.
            events: list[str] = []
            refresh_started = asyncio.Event()
            original_register = hub.register_viewer
            original_remove = hub.remove_viewer
            calls = 0

            async def tracked_register(match_id: str, conn_id: str, ttl_seconds: int = 60) -> None:
                nonlocal calls
                calls += 1
                if calls == 1:
                    events.append("register_initial")
                    await original_register(match_id, conn_id, ttl_seconds=ttl_seconds)
                    return
                events.append("refresh_started")
                refresh_started.set()
                await asyncio.sleep(5.0)
                await original_register(match_id, conn_id, ttl_seconds=ttl_seconds)
                events.append("refresh_finished")

            async def tracked_remove(match_id: str, conn_id: str) -> None:
                events.append("remove")
                await original_remove(match_id, conn_id)

            hub.register_viewer = tracked_register  # type: ignore[method-assign]
            hub.remove_viewer = tracked_remove  # type: ignore[method-assign]

            url = f"ws://127.0.0.1:{port}/ws?matchId=demo&since=0"
            ws = await websockets.connect(url, open_timeout=10, proxy=None)
            while True:
                ev = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                if ev.get("type") == "replay_complete":
                    break

            assert await clock.wait_until_sleeping(timeout=2.0)
            clock.release_next_sleep()
            await asyncio.wait_for(refresh_started.wait(), timeout=2.0)

            await ws.close()
            deadline = asyncio.get_running_loop().time() + 2.0
            while asyncio.get_running_loop().time() < deadline:
                if "remove" in events:
                    break
                await asyncio.sleep(0.02)

            assert events == ["register_initial", "refresh_started", "remove"]
            assert await hub.get_viewer_count("demo") == 0
        finally:
            server.should_exit = True
            await asyncio.wait_for(server_task, timeout=10)

    asyncio.run(scenario())
