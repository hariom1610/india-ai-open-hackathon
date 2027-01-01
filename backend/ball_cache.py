"""In-memory per-match cache for the current game's balls.

Avoids reloading current-game history from the database on WebSocket reconnects
(`since=0` or `since` inside the current game) and REST scoreboard/prediction/Ask
reads, while staying safe across concurrent ball publishes, commentary updates,
game_no rollovers, pruning, and Redis disconnects.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from shared.contracts import Ball


@dataclass
class _CachedGame:
    game_no: int
    balls: list[Ball]
    last_seq: int


class CurrentGameBallCache:
    """Stores only the single current game per match, guarded by a version counter."""

    def __init__(self) -> None:
        self._games: dict[str, _CachedGame] = {}
        self._versions: dict[str, int] = {}

    def get_version(self, match_id: str) -> int:
        return self._versions.get(match_id, 0)

    def _bump_version(self, match_id: str) -> int:
        nxt = self._versions.get(match_id, 0) + 1
        self._versions[match_id] = nxt
        return nxt

    def invalidate(self, match_id: str) -> None:
        """Drop cached balls for a match and bump its version so in-flight loads abort."""
        self._games.pop(match_id, None)
        self._bump_version(match_id)

    def clear(self) -> None:
        for match_id in list(self._games.keys()):
            self._bump_version(match_id)
        self._games.clear()

    def get_current_game_balls(
        self,
        match_id: str,
        game_no: int,
        observed_last_seq: int,
    ) -> list[Ball] | None:
        """Return a shallow copy of cached current-game balls if valid and up to date."""
        entry = self._games.get(match_id)
        if entry is None:
            return None
        if entry.game_no != game_no:
            self.invalidate(match_id)
            return None
        if entry.last_seq < observed_last_seq:
            return None
        return list(entry.balls)

    def get_balls_since_if_covered(
        self,
        match_id: str,
        game_no: int,
        observed_last_seq: int,
        since_seq: int,
    ) -> tuple[list[Ball], list[Ball]] | None:
        """Return (prefix_balls, replay_balls) if `since_seq` is covered by current game.

        Returns None when `since_seq` reaches into an earlier retained game or the cache
        cannot prove completeness for the current game.
        """
        if since_seq >= observed_last_seq:
            entry = self._games.get(match_id)
            if entry is not None and entry.game_no == game_no and entry.last_seq > observed_last_seq:
                # A newer ball already landed in cache; split it cleanly.
                prefix: list[Ball] = []
                replay: list[Ball] = []
                if entry.balls and since_seq >= entry.balls[0].seq - 1:
                    for b in entry.balls:
                        if b.seq <= since_seq:
                            prefix.append(b)
                        else:
                            replay.append(b)
                    return prefix, replay
                return None
            return [], []

        entry = self._games.get(match_id)
        if entry is None:
            return None
        if entry.game_no != game_no:
            self.invalidate(match_id)
            return None
        if entry.last_seq < observed_last_seq:
            return None
        if not entry.balls:
            return None
        if since_seq < entry.balls[0].seq - 1:
            return None

        prefix = []
        replay = []
        for b in entry.balls:
            if b.seq <= since_seq:
                prefix.append(b)
            else:
                replay.append(b)
        return prefix, replay

    def set_game_balls(
        self,
        match_id: str,
        game_no: int,
        balls: list[Ball],
        *,
        expected_version: int,
        observed_last_seq: int | None = None,
    ) -> bool:
        """Populate cache from an authoritative store load if no concurrent event raced it."""
        if self._versions.get(match_id, 0) != expected_version:
            return False

        filtered = [b for b in balls if b.game_no == game_no]
        if filtered:
            ordered = sorted(filtered, key=lambda b: b.seq)
            max_ball_seq = ordered[-1].seq
            if observed_last_seq is not None and observed_last_seq > max_ball_seq:
                # Likely read mid-rollover or missed a racing ball; do not cache partial state.
                return False
            self._games[match_id] = _CachedGame(
                game_no=game_no,
                balls=ordered,
                last_seq=max_ball_seq,
            )
            return True

        # Only cache an empty game when no prior ball exists at all (observed_last_seq == 0);
        # avoid poisoning cache during a game rollover race.
        if observed_last_seq == 0:
            self._games[match_id] = _CachedGame(
                game_no=game_no,
                balls=[],
                last_seq=0,
            )
            return True
        return False

    def apply_event(self, match_id: str, event: dict[str, Any]) -> None:
        """Update or invalidate cached balls in response to a published/received event."""
        ev_type = event.get("type")
        if ev_type == "ball":
            self._apply_ball_event(match_id, event)
            return
        if ev_type == "commentary_update":
            self._apply_commentary_update(match_id, event)
            return
        if ev_type == "_resync" and event.get("reason") == "redis_reconnected":
            self.invalidate(match_id)

    def _apply_ball_event(self, match_id: str, event: dict[str, Any]) -> None:
        try:
            ball = Ball.model_validate(event)
        except Exception:
            self.invalidate(match_id)
            return

        entry = self._games.get(match_id)
        if entry is None:
            # Bump version so an in-flight cold DB load cannot store pre-ball state.
            self._bump_version(match_id)
            return

        if ball.game_no < entry.game_no:
            return

        if ball.game_no > entry.game_no:
            self._bump_version(match_id)
            if ball.game_no == entry.game_no + 1 and ball.seq == entry.last_seq + 1:
                self._games[match_id] = _CachedGame(
                    game_no=ball.game_no,
                    balls=[ball],
                    last_seq=ball.seq,
                )
            else:
                self._games.pop(match_id, None)
            return

        # Same game_no
        if ball.seq <= entry.last_seq:
            return
        if ball.seq == entry.last_seq + 1:
            self._bump_version(match_id)
            entry.balls.append(ball)
            entry.last_seq = ball.seq
            return

        # Gap detected — drop cache so the next reader reloads contiguous state from store.
        self.invalidate(match_id)

    def _apply_commentary_update(self, match_id: str, event: dict[str, Any]) -> None:
        commentary = event.get("commentary")
        if not isinstance(commentary, str):
            return
        try:
            seq = int(event["seq"])
        except (KeyError, TypeError, ValueError):
            return

        ev_game_no = event.get("game_no")
        if ev_game_no is not None:
            try:
                target_game_no: int | None = int(ev_game_no)
            except (TypeError, ValueError):
                return
        else:
            target_game_no = None

        self._bump_version(match_id)
        entry = self._games.get(match_id)
        if entry is None:
            return
        if target_game_no is not None and target_game_no != entry.game_no:
            return

        for idx in range(len(entry.balls) - 1, -1, -1):
            if entry.balls[idx].seq == seq:
                entry.balls[idx] = entry.balls[idx].model_copy(
                    update={"commentary": commentary}
                )
                return
