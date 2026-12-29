"""T02 Connection limits tests: >=200 per-IP WS limit in backend & Nginx,
configurable via WS_MAX_CONNECTIONS_PER_IP, and 60 concurrent clients from one IP.
"""

from __future__ import annotations

import asyncio
import json
import re
import socket
from pathlib import Path
from typing import Any

import pytest
import uvicorn
import websockets
from websockets.exceptions import ConnectionClosed

from backend.config import Settings
from backend.main import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent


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


def _extract_nginx_ws_limit(config_text: str) -> int:
    matches = re.findall(r"limit_conn\s+ws_conn_limit\s+(\d+)\s*;", config_text)
    assert len(matches) == 1, f"Expected exactly one ws_conn_limit directive, found: {matches}"
    return int(matches[0])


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


def test_t02_default_and_nginx_connection_limits_at_least_200(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("WS_MAX_CONNECTIONS_PER_IP", raising=False)
    default_settings = Settings(_env_file=None)
    assert default_settings.ws_max_connections_per_ip >= 200

    monkeypatch.setenv("WS_MAX_CONNECTIONS_PER_IP", "275")
    custom_settings = Settings(_env_file=None)
    assert custom_settings.ws_max_connections_per_ip == 275

    nginx_conf = (REPO_ROOT / "nginx" / "nginx.conf").read_text(encoding="utf-8")
    assert _extract_nginx_ws_limit(nginx_conf) >= 200

    loadtest_conf_path = REPO_ROOT / "nginx" / "nginx.loadtest.conf"
    if loadtest_conf_path.exists():
        loadtest_conf = loadtest_conf_path.read_text(encoding="utf-8")
        assert _extract_nginx_ws_limit(loadtest_conf) >= 200

    env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    env_match = re.search(r"^WS_MAX_CONNECTIONS_PER_IP=(\d+)\s*$", env_example, re.MULTILINE)
    assert env_match is not None, ".env.example must define WS_MAX_CONNECTIONS_PER_IP"
    assert int(env_match.group(1)) >= 200

    compose_text = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    compose_defaults = re.findall(
        r"WS_MAX_CONNECTIONS_PER_IP:\s*\$\{WS_MAX_CONNECTIONS_PER_IP:-(\d+)\}",
        compose_text,
    )
    assert len(compose_defaults) >= 3, (
        f"Expected WS_MAX_CONNECTIONS_PER_IP default on api-1, api-2, and nginx; got {compose_defaults}"
    )
    assert all(int(val) >= 200 for val in compose_defaults)


def test_t02_60_concurrent_clients_single_ip_connect_and_receive_balls() -> None:
    async def scenario() -> None:
        client_count = 60
        expected_balls = 3
        port = _find_free_port()
        # Use the real default ws_max_connections_per_ip from Settings (do not override).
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

        sockets: list[Any] = []
        ready_errors: list[str] = []
        try:
            await _wait_for_port("127.0.0.1", port)

            async def _open_and_wait_replay(idx: int) -> None:
                try:
                    ws = await websockets.connect(url, open_timeout=10, proxy=None)
                    sockets.append(ws)
                    while True:
                        raw = await asyncio.wait_for(ws.recv(), timeout=10)
                        ev = json.loads(raw)
                        if ev.get("type") == "error":
                            ready_errors.append(
                                f"client {idx}: error={ev.get('code')} ({ev.get('message')})"
                            )
                            return
                        if ev.get("type") == "replay_complete":
                            return
                except Exception as exc:
                    ready_errors.append(f"client {idx}: {type(exc).__name__}: {exc}")

            await asyncio.gather(*(_open_and_wait_replay(i) for i in range(client_count)))
            assert not ready_errors, (
                f"{len(ready_errors)}/{client_count} clients failed to connect: "
                f"{ready_errors[:5]}"
            )
            assert len(sockets) == client_count

            # Emit balls while all 60 clients remain connected concurrently.
            emitted_seqs: list[int] = []
            for outcome in ("1", "4", "W")[:expected_balls]:
                ev = await app.state.simulator.emit_single_ball("demo", forced_outcome=outcome)
                assert ev is not None
                emitted_seqs.append(ev.seq)

            async def _collect_balls(ws: Any) -> list[int]:
                received: list[int] = []
                while len(received) < expected_balls:
                    raw = await asyncio.wait_for(ws.recv(), timeout=10)
                    ev = json.loads(raw)
                    if ev.get("type") == "ball":
                        received.append(int(ev["seq"]))
                    elif ev.get("type") == "error":
                        raise AssertionError(f"Unexpected WS error: {ev}")
                return received

            all_received = await asyncio.gather(*(_collect_balls(ws) for ws in sockets))
            for idx, seqs in enumerate(all_received):
                assert seqs == emitted_seqs, f"client {idx} received {seqs}, expected {emitted_seqs}"
        finally:
            await asyncio.gather(*(ws.close() for ws in sockets), return_exceptions=True)
            server.should_exit = True
            await asyncio.wait_for(server_task, timeout=10)

    asyncio.run(scenario())


def test_t02_custom_ws_max_connections_per_ip_enforced_concurrently() -> None:
    async def scenario() -> None:
        port = _find_free_port()
        app = create_app(settings_override=_make_settings(ws_max_connections_per_ip=3))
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

        accepted: list[Any] = []
        rejected_codes: list[str] = []
        try:
            await _wait_for_port("127.0.0.1", port)

            async def _connect_once() -> None:
                ws = await websockets.connect(url, open_timeout=10, proxy=None)
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=10)
                    ev = json.loads(raw)
                    if ev.get("type") == "error":
                        rejected_codes.append(str(ev.get("code")))
                        await ws.close()
                        return
                    while ev.get("type") != "replay_complete":
                        raw = await asyncio.wait_for(ws.recv(), timeout=10)
                        ev = json.loads(raw)
                    accepted.append(ws)
                except ConnectionClosed:
                    rejected_codes.append("closed")
                    await ws.close()

            await asyncio.gather(*(_connect_once() for _ in range(5)))
            assert len(accepted) == 3, f"Expected 3 accepted sockets, got {len(accepted)}"
            assert rejected_codes == ["too_many_connections", "too_many_connections"], (
                f"Expected 2 too_many_connections rejections, got {rejected_codes}"
            )

            # Release one connection and verify the slot is freed cleanly.
            await accepted.pop().close()
            for _ in range(20):
                try:
                    ws = await websockets.connect(url, open_timeout=5, proxy=None)
                    ev = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                    if ev.get("type") != "error":
                        accepted.append(ws)
                        break
                    await ws.close()
                except Exception:
                    pass
                await asyncio.sleep(0.05)
            assert len(accepted) == 3, "Expected freed slot to allow a replacement connection"
        finally:
            await asyncio.gather(*(ws.close() for ws in accepted), return_exceptions=True)
            server.should_exit = True
            await asyncio.wait_for(server_task, timeout=10)

    asyncio.run(scenario())
