"""3-tier atomic RPM / TPM / RPD LLM rate limiter backed by Redis (with memory fallback)."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal

from shared.contracts import QuotaHealthResponse, QuotaTiers, TierQuota

logger = logging.getLogger(__name__)

TierName = Literal["tier1", "tier2", "tier3"]


@dataclass(frozen=True)
class TierConfig:
    name: TierName
    model: str
    rpm_limit: int
    tpm_limit: int
    rpd_limit: int


# Atomic Lua script for RPM (60s sliding window), TPM (60s sliding window), and RPD (UTC day)
_ACQUIRE_LUA = """
local rpm_key = KEYS[1]
local tpm_key = KEYS[2]
local rpd_key = KEYS[3]

local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local est_tokens = tonumber(ARGV[3])
local rpm_limit = tonumber(ARGV[4])
local tpm_limit = tonumber(ARGV[5])
local rpd_limit = tonumber(ARGV[6])
local req_id = ARGV[7]
local day_ttl = tonumber(ARGV[8])

local cutoff = now_ms - window_ms
redis.call("ZREMRANGEBYSCORE", rpm_key, "-inf", cutoff)
redis.call("ZREMRANGEBYSCORE", tpm_key, "-inf", cutoff)

local rpm_used = redis.call("ZCARD", rpm_key)
if rpm_used + 1 > rpm_limit then
    return 0
end

local tpm_entries = redis.call("ZRANGE", tpm_key, 0, -1)
local tpm_used = 0
for _, entry in ipairs(tpm_entries) do
    local sep = string.find(entry, ":")
    if sep then
        local tok = tonumber(string.sub(entry, 1, sep - 1))
        if tok then
            tpm_used = tpm_used + tok
        end
    end
end
if tpm_used + est_tokens > tpm_limit then
    return 0
end

local rpd_used = tonumber(redis.call("GET", rpd_key) or "0")
if rpd_used + 1 > rpd_limit then
    return 0
end

redis.call("ZADD", rpm_key, now_ms, req_id)
redis.call("PEXPIRE", rpm_key, window_ms + 2000)

redis.call("ZADD", tpm_key, now_ms, tostring(est_tokens) .. ":" .. req_id)
redis.call("PEXPIRE", tpm_key, window_ms + 2000)

redis.call("INCR", rpd_key)
redis.call("EXPIRE", rpd_key, day_ttl)

return 1
"""


class LLMRateLimiter:
    """Enforces atomic RPM, TPM, and RPD budgets across 3 Gemini/Gemma tiers."""

    def __init__(
        self,
        small_model: str = "gemini-3.1-flash-lite",
        mid_model: str = "gemini-3.5-flash-lite",
        big_model: str = "gemini-helium",
        redis_client: Any | None = None,
        store: Any | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._redis = redis_client
        self._store = store
        self._clock = clock or time.time
        self._lock = asyncio.Lock()

        self.tiers: dict[TierName, TierConfig] = {
            "tier1": TierConfig(
                name="tier1",
                model=small_model,
                rpm_limit=13,
                tpm_limit=240_000,
                rpd_limit=450,
            ),
            "tier2": TierConfig(
                name="tier2",
                model=mid_model,
                rpm_limit=13,
                tpm_limit=250_000,
                rpd_limit=500,
            ),
            "tier3": TierConfig(
                name="tier3",
                model=big_model,
                rpm_limit=4,
                tpm_limit=250_000,
                rpd_limit=18,
            ),
        }

        # In-memory fallback structures
        self._mem_rpm: dict[TierName, deque[tuple[float, str]]] = {
            t: deque() for t in self.tiers
        }
        self._mem_tpm: dict[TierName, deque[tuple[float, int, str]]] = {
            t: deque() for t in self.tiers
        }
        self._mem_rpd: dict[tuple[TierName, str], int] = {}

    def set_redis_client(self, redis_client: Any | None) -> None:
        self._redis = redis_client

    def _utc_day_key(self, now_ts: float) -> str:
        return datetime.fromtimestamp(now_ts, tz=timezone.utc).strftime("%Y-%m-%d")

    def _redis_keys(self, tier: TierName, now_ts: float) -> tuple[str, str, str]:
        day = self._utc_day_key(now_ts)
        return (
            f"llm:{tier}:rpm",
            f"llm:{tier}:tpm",
            f"llm:{tier}:rpd:{day}",
        )

    def _prune_mem(self, tier: TierName, now_ts: float) -> None:
        cutoff = now_ts - 60.0
        rpm_dq = self._mem_rpm[tier]
        while rpm_dq and rpm_dq[0][0] <= cutoff:
            rpm_dq.popleft()
        tpm_dq = self._mem_tpm[tier]
        while tpm_dq and tpm_dq[0][0] <= cutoff:
            tpm_dq.popleft()

    async def try_acquire(
        self,
        tier: TierName,
        estimated_tokens: int,
    ) -> str | None:
        """Attempt to reserve quota atomically. Returns reservation req_id or None."""
        cfg = self.tiers[tier]
        est = max(1, int(estimated_tokens))
        now_ts = self._clock()
        now_ms = int(now_ts * 1000)
        req_id = f"{now_ms}-{uuid.uuid4().hex[:8]}"

        day = self._utc_day_key(now_ts)
        # Check durable Postgres daily limit if store is attached
        if self._store is not None:
            try:
                durable_rpd = await self._store.get_daily_ai_rpd(day, tier)
                if durable_rpd >= cfg.rpd_limit:
                    return None
            except Exception as exc:
                logger.warning("Durable RPD check error for %s: %s", tier, exc)

        if self._redis is not None:
            try:
                rpm_k, tpm_k, rpd_k = self._redis_keys(tier, now_ts)
                res = await self._redis.eval(
                    _ACQUIRE_LUA,
                    3,
                    rpm_k,
                    tpm_k,
                    rpd_k,
                    now_ms,
                    60_000,
                    est,
                    cfg.rpm_limit,
                    cfg.tpm_limit,
                    cfg.rpd_limit,
                    req_id,
                    172_800,  # 48h TTL for UTC daily counter
                )
                if int(res or 0) == 1:
                    if self._store is not None:
                        try:
                            await self._store.increment_daily_ai_rpd(day, tier)
                        except Exception as exc:
                            logger.warning("Durable RPD increment error for %s: %s", tier, exc)
                    return req_id
                return None
            except Exception as exc:
                logger.warning("Redis LLM limiter error (%s); using memory fallback.", exc)

        async with self._lock:
            self._prune_mem(tier, now_ts)
            rpm_used = len(self._mem_rpm[tier])
            tpm_used = sum(tok for _, tok, _ in self._mem_tpm[tier])
            rpd_used = self._mem_rpd.get((tier, day), 0)

            if (
                rpm_used + 1 > cfg.rpm_limit
                or tpm_used + est > cfg.tpm_limit
                or rpd_used + 1 > cfg.rpd_limit
            ):
                return None

            self._mem_rpm[tier].append((now_ts, req_id))
            self._mem_tpm[tier].append((now_ts, est, req_id))
            self._mem_rpd[(tier, day)] = rpd_used + 1
        if self._store is not None:
            try:
                await self._store.increment_daily_ai_rpd(day, tier)
            except Exception as exc:
                logger.warning("Durable RPD increment error for %s: %s", tier, exc)
        return req_id

    async def reconcile_tokens(
        self,
        tier: TierName,
        req_id: str,
        estimated_tokens: int,
        actual_tokens: int,
    ) -> None:
        """Adjust recorded TPM entry from estimated_tokens to actual usage_metadata tokens."""
        actual = max(0, int(actual_tokens))
        est = max(1, int(estimated_tokens))
        if actual == est:
            return

        now_ts = self._clock()
        now_ms = int(now_ts * 1000)

        if self._redis is not None:
            try:
                _, tpm_k, _ = self._redis_keys(tier, now_ts)
                old_member = f"{est}:{req_id}"
                new_member = f"{actual}:{req_id}"
                pipe = self._redis.pipeline()
                pipe.zrem(tpm_k, old_member)
                pipe.zadd(tpm_k, {new_member: now_ms})
                pipe.pexpire(tpm_k, 62_000)
                await pipe.execute()
                return
            except Exception as exc:
                logger.warning("Redis reconcile_tokens error: %s", exc)

        async with self._lock:
            dq = self._mem_tpm[tier]
            items = list(dq)
            replaced = False
            for idx, (ts, tok, rid) in enumerate(items):
                if rid == req_id:
                    items[idx] = (ts, actual, rid)
                    replaced = True
                    break
            if replaced:
                self._mem_tpm[tier] = deque(items)

    async def _tier_snapshot(self, tier: TierName, now_ts: float) -> TierQuota:
        cfg = self.tiers[tier]
        rpm_used = 0
        tpm_used = 0
        rpd_used = 0

        if self._redis is not None:
            try:
                rpm_k, tpm_k, rpd_k = self._redis_keys(tier, now_ts)
                cutoff = int((now_ts - 60.0) * 1000)
                pipe = self._redis.pipeline()
                pipe.zremrangebyscore(rpm_k, "-inf", cutoff)
                pipe.zremrangebyscore(tpm_k, "-inf", cutoff)
                pipe.zcard(rpm_k)
                pipe.zrange(tpm_k, 0, -1)
                pipe.get(rpd_k)
                res = await pipe.execute()
                rpm_used = int(res[2] or 0)
                for entry in res[3] or []:
                    sep = str(entry).find(":")
                    if sep > 0:
                        try:
                            tpm_used += int(str(entry)[:sep])
                        except ValueError:
                            pass
                rpd_used = int(res[4] or 0)
            except Exception as exc:
                logger.warning("Redis snapshot error for %s: %s", tier, exc)
                self._prune_mem(tier, now_ts)
                day = self._utc_day_key(now_ts)
                rpm_used = len(self._mem_rpm[tier])
                tpm_used = sum(tok for _, tok, _ in self._mem_tpm[tier])
                rpd_used = self._mem_rpd.get((tier, day), 0)
        else:
            day = self._utc_day_key(now_ts)
            async with self._lock:
                self._prune_mem(tier, now_ts)
                rpm_used = len(self._mem_rpm[tier])
                tpm_used = sum(tok for _, tok, _ in self._mem_tpm[tier])
                rpd_used = self._mem_rpd.get((tier, day), 0)

        return TierQuota(
            model=cfg.model,
            rpm_used=rpm_used,
            rpm_limit=cfg.rpm_limit,
            rpm_remaining=max(0, cfg.rpm_limit - rpm_used),
            tpm_used=tpm_used,
            tpm_limit=cfg.tpm_limit,
            tpm_remaining=max(0, cfg.tpm_limit - tpm_used),
            rpd_used=rpd_used,
            rpd_limit=cfg.rpd_limit,
            rpd_remaining=max(0, cfg.rpd_limit - rpd_used),
        )

    async def get_quota_snapshot(self) -> QuotaHealthResponse:
        now_ts = self._clock()
        t1 = await self._tier_snapshot("tier1", now_ts)
        t2 = await self._tier_snapshot("tier2", now_ts)
        t3 = await self._tier_snapshot("tier3", now_ts)
        return QuotaHealthResponse(
            tiers=QuotaTiers(tier1=t1, tier2=t2, tier3=t3)
        )
