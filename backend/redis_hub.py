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
    # Pub/Sub for match:{id}:events
    # ------------------------------------------------------------------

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
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    @asynccontextmanager
    async def subscribe(
        self, match_id: str, max_queue_size: int = 1024
    ) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        """Subscribe immediately and buffer events into the yielded asyncio.Queue."""
        channel = channel_for_match(match_id)
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=max_queue_size)

        if self._using_redis and self._client is not None:
            pubsub = self._client.pubsub()
            await pubsub.subscribe(channel)
            stop_event = asyncio.Event()

            async def _pump() -> None:
                try:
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
                                    queue.put_nowait(data)
                                except (json.JSONDecodeError, asyncio.QueueFull):
                                    pass
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("Redis pubsub pump error on %s: %s", channel, exc)

            pump_task = asyncio.create_task(_pump())
            try:
                yield queue
            finally:
                stop_event.set()
                pump_task.cancel()
                try:
                    await pump_task
                except (asyncio.CancelledError, Exception):
                    pass
                try:
                    await pubsub.unsubscribe(channel)
                    await pubsub.aclose()
                except Exception:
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
