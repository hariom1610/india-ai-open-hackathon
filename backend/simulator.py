"""Background Ball Simulator guarded by a Redis distributed lock."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any

from backend.ai_service import (
    AIService,
    clean_commentary_line,
    deterministic_innings_summary,
    format_ball_commentary,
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
    LeaderboardEntry,
    Match,
    WsBallEvent,
    WsCommentaryUpdateEvent,
    WsInningsSummaryEvent,
    WsLeaderboardUpdateEvent,
)

logger = logging.getLogger(__name__)


def sanitize_public_leaderboard_entries(
    entries: list[LeaderboardEntry],
    current_user_id: str | None = None,
) -> list[LeaderboardEntry]:
    """Hide private user IDs from public leaderboard entries and mark only current_user_id."""
    return [
        LeaderboardEntry(
            rank=e.rank,
            user_id=None,
            user_name=e.user_name,
            points=e.points,
            predictions_scored=e.predictions_scored,
            is_self=bool(current_user_id and e.user_id == current_user_id),
        )
        for e in entries
    ]


def build_leaderboard_update_event(
    match_id: str,
    game_no: int,
    innings: InningsNumber,
    over: int,
    leaderboard: list[LeaderboardEntry],
) -> dict[str, Any]:
    """Build a public WebSocket leaderboard_update payload with user_ids omitted."""
    ev = WsLeaderboardUpdateEvent(
        type="leaderboard_update",
        match_id=match_id,
        game_no=game_no,
        innings=innings,
        over=over,
        leaderboard=sanitize_public_leaderboard_entries(leaderboard),
    )
    return ev.model_dump(exclude_none=True)


class BallSimulator:
    """Emits live cricket deliveries (>= 1 / 3s) with distributed lock leadership."""

    def __init__(
        self,
        settings: Settings,
        store: StoreProtocol,
        hub: RedisHub,
        ai_service: AIService,
        ball_cache: Any | None = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._hub = hub
        self._ai = ai_service
        self._ball_cache = ball_cache
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._bg_tasks: set[asyncio.Task[None]] = set()
        self._stop_events: dict[str, asyncio.Event] = {}
        self._reset_events: dict[str, asyncio.Event] = {}
        self._last_forced_at: dict[str, float] = {}
        self._emit_locks: dict[str, asyncio.Lock] = {}
        self._owner_id = f"api-{uuid.uuid4().hex[:12]}"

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
        task = self._tasks.get(match_id)
        return task is not None and not task.done()

    async def is_running_shared(self, match_id: str) -> bool:
        state = await self._hub.get_simulator_state(match_id)
        if state == "paused":
            return False
        if state == "running":
            return True
        return self.is_running(match_id)

    async def start(self, match_id: str = "demo") -> bool:
        await self._hub.set_simulator_state(match_id, "running")
        if self.is_running(match_id):
            return False
        stop_event = asyncio.Event()
        reset_event = asyncio.Event()
        self._stop_events[match_id] = stop_event
        self._reset_events[match_id] = reset_event
        task = asyncio.create_task(self._run_loop(match_id, stop_event, reset_event))
        self._tasks[match_id] = task
        return True

    async def stop(self, match_id: str = "demo") -> bool:
        prev_state = await self._hub.get_simulator_state(match_id)
        await self._hub.set_simulator_state(match_id, "paused")

        stopped_local = False
        ev = self._stop_events.pop(match_id, None)
        task = self._tasks.pop(match_id, None)
        if ev is not None:
            ev.set()
            stopped_local = True
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            stopped_local = True

        return stopped_local or prev_state == "running"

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

        Never emits a ball without holding the distributed emit lock.
        When `forced_outcome` is provided (admin instant delivery button), reserve priority
        immediately BEFORE acquiring the lock so any racing automatic tick yields and the
        forced outcome lands as the exact next ball.
        """
        if forced_outcome is not None:
            self._last_forced_at[match_id] = time.monotonic()
            reset_ev = self._reset_events.get(match_id)
            if reset_ev is not None:
                reset_ev.set()

        emit_lock_key = f"lock:simulator:emit:{match_id}"
        emit_owner = f"{self._owner_id}-emit-{uuid.uuid4().hex[:6]}"
        max_attempts = 40 if forced_outcome is not None else 5

        async with self._get_emit_lock(match_id):
            # If this is an automatic tick and an admin just triggered a forced delivery,
            # yield immediately so the forced outcome lands on the exact next ball.
            if forced_outcome is None:
                last_forced = self._last_forced_at.get(match_id, 0.0)
                min_gap = max(0.2, self._settings.simulator_interval_seconds) * 0.85
                if last_forced > 0 and (time.monotonic() - last_forced) < min_gap:
                    return None

            acquired = False
            for attempt in range(max_attempts):
                acquired = await self._hub.acquire_lock(
                    emit_lock_key, emit_owner, ttl_ms=4000
                )
                if acquired:
                    break
                if attempt + 1 < max_attempts:
                    await asyncio.sleep(0.05)

            if not acquired:
                logger.warning(
                    "Skipping emit for %s: could not acquire emit lock after %d attempts.",
                    match_id,
                    max_attempts,
                )
                return None

            try:
                match = await self._store.get_match(match_id)
                if not match:
                    return None
                balls = await self._store.get_game_balls(
                    match_id, match.current_game_no
                )
                cursor = MatchSimCursor.from_balls(balls)
                ev = await self._emit_from_cursor(
                    match, balls, cursor, forced_outcome=forced_outcome
                )
                if forced_outcome is not None:
                    if ev is not None and ev.scoreboard.status == "completed":
                        self._last_forced_at.pop(match_id, None)
                    else:
                        self._last_forced_at[match_id] = time.monotonic()
                return ev
            finally:
                await self._hub.release_lock(emit_lock_key, emit_owner)

    async def _emit_from_cursor(
        self,
        match: Match,
        existing_balls: list[Any],
        cursor: MatchSimCursor,
        forced_outcome: str | None = None,
    ) -> WsBallEvent:
        prev_sb = (
            compute_scoreboard(match, existing_balls) if existing_balls else None
        )
        needs_next_game = match.status == "completed" or (
            prev_sb is not None and prev_sb.status == "completed"
        )
        delivery = (
            None
            if needs_next_game
            else cursor.generate_next(match, forced_outcome=forced_outcome)
        )

        if needs_next_game or (delivery is not None and delivery.match_reset_needed):
            # Ensure any leftover unscored predictions from the finished game are settled first
            await self._settle_game_predictions(
                match.id, match.current_game_no, existing_balls, reason="match_ended"
            )
            # Keep match ID forever ('demo'), advance game_no, preserve monotonic seq, prune old games
            advanced = await self._store.advance_match_game(match.id)
            if self._ball_cache is not None:
                self._ball_cache.invalidate(match.id)
            if advanced is None:
                raise RuntimeError(f"Match '{match.id}' vanished while advancing game.")
            match = advanced
            existing_balls = []
            cursor = MatchSimCursor()
            delivery = cursor.generate_next(match, forced_outcome=forced_outcome)
        elif delivery is not None and delivery.innings != match.current_innings:
            await self._store.update_match_state(match.id, "live", delivery.innings)
            match = match.model_copy(
                update={"status": "live", "current_innings": delivery.innings}
            )

        assert delivery is not None
        game_no = match.current_game_no
        template_commentary = format_ball_commentary(
            over_num=delivery.over_num,
            ball_in_over=delivery.ball_in_over,
            batter=delivery.batter,
            bowler=delivery.bowler,
            runs=delivery.runs,
            extras=delivery.extras,
            extra_type=delivery.extra_type,
            is_wicket=delivery.is_wicket,
            wicket_type=delivery.wicket_type,
        )

        ball = await self._store.append_ball(
            match_id=match.id,
            game_no=game_no,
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
            commentary=template_commentary,
        )
        all_balls = [*existing_balls, ball]
        scoreboard = compute_scoreboard(
            match, all_balls, last_seq_override=ball.seq
        )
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
            game_no=ball.game_no,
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
            commentary=ball.commentary,
            created_at=ball.created_at,
            scoreboard=scoreboard,
        )

        # Broadcast ball event IMMEDIATELY with template commentary (non-blocking)
        await self._hub.publish_event(match.id, ball_event.model_dump())

        # On over completion OR mid-over innings completion:
        # batch AI commentary (1 call for all balls in the over) & score predictions
        if delivery.over_completed or innings_completed:
            over_balls = [
                b
                for b in all_balls
                if b.game_no == ball.game_no
                and b.innings == delivery.innings
                and b.over_num == delivery.over_num
            ]
            self._track_bg_task(
                self._generate_and_publish_over_commentary(match.id, over_balls)
            )
            if innings_completed:
                if scoreboard.status == "completed" or delivery.innings == 2:
                    self._track_bg_task(
                        self._settle_game_predictions(
                            match.id,
                            ball.game_no,
                            all_balls,
                            reason="match_ended",
                            publish_over=(delivery.innings, delivery.over_num),
                        )
                    )
                else:
                    self._track_bg_task(
                        self._settle_innings_predictions(
                            match.id,
                            ball.game_no,
                            delivery.innings,
                            all_balls,
                            reason="innings_ended",
                            publish_over=(delivery.innings, delivery.over_num),
                        )
                    )
            else:
                self._track_bg_task(
                    self._score_over_predictions(
                        match.id,
                        delivery.innings,
                        delivery.over_num,
                        all_balls,
                        game_no=ball.game_no,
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

    async def _settle_prediction_batch(
        self,
        match_id: str,
        game_no: int,
        game_balls: list[Any],
        pending: list[Any],
        void_reason: str,
        publish_over: tuple[InningsNumber, int] | None = None,
    ) -> int:
        settled_overs: set[tuple[InningsNumber, int]] = set()
        settled_count = 0
        for pred in pending:
            if pred.id is None:
                continue
            over_balls = [
                b
                for b in game_balls
                if b.game_no == game_no
                and b.innings == pred.innings
                and b.over_num == pred.over_num
            ]
            if over_balls:
                over_runs = sum(b.runs + b.extras for b in over_balls)
                pts = score_prediction(pred.bucket, over_runs)
                await self._store.score_prediction_record(pred.id, pts)
            else:
                await self._store.void_prediction_record(pred.id, reason=void_reason)
            settled_overs.add((pred.innings, pred.over_num))
            settled_count += 1
        if settled_count > 0 or publish_over is not None:
            leaderboard = await self._store.get_leaderboard(match_id, game_no=game_no)
            if settled_overs:
                last_inn, last_over = max(settled_overs)
            else:
                assert publish_over is not None
                last_inn, last_over = publish_over
            ev_payload = build_leaderboard_update_event(
                match_id=match_id,
                game_no=game_no,
                innings=last_inn,
                over=last_over,
                leaderboard=leaderboard,
            )
            await self._hub.publish_event(match_id, ev_payload)
        return settled_count

    async def _settle_innings_predictions(
        self,
        match_id: str,
        game_no: int,
        innings: InningsNumber,
        game_balls: list[Any],
        reason: str = "innings_ended",
        publish_over: tuple[InningsNumber, int] | None = None,
    ) -> int:
        try:
            all_pending = await self._store.get_all_unscored_predictions(
                match_id, game_no=game_no
            )
            pending = [p for p in all_pending if p.innings == innings]
            return await self._settle_prediction_batch(
                match_id,
                game_no,
                game_balls,
                pending,
                void_reason=reason,
                publish_over=publish_over,
            )
        except Exception as exc:
            logger.warning(
                "Innings prediction settlement failed for %s game %s inn %s: %s",
                match_id,
                game_no,
                innings,
                exc,
            )
            return 0

    async def _settle_game_predictions(
        self,
        match_id: str,
        game_no: int,
        game_balls: list[Any],
        reason: str = "match_ended",
        publish_over: tuple[InningsNumber, int] | None = None,
    ) -> int:
        try:
            pending = await self._store.get_all_unscored_predictions(
                match_id, game_no=game_no
            )
            return await self._settle_prediction_batch(
                match_id,
                game_no,
                game_balls,
                pending,
                void_reason=reason,
                publish_over=publish_over,
            )
        except Exception as exc:
            logger.warning(
                "Game prediction settlement failed for %s game %s: %s",
                match_id,
                game_no,
                exc,
            )
            return 0

    async def recover_completed_match(self, match_id: str = "demo") -> bool:
        """Recover a match (such as 'demo') that is stuck in completed state on startup."""
        match = await self._store.get_match(match_id)
        if not match:
            return False
        game_balls = await self._store.get_game_balls(match_id, match.current_game_no)
        sb = compute_scoreboard(match, game_balls) if game_balls else None
        is_completed = (
            match.status == "completed"
            or (sb is not None and sb.status == "completed")
            or (
                sb is not None
                and sb.innings == 2
                and (
                    sb.wickets >= MAX_WICKETS_PER_INNINGS
                    or sb.legal_balls >= MAX_OVERS_PER_INNINGS * 6
                )
            )
        )
        if not is_completed:
            return False

        await self._settle_game_predictions(
            match_id, match.current_game_no, game_balls, reason="match_ended"
        )
        if game_balls:
            await self._store.advance_match_game(match_id)
            if self._ball_cache is not None:
                self._ball_cache.invalidate(match_id)
        else:
            await self._store.update_match_state(match_id, "live", 1)
        logger.info("Recovered completed match '%s' back to live.", match_id)
        return True

    async def recover_unscored_predictions(self, match_id: str) -> int:
        """Settle or void any pending predictions for overs/innings/games that already ended."""
        match = await self._store.get_match(match_id)
        if not match:
            return 0
        pending = await self._store.get_all_unscored_predictions(match_id)
        if not pending:
            return 0

        pending_by_game: dict[int, list[Any]] = {}
        for pred in pending:
            pending_by_game.setdefault(pred.game_no, []).append(pred)

        scored_count = 0
        for game_no, preds in sorted(pending_by_game.items()):
            game_balls = await self._store.get_game_balls(match_id, game_no)
            if game_no < match.current_game_no:
                scored_count += await self._settle_game_predictions(
                    match_id, game_no, game_balls, reason="match_ended"
                )
                continue

            if not game_balls:
                if match.status == "completed":
                    scored_count += await self._settle_game_predictions(
                        match_id, game_no, [], reason="match_ended"
                    )
                continue

            scoreboard = compute_scoreboard(match, game_balls)
            current_innings = scoreboard.innings
            scored_overs: set[tuple[InningsNumber, int]] = set()
            game_settled = 0

            for pred in preds:
                if pred.id is None:
                    continue
                inn_balls = [b for b in game_balls if b.innings == pred.innings]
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
                    if over_balls:
                        over_runs = sum(b.runs + b.extras for b in over_balls)
                        pts = score_prediction(pred.bucket, over_runs)
                        await self._store.score_prediction_record(pred.id, pts)
                    else:
                        reason = (
                            "match_ended"
                            if scoreboard.status == "completed"
                            else ("innings_ended" if inn_ended else "over_not_played")
                        )
                        await self._store.void_prediction_record(
                            pred.id, reason=reason
                        )
                    scored_overs.add((pred.innings, pred.over_num))
                    game_settled += 1

            if game_settled > 0:
                leaderboard = await self._store.get_leaderboard(
                    match_id, game_no=game_no
                )
                last_inn, last_over = max(scored_overs)
                ev_payload = build_leaderboard_update_event(
                    match_id=match_id,
                    game_no=game_no,
                    innings=last_inn,
                    over=last_over,
                    leaderboard=leaderboard,
                )
                await self._hub.publish_event(match_id, ev_payload)
                scored_count += game_settled

        return scored_count

    async def _generate_and_publish_over_commentary(
        self, match_id: str, over_balls: list[Any]
    ) -> None:
        if not over_balls:
            return
        try:
            viewers = await self._hub.get_viewer_count(match_id)
            if viewers <= 0:
                return
            updates = await self._ai.generate_batch_commentary(over_balls)
            if not isinstance(updates, dict):
                return
        except Exception as exc:
            logger.warning("Batch commentary task failed for %s: %s", match_id, exc)
            return

        for ball in over_balls:
            line = clean_commentary_line(updates.get(ball.seq))
            if line is None:
                continue
            try:
                await self._store.update_ball_commentary(match_id, ball.seq, line)
                ev = WsCommentaryUpdateEvent(
                    type="commentary_update",
                    match_id=match_id,
                    game_no=ball.game_no,
                    seq=ball.seq,
                    commentary=line,
                )
                await self._hub.publish_event(match_id, ev.model_dump())
            except Exception as exc:
                logger.warning(
                    "Commentary update failed for %s seq %s: %s",
                    match_id,
                    ball.seq,
                    exc,
                )

    async def _score_over_predictions(
        self,
        match_id: str,
        innings: InningsNumber,
        over_num: int,
        all_balls: list[Any],
        game_no: int | None = None,
    ) -> None:
        try:
            if game_no is None:
                match = await self._store.get_match(match_id)
                target_game = match.current_game_no if match else 1
            else:
                target_game = int(game_no)

            over_balls = [
                b
                for b in all_balls
                if b.game_no == target_game
                and b.innings == innings
                and b.over_num == over_num
            ]
            over_runs = sum(b.runs + b.extras for b in over_balls)
            pending = await self._store.get_unscored_predictions_for_over(
                match_id, innings, over_num, game_no=target_game
            )
            for pred in pending:
                if pred.id is None:
                    continue
                pts = score_prediction(pred.bucket, over_runs)
                await self._store.score_prediction_record(pred.id, pts)

            leaderboard = await self._store.get_leaderboard(
                match_id, game_no=target_game
            )
            ev_payload = build_leaderboard_update_event(
                match_id=match_id,
                game_no=target_game,
                innings=innings,
                over=over_num,
                leaderboard=leaderboard,
            )
            await self._hub.publish_event(match_id, ev_payload)
        except Exception as exc:
            logger.warning(
                "Prediction scoring failed for %s game %s inn %s over %s: %s",
                match_id,
                game_no,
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
            game_no = match.current_game_no
            stats = compute_match_stats(match, all_balls, innings=innings)
            viewers = await self._hub.get_viewer_count(match.id)
            if viewers <= 0:
                summary = deterministic_innings_summary(innings, stats)
            else:
                summary = await self._ai.generate_innings_summary(innings, stats)
            # Never expose internal AI model tier publicly
            if isinstance(summary, dict):
                summary = {k: v for k, v in summary.items() if k != "model_tier"}
            await self._store.save_innings_summary(
                match.id, innings, summary, game_no=game_no
            )
            ev = WsInningsSummaryEvent(
                type="innings_summary",
                match_id=match.id,
                game_no=game_no,
                innings=innings,
                highlights=summary,
            )
            await self._hub.publish_event(match.id, ev.model_dump())
        except Exception as exc:
            logger.warning(
                "Innings summary failed for %s game %s inn %s: %s",
                match.id,
                match.current_game_no,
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
                sim_state = await self._hub.get_simulator_state(match_id)
                if sim_state == "paused":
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
                if sim_state == "paused":
                    await self._hub.release_lock(lock_key, self._owner_id)
                    has_lock = False
                    continue

                sleep_s = interval
                try:
                    ev = await self.emit_single_ball(match_id)
                    if ev is not None and ev.scoreboard.status == "completed":
                        # Start next game promptly with no gap over 3 s
                        sleep_s = min(interval, 2.0)
                except Exception as exc:
                    logger.warning("Simulator tick error for %s: %s", match_id, exc)

                await _sleep_or_interrupt(sleep_s)
        except asyncio.CancelledError:
            raise
        finally:
            if has_lock:
                await self._hub.release_lock(lock_key, self._owner_id)
