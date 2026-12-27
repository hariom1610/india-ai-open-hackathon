"""Async Redis hub: distributed lock, sliding-window rate limiter, Pub/Sub.

Gracefully falls back to an in-process async implementation when Redis is
unreachable (e.g. unit tests or local dev without Docker/Redis).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from urllib.parse import urlsplit, urlunsplit
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

logger = logging.getLogger(__name__)

# Atomic Lua scripts for Redis
_RELEASE_LOCK_LUA = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("DEL", KEYS[1])
else
    return 0
end
"""

_RENEW_LOCK_LUA = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("PEXPIRE", KEYS[1], ARGV[2])
else
    return 0
end
"""

_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local max_req = tonumber(ARGV[3])
local member = ARGV[4]

local cutoff = now_ms - window_ms
redis.call("ZREMRANGEBYSCORE", key, "-inf", cutoff)
local current = redis.call("ZCARD", key)

if current >= max_req then
    local oldest = redis.call("ZRANGE", key, 0, 0, "WITHSCORES")
    local retry_ms = window_ms
    if #oldest >= 2 then
        retry_ms = math.max(0, math.floor(tonumber(oldest[2]) + window_ms - now_ms))
    end
    return {0, 0, retry_ms}
end

redis.call("ZADD", key, now_ms, member)
redis.call("PEXPIRE", key, window_ms + 1000)
local remaining = math.max(0, max_req - (current + 1))
return {1, remaining, 0}
"""


def channel_for_match(match_id: str) -> str:
    return f"match:{match_id}:events"


class RedisHub:
    """Async Redis wrapper with seamless in-memory fallback."""

    def __init__(self, redis_url: str = "") -> None:
        self._redis_url = redis_url.strip()
        self._client: Any = None
        self._using_redis = False

        # In-memory fallback state
        self._mem_lock = asyncio.Lock()
        self._mem_locks: dict[str, tuple[str, float]] = {}  # key -> (owner, expire_mono)
        self._mem_windows: dict[str, deque[float]] = {}
        self._mem_subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = {}
        self._mem_sim_states: dict[str, str] = {}
        self._mem_active_matches: dict[str, str] = {}
        self._mem_viewers: dict[str, dict[str, float]] = {}  # match_id -> {conn_id: expire_mono}

    @property
    def is_redis_connected(self) -> bool:
        return self._using_redis and self._client is not None

    @property
    def redis_client(self) -> Any | None:
        return self._client if self._using_redis else None

    async def init(self) -> None:
        if not self._redis_url:
            logger.info("REDIS_URL not configured; using in-memory pub/sub & limiter fallback.")
            return
        try:
            import redis.asyncio as aioredis  # type: ignore

            client = aioredis.from_url(
                self._redis_url,
                encoding="utf-8",
                decode_responses=True,
                socket_connect_timeout=2,
                socket_timeout=2,
            )
            await client.ping()
            self._client = client
            self._using_redis = True
            safe_url = self._redis_url
            try:
                parsed = urlsplit(self._redis_url)
                if parsed.password:
                    netloc = f"{parsed.hostname or ''}" + (f":{parsed.port}" if parsed.port else "")
                    safe_url = urlunsplit((parsed.scheme, f"***@{netloc}", parsed.path, "", ""))
            except Exception:
                safe_url = "<redacted>"
            logger.info("Connected to Redis at %s", safe_url)
        except Exception as exc:
            logger.warning(
                "Redis unavailable (%s); falling back to in-memory hub.", exc
            )
            self._client = None
            self._using_redis = False

    async def close(self) -> None:
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                pass
            self._client = None
            self._using_redis = False

    # ------------------------------------------------------------------
    # Distributed Lock (Ball Simulator leadership)
    # ------------------------------------------------------------------

    async def acquire_lock(self, key: str, value: str, ttl_ms: int = 8000) -> bool:
        if self._using_redis and self._client is not None:
            try:
                res = await self._client.set(key, value, nx=True, px=ttl_ms)
                return bool(res)
            except Exception as exc:
                logger.warning("Redis acquire_lock error: %s", exc)
                return False

        now = time.monotonic()
        async with self._mem_lock:
            existing = self._mem_locks.get(key)
            if existing is None or existing[1] <= now:
                self._mem_locks[key] = (value, now + (ttl_ms / 1000.0))
                return True
            if existing[0] == value:
                self._mem_locks[key] = (value, now + (ttl_ms / 1000.0))
                return True
            return False

    async def renew_lock(self, key: str, value: str, ttl_ms: int = 8000) -> bool:
        if self._using_redis and self._client is not None:
            try:
                res = await self._client.eval(_RENEW_LOCK_LUA, 1, key, value, ttl_ms)
                return int(res or 0) == 1
            except Exception as exc:
                logger.warning("Redis renew_lock error: %s", exc)
                return False

        now = time.monotonic()
        async with self._mem_lock:
            existing = self._mem_locks.get(key)
            if existing is not None and existing[0] == value and existing[1] > now:
                self._mem_locks[key] = (value, now + (ttl_ms / 1000.0))
                return True
            return False

    async def release_lock(self, key: str, value: str) -> bool:
        if self._using_redis and self._client is not None:
            try:
                res = await self._client.eval(_RELEASE_LOCK_LUA, 1, key, value)
                return int(res or 0) == 1
            except Exception as exc:
                logger.warning("Redis release_lock error: %s", exc)
                return False

        async with self._mem_lock:
            existing = self._mem_locks.get(key)
            if existing is not None and existing[0] == value:
                del self._mem_locks[key]
                return True
            return False

    # ------------------------------------------------------------------
    # Sliding-Window Rate Limiter (Fan Chat: 5 msgs / 10s)
    # ------------------------------------------------------------------

    async def check_rate_limit(
        self,
        key: str,
        max_requests: int = 5,
        window_seconds: int = 10,
        now_ms: int | None = None,
    ) -> tuple[bool, int, int]:
        """Return (allowed, remaining, retry_after_ms)."""
        current_ms = int(now_ms if now_ms is not None else time.time() * 1000)
        window_ms = int(window_seconds * 1000)
        member = f"{current_ms}:{uuid.uuid4().hex[:8]}"

        if self._using_redis and self._client is not None:
            try:
                res = await self._client.eval(
                    _SLIDING_WINDOW_LUA,
                    1,
                    key,
                    current_ms,
                    window_ms,
                    max_requests,
                    member,
                )
                return bool(int(res[0])), int(res[1]), int(res[2])
            except Exception as exc:
                logger.warning("Redis check_rate_limit error: %s; using memory fallback.", exc)

        cutoff = current_ms - window_ms
        async with self._mem_lock:
            dq = self._mem_windows.setdefault(key, deque())
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= max_requests:
                retry_ms = max(0, int(dq[0] + window_ms - current_ms))
                return False, 0, retry_ms
            dq.append(float(current_ms))
            remaining = max(0, max_requests - len(dq))
            return True, remaining, 0

    # ------------------------------------------------------------------
    # Shared Simulator State & Active Match Pointer
    # ------------------------------------------------------------------

    async def set_simulator_state(self, match_id: str, state: str) -> None:
        normalized = "paused" if state == "paused" else "running"
        key = f"sim:state:{match_id}"
        if self._using_redis and self._client is not None:
            try:
                await self._client.set(key, normalized)
                return
            except Exception as exc:
                logger.warning("Redis set_simulator_state error: %s; using memory fallback.", exc)
        async with self._mem_lock:
            self._mem_sim_states[match_id] = normalized

    async def get_simulator_state(self, match_id: str) -> str | None:
        key = f"sim:state:{match_id}"
        if self._using_redis and self._client is not None:
            try:
                val = await self._client.get(key)
                if val in ("running", "paused"):
                    return str(val)
                return None
            except Exception as exc:
                logger.warning("Redis get_simulator_state error: %s; using memory fallback.", exc)
        async with self._mem_lock:
            return self._mem_sim_states.get(match_id)

    async def set_active_match(self, base_match_id: str, active_match_id: str) -> None:
        key = f"sim:active:{base_match_id}"
        if self._using_redis and self._client is not None:
            try:
                await self._client.set(key, active_match_id)
                return
            except Exception as exc:
                logger.warning("Redis set_active_match error: %s", exc)
        async with self._mem_lock:
            self._mem_active_matches[base_match_id] = active_match_id

    async def get_active_match(self, base_match_id: str) -> str:
        key = f"sim:active:{base_match_id}"
        if self._using_redis and self._client is not None:
            try:
                val = await self._client.get(key)
                if val:
                    return str(val)
            except Exception as exc:
                logger.warning("Redis get_active_match error: %s", exc)
        async with self._mem_lock:
            return self._mem_active_matches.get(base_match_id, base_match_id)

    # ------------------------------------------------------------------
    # Distributed Viewer Presence (avoids AI spend with 0 viewers)
    # ------------------------------------------------------------------

    async def register_viewer(
        self, match_id: str, conn_id: str, ttl_seconds: int = 60
    ) -> None:
        now_ms = int(time.time() * 1000)
        expires_ms = now_ms + (max(5, ttl_seconds) * 1000)
        key = f"viewers:{match_id}"
        if self._using_redis and self._client is not None:
            try:
                pipe = self._client.pipeline()
                pipe.zremrangebyscore(key, "-inf", now_ms)
                pipe.zadd(key, {conn_id: expires_ms})
                pipe.expire(key, max(30, ttl_seconds + 30))
                await pipe.execute()
                return
            except Exception as exc:
                logger.warning("Redis register_viewer error: %s; using memory fallback.", exc)
        now_mono = time.monotonic()
        async with self._mem_lock:
            viewers = self._mem_viewers.setdefault(match_id, {})
            viewers[conn_id] = now_mono + max(5, ttl_seconds)

    async def remove_viewer(self, match_id: str, conn_id: str) -> None:
        key = f"viewers:{match_id}"
        if self._using_redis and self._client is not None:
            try:
                await self._client.zrem(key, conn_id)
                return
            except Exception as exc:
                logger.warning("Redis remove_viewer error: %s", exc)
        async with self._mem_lock:
            viewers = self._mem_viewers.get(match_id)
            if viewers:
                viewers.pop(conn_id, None)
                if not viewers:
                    self._mem_viewers.pop(match_id, None)

    async def get_viewer_count(self, match_id: str) -> int:
        now_ms = int(time.time() * 1000)
        key = f"viewers:{match_id}"
        if self._using_redis and self._client is not None:
            try:
                pipe = self._client.pipeline()
                pipe.zremrangebyscore(key, "-inf", now_ms)
                pipe.zcard(key)
                res = await pipe.execute()
                return int(res[1] or 0)
            except Exception as exc:
                logger.warning("Redis get_viewer_count error: %s; using memory fallback.", exc)
        now_mono = time.monotonic()
        async with self._mem_lock:
            viewers = self._mem_viewers.get(match_id)
            if not viewers:
                return 0
            expired = [cid for cid, exp in viewers.items() if exp <= now_mono]
            for cid in expired:
                viewers.pop(cid, None)
            if not viewers:
                self._mem_viewers.pop(match_id, None)
                return 0
            return len(viewers)

    # ------------------------------------------------------------------
    # Pub/Sub for match:{id}:events
    # ------------------------------------------------------------------

    @staticmethod
    def _enqueue_with_resync(
        queue: asyncio.Queue[dict[str, Any]], event: dict[str, Any]
    ) -> None:
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            # Make room for a resync sentinel so the WS handler catches up from store
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                queue.put_nowait({"type": "_resync", "reason": "queue_overflow"})
            except asyncio.QueueFull:
                pass

    async def publish_event(self, match_id: str, event: dict[str, Any]) -> None:
        channel = channel_for_match(match_id)
        if self._using_redis and self._client is not None:
            try:
                payload = json.dumps(event, separators=(",", ":"))
                await self._client.publish(channel, payload)
                return
            except Exception as exc:
                logger.warning("Redis publish error: %s; delivering in-memory.", exc)

        async with self._mem_lock:
            subs = list(self._mem_subscribers.get(channel, ()))
        for q in subs:
            self._enqueue_with_resync(q, event)

    @asynccontextmanager
    async def subscribe(
        self, match_id: str, max_queue_size: int = 1024
    ) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        """Subscribe immediately and buffer events into the yielded asyncio.Queue."""
        channel = channel_for_match(match_id)
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=max_queue_size)

        if self._using_redis and self._client is not None:
            stop_event = asyncio.Event()
            ready_event = asyncio.Event()

            async def _pump() -> None:
                backoff = 0.1
                reconnect = False
                pubsub: Any = None
                try:
                    while not stop_event.is_set():
                        try:
                            pubsub = self._client.pubsub()
                            await pubsub.subscribe(channel)
                            if reconnect:
                                self._enqueue_with_resync(
                                    queue,
                                    {"type": "_resync", "reason": "redis_reconnected"},
                                )
                            ready_event.set()
                            backoff = 0.1
                            while not stop_event.is_set():
                                msg = await pubsub.get_message(
                                    ignore_subscribe_messages=True,
                                    timeout=0.5,
                                )
                                if msg and msg.get("type") == "message":
                                    raw = msg.get("data")
                                    if isinstance(raw, str):
                                        try:
                                            data = json.loads(raw)
                                            self._enqueue_with_resync(queue, data)
                                        except json.JSONDecodeError:
                                            pass
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:
                            reconnect = True
                            ready_event.set()
                            logger.warning(
                                "Redis pubsub pump error on %s: %s; reconnecting in %.2fs",
                                channel,
                                exc,
                                backoff,
                            )
                            if pubsub is not None:
                                try:
                                    await pubsub.aclose()
                                except Exception:
                                    pass
                                pubsub = None
                            try:
                                await asyncio.wait_for(stop_event.wait(), timeout=backoff)
                            except asyncio.TimeoutError:
                                pass
                            backoff = min(2.0, backoff * 2.0)
                finally:
                    if pubsub is not None:
                        try:
                            await pubsub.unsubscribe(channel)
                            await pubsub.aclose()
                        except Exception:
                            pass

            pump_task = asyncio.create_task(_pump())
            try:
                await asyncio.wait_for(ready_event.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                pass
            try:
                yield queue
            finally:
                stop_event.set()
                pump_task.cancel()
                try:
                    await pump_task
                except (asyncio.CancelledError, Exception):
                    pass
            return

        # In-memory subscription
        async with self._mem_lock:
            self._mem_subscribers.setdefault(channel, set()).add(queue)
        try:
            yield queue
        finally:
            async with self._mem_lock:
                subs = self._mem_subscribers.get(channel)
                if subs:
                    subs.discard(queue)
                    if not subs:
                        del self._mem_subscribers[channel]
