"""Background Ball Simulator guarded by a Redis distributed lock."""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from backend.ai_service import AIService
from backend.config import Settings
from backend.cricket import (
    MatchSimCursor,
    compute_match_stats,
    compute_scoreboard,
    score_prediction,
)
from backend.redis_hub import RedisHub
from backend.store import StoreProtocol
from shared.contracts import (
    InningsNumber,
    Match,
    WsBallEvent,
    WsCommentaryUpdateEvent,
    WsInningsSummaryEvent,
    WsLeaderboardUpdateEvent,
)

logger = logging.getLogger(__name__)


class BallSimulator:
    """Emits live cricket deliveries (>= 1 / 3s) with distributed lock leadership."""

    def __init__(
        self,
        settings: Settings,
        store: StoreProtocol,
        hub: RedisHub,
        ai_service: AIService,
    ) -> None:
        self._settings = settings
        self._store = store
        self._hub = hub
        self._ai = ai_service
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._bg_tasks: set[asyncio.Task[None]] = set()
        self._stop_events: dict[str, asyncio.Event] = {}
        self._owner_id = f"api-{uuid.uuid4().hex[:12]}"

    def _track_bg_task(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    def is_running(self, match_id: str) -> bool:
        task = self._tasks.get(match_id)
        return task is not None and not task.done()

    async def start(self, match_id: str = "demo") -> bool:
        if self.is_running(match_id):
            return False
        stop_event = asyncio.Event()
        self._stop_events[match_id] = stop_event
        task = asyncio.create_task(self._run_loop(match_id, stop_event))
        self._tasks[match_id] = task
        return True

    async def stop(self, match_id: str = "demo") -> bool:
        ev = self._stop_events.pop(match_id, None)
        task = self._tasks.pop(match_id, None)
        if ev is None and (task is None or task.done()):
            return False
        if ev is not None:
            ev.set()
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        return True

    async def stop_all(self) -> None:
        for ev in self._stop_events.values():
            ev.set()
        for task in list(self._tasks.values()):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)
        self._tasks.clear()
        self._stop_events.clear()
        for bt in list(self._bg_tasks):
            bt.cancel()
        if self._bg_tasks:
            await asyncio.gather(*self._bg_tasks, return_exceptions=True)
        self._bg_tasks.clear()

    async def emit_single_ball(
        self,
        match_id: str,
        forced_outcome: str | None = None,
    ) -> WsBallEvent | None:
        """Emit one ball synchronously for admin trigger/tests."""
        match = await self._store.get_match(match_id)
        if not match:
            return None
        balls = await self._store.get_all_balls(match_id)
        cursor = MatchSimCursor.from_balls(balls)
        return await self._emit_from_cursor(match, balls, cursor, forced_outcome=forced_outcome)

    async def _emit_from_cursor(
        self,
        match: Match,
        existing_balls: list[Any],
        cursor: MatchSimCursor,
        forced_outcome: str | None = None,
    ) -> WsBallEvent:
        delivery = cursor.generate_next(match, forced_outcome=forced_outcome)

        if delivery.match_reset_needed:
            await self._store.reset_match_balls(match.id)
            existing_balls = []
            await self._store.update_match_state(match.id, "live", 1)
            match = match.model_copy(update={"status": "live", "current_innings": 1})
        elif delivery.innings != match.current_innings:
            await self._store.update_match_state(match.id, "live", delivery.innings)
            match = match.model_copy(
                update={"status": "live", "current_innings": delivery.innings}
            )

        ball = await self._store.append_ball(
            match_id=match.id,
            innings=delivery.innings,
            over_num=delivery.over_num,
            ball_in_over=delivery.ball_in_over,
            is_legal=delivery.is_legal,
            runs=delivery.runs,
            extras=delivery.extras,
            extra_type=delivery.extra_type,
            is_wicket=delivery.is_wicket,
            wicket_type=delivery.wicket_type,
            batter=delivery.batter,
            bowler=delivery.bowler,
            commentary=None,
        )
        all_balls = [*existing_balls, ball]
        scoreboard = compute_scoreboard(match, all_balls)

        ball_event = WsBallEvent(
            type="ball",
            match_id=match.id,
            seq=ball.seq,
            innings=ball.innings,
            over_num=ball.over_num,
            ball_in_over=ball.ball_in_over,
            is_legal=ball.is_legal,
            runs=ball.runs,
            extras=ball.extras,
            extra_type=ball.extra_type,
            is_wicket=ball.is_wicket,
            wicket_type=ball.wicket_type,
            batter=ball.batter,
            bowler=ball.bowler,
            commentary=None,
            created_at=ball.created_at,
            scoreboard=scoreboard,
        )

        # Broadcast raw ball event IMMEDIATELY (non-blocking)
        await self._hub.publish_event(match.id, ball_event.model_dump())

        # Asynchronous non-blocking AI commentary update
        self._track_bg_task(self._generate_and_publish_commentary(match.id, ball))

        # On over completion: score predictions & broadcast leaderboard update
        if delivery.over_completed:
            self._track_bg_task(
                self._score_over_predictions(
                    match.id,
                    delivery.innings,
                    delivery.over_num,
                    all_balls,
                )
            )

        # On innings completion: generate & broadcast innings summary (Tier 3)
        if delivery.innings_completed:
            self._track_bg_task(
                self._generate_and_publish_summary(
                    match,
                    delivery.innings,
                    all_balls,
                )
            )

        return ball_event

    async def _generate_and_publish_commentary(self, match_id: str, ball: Any) -> None:
        try:
            text = await self._ai.generate_commentary(ball)
            await self._store.update_ball_commentary(match_id, ball.seq, text)
            ev = WsCommentaryUpdateEvent(
                type="commentary_update",
                match_id=match_id,
                seq=ball.seq,
                commentary=text,
            )
            await self._hub.publish_event(match_id, ev.model_dump())
        except Exception as exc:
            logger.warning("Commentary task failed for %s seq %s: %s", match_id, ball.seq, exc)

    async def _score_over_predictions(
        self,
        match_id: str,
        innings: InningsNumber,
        over_num: int,
        all_balls: list[Any],
    ) -> None:
        try:
            over_balls = [
                b for b in all_balls if b.innings == innings and b.over_num == over_num
            ]
            over_runs = sum(b.runs + b.extras for b in over_balls)
            pending = await self._store.get_unscored_predictions_for_over(
                match_id, innings, over_num
            )
            for pred in pending:
                if pred.id is None:
                    continue
                pts = score_prediction(pred.bucket, over_runs)
                await self._store.score_prediction_record(pred.id, pts)

            leaderboard = await self._store.get_leaderboard(match_id)
            ev = WsLeaderboardUpdateEvent(
                type="leaderboard_update",
                match_id=match_id,
                innings=innings,
                over=over_num,
                leaderboard=leaderboard,
            )
            await self._hub.publish_event(match_id, ev.model_dump())
        except Exception as exc:
            logger.warning(
                "Prediction scoring failed for %s inn %s over %s: %s",
                match_id,
                innings,
                over_num,
                exc,
            )

    async def _generate_and_publish_summary(
        self,
        match: Match,
        innings: InningsNumber,
        all_balls: list[Any],
    ) -> None:
        try:
            stats = compute_match_stats(match, all_balls, innings=innings)
            summary = await self._ai.generate_innings_summary(innings, stats)
            await self._store.save_innings_summary(match.id, innings, summary)
            ev = WsInningsSummaryEvent(
                type="innings_summary",
                match_id=match.id,
                innings=innings,
                highlights=summary,
            )
            await self._hub.publish_event(match.id, ev.model_dump())
        except Exception as exc:
            logger.warning(
                "Innings summary failed for %s inn %s: %s",
                match.id,
                innings,
                exc,
            )

    async def _run_loop(self, match_id: str, stop_event: asyncio.Event) -> None:
        lock_key = f"lock:simulator:{match_id}"
        ttl_ms = max(4000, self._settings.simulator_lock_ttl_ms)
        interval = min(3.0, max(0.2, self._settings.simulator_interval_seconds))
        cursor: MatchSimCursor | None = None
        has_lock = False

        try:
            while not stop_event.is_set():
                if not has_lock:
                    has_lock = await self._hub.acquire_lock(
                        lock_key, self._owner_id, ttl_ms=ttl_ms
                    )
                    if not has_lock:
                        try:
                            await asyncio.wait_for(stop_event.wait(), timeout=2.0)
                        except asyncio.TimeoutError:
                            pass
                        continue
                    # Re-sync cursor from persisted balls when acquiring leadership
                    balls = await self._store.get_all_balls(match_id)
                    cursor = MatchSimCursor.from_balls(balls)
                else:
                    renewed = await self._hub.renew_lock(
                        lock_key, self._owner_id, ttl_ms=ttl_ms
                    )
                    if not renewed:
                        has_lock = False
                        cursor = None
                        continue

                try:
                    match = await self._store.get_match(match_id)
                    if match is not None and cursor is not None:
                        existing_balls = await self._store.get_all_balls(match_id)
                        await self._emit_from_cursor(match, existing_balls, cursor)
                except Exception as exc:
                    logger.warning("Simulator tick error for %s: %s", match_id, exc)

                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=interval)
                except asyncio.TimeoutError:
                    pass
        except asyncio.CancelledError:
            raise
        finally:
            if has_lock:
                await self._hub.release_lock(lock_key, self._owner_id)
