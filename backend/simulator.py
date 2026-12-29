"""Background Ball Simulator guarded by a Redis distributed lock."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any

from backend.ai_service import (
    AIService,
    deterministic_commentary,
    deterministic_innings_summary,
)
from backend.config import Settings
from backend.cricket import (
    MAX_OVERS_PER_INNINGS,
    MAX_WICKETS_PER_INNINGS,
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
    WsMatchSwitchEvent,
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
        self._reset_events: dict[str, asyncio.Event] = {}
        self._last_forced_at: dict[str, float] = {}
        self._active_match_ids: dict[str, str] = {}
        self._emit_locks: dict[str, asyncio.Lock] = {}
        self._owner_id = f"api-{uuid.uuid4().hex[:12]}"

    @staticmethod
    def _base_match_id(match_id: str) -> str:
        return match_id.split("-run-")[0]

    def _get_emit_lock(self, match_id: str) -> asyncio.Lock:
        lock = self._emit_locks.get(match_id)
        if lock is None:
            lock = asyncio.Lock()
            self._emit_locks[match_id] = lock
        return lock

    def _track_bg_task(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    def is_running(self, match_id: str) -> bool:
        base_id = self._base_match_id(match_id)
        for key, task in self._tasks.items():
            if task.done():
                continue
            if (
                key == match_id
                or key == base_id
                or self._active_match_ids.get(key) == match_id
            ):
                return True
        return False

    async def is_running_shared(self, match_id: str) -> bool:
        base_id = self._base_match_id(match_id)
        state = await self._hub.get_simulator_state(match_id)
        base_state = (
            await self._hub.get_simulator_state(base_id)
            if base_id != match_id
            else state
        )
        if state == "paused" or base_state == "paused":
            return False
        if state == "running" or base_state == "running":
            return True
        return self.is_running(match_id)

    async def start(self, match_id: str = "demo") -> bool:
        base_id = self._base_match_id(match_id)
        await self._hub.set_simulator_state(match_id, "running")
        if base_id != match_id:
            await self._hub.set_simulator_state(base_id, "running")
        if self.is_running(match_id):
            return False
        stop_event = asyncio.Event()
        reset_event = asyncio.Event()
        self._stop_events[match_id] = stop_event
        self._reset_events[base_id] = reset_event
        self._active_match_ids[match_id] = match_id
        task = asyncio.create_task(self._run_loop(match_id, stop_event, reset_event))
        self._tasks[match_id] = task
        return True

    async def stop(self, match_id: str = "demo") -> bool:
        base_id = self._base_match_id(match_id)
        prev_state = await self._hub.get_simulator_state(match_id)
        prev_base_state = (
            await self._hub.get_simulator_state(base_id)
            if base_id != match_id
            else prev_state
        )
        await self._hub.set_simulator_state(match_id, "paused")
        if base_id != match_id:
            await self._hub.set_simulator_state(base_id, "paused")

        keys_to_stop = [
            key
            for key in list(set(self._tasks.keys()) | set(self._stop_events.keys()))
            if (
                key == match_id
                or key == base_id
                or self._active_match_ids.get(key) == match_id
            )
        ]

        stopped_local = False
        for key in keys_to_stop:
            active_id = self._active_match_ids.pop(key, None)
            if active_id and active_id not in (match_id, base_id):
                await self._hub.set_simulator_state(active_id, "paused")
            ev = self._stop_events.pop(key, None)
            task = self._tasks.pop(key, None)
            if ev is not None:
                ev.set()
                stopped_local = True
            if task is not None and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                stopped_local = True

        return stopped_local or prev_state == "running" or prev_base_state == "running"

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
        """Emit one ball through the single locked path, rebuilding cursor from saved balls.

        When `forced_outcome` is provided (admin instant delivery button), reserve priority
        immediately BEFORE acquiring the lock so any racing automatic tick yields and the
        forced outcome lands as the exact next ball.
        """
        base_id = self._base_match_id(match_id)
        if forced_outcome is not None:
            self._last_forced_at[base_id] = time.monotonic()
            reset_ev = self._reset_events.get(base_id)
            if reset_ev is not None:
                reset_ev.set()

        emit_lock_key = f"lock:simulator:emit:{match_id}"
        emit_owner = f"{self._owner_id}-emit-{uuid.uuid4().hex[:6]}"
        async with self._get_emit_lock(match_id):
            # If this is an automatic tick and an admin just triggered a forced delivery,
            # yield immediately so the forced outcome lands on the exact next ball.
            if forced_outcome is None:
                last_forced = self._last_forced_at.get(base_id, 0.0)
                min_gap = max(0.2, self._settings.simulator_interval_seconds) * 0.85
                if last_forced > 0 and (time.monotonic() - last_forced) < min_gap:
                    return None

            acquired = await self._hub.acquire_lock(emit_lock_key, emit_owner, ttl_ms=4000)
            if not acquired:
                # Wait briefly and retry once so rapid admin clicks serialize cleanly
                await asyncio.sleep(0.05)
                acquired = await self._hub.acquire_lock(emit_lock_key, emit_owner, ttl_ms=4000)
            try:
                match = await self._store.get_match(match_id)
                if not match:
                    return None
                balls = await self._store.get_all_balls(match_id)
                cursor = MatchSimCursor.from_balls(balls)
                ev = await self._emit_from_cursor(
                    match, balls, cursor, forced_outcome=forced_outcome
                )
                if forced_outcome is not None:
                    self._last_forced_at[base_id] = time.monotonic()
                return ev
            finally:
                if acquired:
                    await self._hub.release_lock(emit_lock_key, emit_owner)

    async def _emit_from_cursor(
        self,
        match: Match,
        existing_balls: list[Any],
        cursor: MatchSimCursor,
        forced_outcome: str | None = None,
    ) -> WsBallEvent:
        delivery = cursor.generate_next(match, forced_outcome=forced_outcome)

        if delivery.match_reset_needed:
            # Preserve the finished match & its history instead of reusing ball seq from 1.
            await self._store.update_match_state(
                match.id, "completed", match.current_innings
            )
            base_id = match.id.split("-run-")[0]
            new_match_id = f"{base_id}-run-{int(time.time())}-{uuid.uuid4().hex[:4]}"
            new_match = Match(
                id=new_match_id,
                team_a=match.team_a,
                team_b=match.team_b,
                status="live",
                current_innings=1,
            )
            await self._store.upsert_match(new_match)
            await self._hub.set_active_match(base_id, new_match_id)
            switch_ev = WsMatchSwitchEvent(
                type="match_switch",
                match_id=match.id,
                new_match_id=new_match_id,
                reason="match_completed_restart",
            )
            await self._hub.publish_event(match.id, switch_ev.model_dump())
            match = new_match
            existing_balls = []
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
        innings_completed = delivery.innings_completed or (
            scoreboard.status == "completed" and match.status != "completed"
        )
        if scoreboard.status == "completed" and match.status != "completed":
            await self._store.update_match_state(
                match.id, "completed", delivery.innings
            )
            match = match.model_copy(
                update={"status": "completed", "current_innings": delivery.innings}
            )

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

        # Asynchronous non-blocking AI commentary update (LLM only for 4/6/W/over end)
        self._track_bg_task(
            self._generate_and_publish_commentary(
                match.id, ball, over_completed=delivery.over_completed
            )
        )

        # On over completion OR mid-over innings completion: score predictions & broadcast leaderboard
        if delivery.over_completed or innings_completed:
            self._track_bg_task(
                self._score_over_predictions(
                    match.id,
                    delivery.innings,
                    delivery.over_num,
                    all_balls,
                )
            )

        # On innings completion: generate & broadcast innings summary (Tier 3)
        if innings_completed:
            self._track_bg_task(
                self._generate_and_publish_summary(
                    match,
                    delivery.innings,
                    all_balls,
                )
            )

        return ball_event

    async def recover_unscored_predictions(self, match_id: str) -> int:
        """Score any pending predictions for overs/innings that already ended."""
        match = await self._store.get_match(match_id)
        if not match:
            return 0
        pending = await self._store.get_all_unscored_predictions(match_id)
        if not pending:
            return 0
        all_balls = await self._store.get_all_balls(match_id)
        if not all_balls:
            return 0

        scoreboard = compute_scoreboard(match, all_balls)
        current_innings = scoreboard.innings
        scored_overs: set[tuple[InningsNumber, int]] = set()
        scored_count = 0

        for pred in pending:
            if pred.id is None:
                continue
            inn_balls = [b for b in all_balls if b.innings == pred.innings]
            inn_legal = sum(1 for b in inn_balls if b.is_legal)
            inn_wkts = sum(1 for b in inn_balls if b.is_wicket)
            inn_ended = (
                pred.innings < current_innings
                or scoreboard.status == "completed"
                or inn_wkts >= MAX_WICKETS_PER_INNINGS
                or inn_legal >= MAX_OVERS_PER_INNINGS * 6
            )
            over_balls = [b for b in inn_balls if b.over_num == pred.over_num]
            over_legal = sum(1 for b in over_balls if b.is_legal)
            over_ended = over_legal >= 6 or any(
                b.over_num > pred.over_num for b in inn_balls
            )
            if inn_ended or over_ended:
                over_runs = sum(b.runs + b.extras for b in over_balls)
                pts = score_prediction(pred.bucket, over_runs)
                await self._store.score_prediction_record(pred.id, pts)
                scored_overs.add((pred.innings, pred.over_num))
                scored_count += 1

        if scored_count > 0:
            leaderboard = await self._store.get_leaderboard(match_id)
            last_inn, last_over = max(scored_overs)
            ev = WsLeaderboardUpdateEvent(
                type="leaderboard_update",
                match_id=match_id,
                innings=last_inn,
                over=last_over,
                leaderboard=leaderboard,
            )
            await self._hub.publish_event(match_id, ev.model_dump())

        return scored_count

    async def _generate_and_publish_commentary(
        self, match_id: str, ball: Any, over_completed: bool = False
    ) -> None:
        try:
            viewers = await self._hub.get_viewer_count(match_id)
            if viewers <= 0:
                text = deterministic_commentary(ball)
            else:
                text = await self._ai.generate_commentary(
                    ball, over_completed=over_completed
                )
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
            viewers = await self._hub.get_viewer_count(match.id)
            if viewers <= 0:
                summary = deterministic_innings_summary(innings, stats)
            else:
                summary = await self._ai.generate_innings_summary(innings, stats)
            # Never expose internal AI model tier publicly
            if isinstance(summary, dict):
                summary = {k: v for k, v in summary.items() if k != "model_tier"}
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

    async def _run_loop(
        self,
        match_id: str,
        stop_event: asyncio.Event,
        reset_event: asyncio.Event | None = None,
    ) -> None:
        lock_key = f"lock:simulator:{match_id}"
        ttl_ms = max(4000, self._settings.simulator_lock_ttl_ms)
        interval = min(3.0, max(0.2, self._settings.simulator_interval_seconds))
        has_lock = False
        active_match_id = match_id

        async def _sleep_or_interrupt(timeout_s: float) -> None:
            if reset_event is None:
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=timeout_s)
                except asyncio.TimeoutError:
                    pass
                return
            stop_task = asyncio.create_task(stop_event.wait())
            reset_task = asyncio.create_task(reset_event.wait())
            try:
                done, pending = await asyncio.wait(
                    {stop_task, reset_task},
                    timeout=timeout_s,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for p in pending:
                    p.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
                if reset_task in done and not stop_event.is_set():
                    reset_event.clear()
            except asyncio.CancelledError:
                stop_task.cancel()
                reset_task.cancel()
                raise

        try:
            while not stop_event.is_set():
                # Check shared running/paused state on BOTH original key and active run match ID
                sim_state = await self._hub.get_simulator_state(match_id)
                active_state = (
                    await self._hub.get_simulator_state(active_match_id)
                    if active_match_id != match_id
                    else sim_state
                )
                if sim_state == "paused" or active_state == "paused":
                    if has_lock:
                        await self._hub.release_lock(lock_key, self._owner_id)
                        has_lock = False
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=0.5)
                    except asyncio.TimeoutError:
                        pass
                    continue

                if not has_lock:
                    has_lock = await self._hub.acquire_lock(
                        lock_key, self._owner_id, ttl_ms=ttl_ms
                    )
                    if not has_lock:
                        try:
                            await asyncio.wait_for(stop_event.wait(), timeout=1.0)
                        except asyncio.TimeoutError:
                            pass
                        continue
                else:
                    renewed = await self._hub.renew_lock(
                        lock_key, self._owner_id, ttl_ms=ttl_ms
                    )
                    if not renewed:
                        has_lock = False
                        continue

                # Re-check shared pause state right before emitting
                sim_state = await self._hub.get_simulator_state(match_id)
                active_state = (
                    await self._hub.get_simulator_state(active_match_id)
                    if active_match_id != match_id
                    else sim_state
                )
                if sim_state == "paused" or active_state == "paused":
                    await self._hub.release_lock(lock_key, self._owner_id)
                    has_lock = False
                    continue

                try:
                    ev = await self.emit_single_ball(active_match_id)
                    if ev is not None and ev.match_id != active_match_id:
                        active_match_id = ev.match_id
                        self._active_match_ids[match_id] = active_match_id
                        await self._hub.set_simulator_state(active_match_id, "running")
                except Exception as exc:
                    logger.warning("Simulator tick error for %s: %s", active_match_id, exc)

                await _sleep_or_interrupt(interval)
        except asyncio.CancelledError:
            raise
        finally:
            if has_lock:
                await self._hub.release_lock(lock_key, self._owner_id)
