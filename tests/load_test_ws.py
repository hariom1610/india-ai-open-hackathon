"""WebSocket Load & Reconnect Catch-Up Test for Krikbuzz Live.

Verifies:
1. 50 concurrent WebSocket clients connect to /ws?matchId=demo&since=0.
2. Every emitted ball reaches ALL 50 clients in < 1,000ms (max receipt spread).
3. Force-disconnect 10 clients for ~7 seconds while new balls keep emitting,
   then reconnect them with since=<last_seq>.
4. ZERO missed balls, ZERO duplicates, and strictly increasing integer seq order.

Usage:
  # Default automated mode (starts a real local uvicorn TCP server on a free port):
  python tests/load_test_ws.py

  # External target mode (e.g., Nginx / Docker Compose running on port 8080):
  python tests/load_test_ws.py --url ws://localhost:8080/ws --match-id demo
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import sys
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Ensure repo root is importable when invoked as a script
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import uvicorn
import websockets


@dataclass
class ClientState:
    client_id: int
    seqs: list[int] = field(default_factory=list)
    duplicates: list[int] = field(default_factory=list)
    order_violations: list[tuple[int, int]] = field(default_factory=list)
    seen: set[int] = field(default_factory=set)
    receipt_times: dict[int, float] = field(default_factory=dict)
    reconnected_from: int | None = None
    error: str | None = None

    def record_ball(self, seq: int, now_ms: float) -> None:
        if seq in self.seen:
            self.duplicates.append(seq)
            return
        if self.seqs and seq <= self.seqs[-1]:
            self.order_violations.append((self.seqs[-1], seq))
        self.seen.add(seq)
        self.seqs.append(seq)
        self.receipt_times[seq] = now_ms

    @property
    def last_seq(self) -> int:
        return self.seqs[-1] if self.seqs else 0


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _start_local_uvicorn(port: int, sim_interval: float) -> tuple[uvicorn.Server, threading.Thread]:
    """Start a real uvicorn TCP server with ws_max_connections_per_ip=100 for local load test."""
    from backend.config import Settings
    from backend.main import create_app

    settings = Settings(
        _env_file=None,
        storage_mode="memory",
        use_memory_store=True,
        redis_url="redis://127.0.0.1:6399/0",  # clean memory fallback
        gemini_api_key="",  # deterministic fast mode
        simulator_auto_start=True,
        simulator_interval_seconds=sim_interval,
        ws_max_connections_per_ip=100,  # local single-IP load test override ONLY
    )
    app = create_app(settings_override=settings)
    config = uvicorn.Config(
        app=app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        ws="websockets",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    return server, thread


async def _wait_for_port(host: str, port: int, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            reader, writer = await asyncio.open_connection(host, port)
            writer.close()
            await writer.wait_closed()
            return
        except OSError:
            await asyncio.sleep(0.1)
    raise RuntimeError(f"Server did not open {host}:{port} within {timeout}s")


async def _client_reader(
    ws_url: str,
    match_id: str,
    since: int,
    state: ClientState,
    stop_event: asyncio.Event,
    connected_event: asyncio.Event | None = None,
) -> None:
    url = f"{ws_url}?matchId={match_id}&since={since}"
    try:
        async with websockets.connect(url, open_timeout=10, ping_interval=None) as ws:
            if connected_event is not None:
                connected_event.set()
            while not stop_event.is_set():
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=0.5)
                except asyncio.TimeoutError:
                    continue
                msg = json.loads(raw)
                if msg.get("type") == "ball":
                    seq = int(msg["seq"])
                    now_ms = time.perf_counter() * 1000.0
                    state.record_ball(seq, now_ms)
    except asyncio.CancelledError:
        return
    except Exception as exc:
        state.error = str(exc)


async def run_load_test(
    ws_url: str,
    match_id: str,
    total_clients: int = 50,
    disconnect_count: int = 10,
    disconnect_seconds: float = 7.0,
    live_observe_balls: int = 3,
    post_reconnect_seconds: float = 3.0,
    max_spread_ms: float = 1000.0,
    mode_label: str = "external",
) -> int:
    print(f"=== Krikbuzz Live WebSocket Load Test ({mode_label}) ===")
    print(f"Target: {ws_url}?matchId={match_id}")
    print(f"Clients: {total_clients} | Disconnect subset: {disconnect_count} for {disconnect_seconds:.1f}s")

    clients = [ClientState(client_id=i) for i in range(total_clients)]
    stop_events = [asyncio.Event() for _ in range(total_clients)]
    connected_events = [asyncio.Event() for _ in range(total_clients)]
    tasks: list[asyncio.Task[None]] = []

    # 1. Connect all 50 clients concurrently
    t0 = time.perf_counter()
    for i in range(total_clients):
        tasks.append(
            asyncio.create_task(
                _client_reader(ws_url, match_id, 0, clients[i], stop_events[i], connected_events[i])
            )
        )
    await asyncio.wait_for(asyncio.gather(*(e.wait() for e in connected_events)), timeout=15.0)
    connect_ms = (time.perf_counter() - t0) * 1000.0
    print(f"[PASS] Connected {total_clients}/{total_clients} clients in {connect_ms:.1f}ms")

    # 2. Wait until all 50 clients have received at least `live_observe_balls` new balls
    wait_start = time.monotonic()
    while time.monotonic() - wait_start < 25.0:
        min_seen = min(len(c.seqs) for c in clients)
        if min_seen >= live_observe_balls:
            break
        await asyncio.sleep(0.2)

    baseline_max_seq = max(c.last_seq for c in clients)
    baseline_min_seq = min(c.last_seq for c in clients)
    if baseline_min_seq < live_observe_balls:
        print(f"[FAIL] Not all clients received {live_observe_balls} balls (min={baseline_min_seq}, max={baseline_max_seq})")
        for e in stop_events:
            e.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        return 1

    # Record balls emitted while all 50 clients are simultaneously connected (pre-disconnect)
    pre_disconnect_seqs = sorted(set.intersection(*(c.seen for c in clients)))

    # 3. Force-disconnect 10 clients for `disconnect_seconds`
    disconnected_ids = list(range(disconnect_count))
    for cid in disconnected_ids:
        clients[cid].reconnected_from = clients[cid].last_seq
        stop_events[cid].set()
        tasks[cid].cancel()
    await asyncio.gather(*(tasks[cid] for cid in disconnected_ids), return_exceptions=True)
    print(
        f"[INFO] Force-disconnected clients {disconnected_ids[0]}..{disconnected_ids[-1]} "
        f"for {disconnect_seconds:.1f}s (last_seq snapshots: "
        f"{[clients[cid].reconnected_from for cid in disconnected_ids]})"
    )

    await asyncio.sleep(disconnect_seconds)

    # Snapshot max seq emitted while the 10 clients were offline
    seq_at_reconnect_start = max(c.last_seq for c in clients[disconnect_count:])

    # 4. Reconnect those 10 clients using since=<last_seq>
    reconn_events: list[asyncio.Event] = []
    for cid in disconnected_ids:
        new_stop = asyncio.Event()
        new_conn = asyncio.Event()
        stop_events[cid] = new_stop
        reconn_events.append(new_conn)
        since_val = clients[cid].reconnected_from or 0
        tasks[cid] = asyncio.create_task(
            _client_reader(ws_url, match_id, since_val, clients[cid], new_stop, new_conn)
        )
    await asyncio.wait_for(asyncio.gather(*(e.wait() for e in reconn_events)), timeout=15.0)
    print(f"[PASS] Reconnected {disconnect_count} clients with since=<last_seq>")

    # 5. Let all 50 clients receive live balls together after reconnect
    await asyncio.sleep(post_reconnect_seconds)

    # Shutdown all clients cleanly
    for e in stop_events:
        e.set()
    await asyncio.gather(*tasks, return_exceptions=True)

    # 6. Evaluate assertions
    # Determine common max seq reached by stay-connected clients
    stay_connected = [clients[i] for i in range(disconnect_count, total_clients)]
    max_seq = max(c.last_seq for c in stay_connected)
    min_stay_seq = min(c.last_seq for c in stay_connected)
    target_max_seq = min_stay_seq
    expected_seqs = list(range(1, target_max_seq + 1))

    errors: list[str] = []
    total_dups = sum(len(c.duplicates) for c in clients)
    total_order_viols = sum(len(c.order_violations) for c in clients)
    client_errors = [f"client {c.client_id}: {c.error}" for c in clients if c.error]

    if client_errors:
        errors.append(f"Client socket errors: {client_errors[:5]}")
    if total_dups > 0:
        errors.append(f"Duplicate balls detected: total={total_dups}")
    if total_order_viols > 0:
        errors.append(f"Order violations detected: total={total_order_viols}")

    missed_report: dict[int, list[int]] = {}
    for c in clients:
        missing = [s for s in expected_seqs if s not in c.seen]
        if missing:
            missed_report[c.client_id] = missing
    if missed_report:
        errors.append(f"Missed balls (seq 1..{target_max_seq}): {dict(list(missed_report.items())[:5])}")

    # Broadcast latency spread across ALL 50 clients for TRUE live balls only
    # (excludes balls emitted while the 10 clients were offline and replayed on reconnect)
    seq_spreads: dict[int, float] = {}
    for seq in pre_disconnect_seqs:
        times = [c.receipt_times[seq] for c in clients if seq in c.receipt_times]
        if len(times) == total_clients:
            seq_spreads[seq] = max(times) - min(times)

    post_reconnect_seqs = sorted(
        s for s in set.intersection(*(c.seen for c in clients))
        if s > seq_at_reconnect_start
    )
    for seq in post_reconnect_seqs:
        times = [c.receipt_times[seq] for c in clients if seq in c.receipt_times]
        if len(times) == total_clients:
            seq_spreads[seq] = max(times) - min(times)

    max_observed_spread = max(seq_spreads.values()) if seq_spreads else 0.0
    avg_observed_spread = (sum(seq_spreads.values()) / len(seq_spreads)) if seq_spreads else 0.0
    if not seq_spreads:
        errors.append("No shared live balls measured across all 50 clients.")
    elif max_observed_spread >= max_spread_ms:
        errors.append(
            f"Fan-out latency spread exceeded {max_spread_ms:.0f}ms: max={max_observed_spread:.1f}ms"
        )

    print("\n--- Metrics Summary ---")
    print(f"Total balls verified (1..{target_max_seq}): {len(expected_seqs)} (max emitted: {max_seq})")
    print(f"Shared 50-client live balls measured: {len(seq_spreads)}")
    print(f"Fan-out spread (1st -> 50th client): avg={avg_observed_spread:.2f}ms | max={max_observed_spread:.2f}ms (SLA < {max_spread_ms:.0f}ms)")
    print(f"Missed balls across all {total_clients} clients: {sum(len(v) for v in missed_report.values())}")
    print(f"Duplicate balls across all {total_clients} clients: {total_dups}")
    print(f"Strict seq order violations: {total_order_viols}")

    if errors:
        print("\n[FAIL] Load test failed:")
        for err in errors:
            print(f"  - {err}")
        return 1

    print("\n[PASS] All 50-client fan-out & 10-client reconnect catch-up assertions PASSED!")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Krikbuzz Live 50-client WebSocket load test")
    parser.add_argument("--url", default="", help="Target WebSocket URL (e.g. ws://localhost:8080/ws)")
    parser.add_argument("--match-id", default="demo", help="Match ID to subscribe to")
    parser.add_argument("--clients", type=int, default=50, help="Total concurrent WS clients")
    parser.add_argument("--disconnect", type=int, default=10, help="Number of clients to disconnect")
    parser.add_argument("--disconnect-seconds", type=float, default=7.0, help="Disconnect duration")
    args = parser.parse_args()

    if args.url:
        return asyncio.run(
            run_load_test(
                ws_url=args.url.rstrip("/"),
                match_id=args.match_id,
                total_clients=args.clients,
                disconnect_count=args.disconnect,
                disconnect_seconds=args.disconnect_seconds,
                mode_label="external target (--url)",
            )
        )

    # Automated local TCP uvicorn server mode
    port = _find_free_port()
    server, thread = _start_local_uvicorn(port=port, sim_interval=1.0)
    try:
        asyncio.run(_wait_for_port("127.0.0.1", port, timeout=10.0))
        return asyncio.run(
            run_load_test(
                ws_url=f"ws://127.0.0.1:{port}/ws",
                match_id=args.match_id,
                total_clients=args.clients,
                disconnect_count=args.disconnect,
                disconnect_seconds=args.disconnect_seconds,
                mode_label=f"local uvicorn TCP (127.0.0.1:{port}, ws_max_connections_per_ip=100)",
            )
        )
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)


if __name__ == "__main__":
    raise SystemExit(main())
