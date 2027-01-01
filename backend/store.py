"""Data repository layer with Postgres (asyncpg) and in-memory fallback."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
import uuid
from datetime import datetime, timezone
from typing import Any, Protocol

from backend.config import Settings
from shared.contracts import (
    Ball,
    ChatMessage,
    ExtraType,
    InningsNumber,
    LeaderboardEntry,
    Match,
    MatchStatus,
    PredictionBucket,
    PredictionRecord,
    UserProfile,
    UserRole,
)


RETAINED_GAMES_COUNT = 5


class DuplicatePredictionError(Exception):
    """Raised when a user submits a duplicate prediction for (match, game_no, innings, over_num)."""


class DuplicateUserError(Exception):
    """Raised when attempting to register an already existing email."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=bytes.fromhex(salt),
        n=2**14,
        r=8,
        p=1,
    )
    return f"{salt}${dk.hex()}"


def _verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt_hex, expected_hex = stored_hash.split("$", 1)
        dk = hashlib.scrypt(
            password.encode("utf-8"),
            salt=bytes.fromhex(salt_hex),
            n=2**14,
            r=8,
            p=1,
        )
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def _to_iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    return str(value)


class StoreProtocol(Protocol):
    mode: str

    async def init(self) -> None: ...
    async def close(self) -> None: ...

    # Profiles / local auth users
    async def get_profile_by_id(self, user_id: str) -> UserProfile | None: ...
    async def get_profile_by_email(self, email: str) -> UserProfile | None: ...
    async def upsert_profile(
        self, user_id: str, email: str, name: str, role: UserRole = "fan"
    ) -> UserProfile: ...
    async def create_local_user(
        self, email: str, password: str, name: str, role: UserRole = "fan"
    ) -> UserProfile: ...
    async def verify_local_user(self, email: str, password: str) -> UserProfile | None: ...

    # Matches
    async def list_matches(self) -> list[Match]: ...
    async def get_match(self, match_id: str) -> Match | None: ...
    async def upsert_match(self, match: Match) -> Match: ...
    async def update_match_state(
        self, match_id: str, status: MatchStatus, current_innings: InningsNumber
    ) -> None: ...
    async def advance_match_game(
        self, match_id: str, keep_games: int = RETAINED_GAMES_COUNT
    ) -> Match | None: ...
    async def prune_old_games(
        self, match_id: str, keep_games: int = RETAINED_GAMES_COUNT
    ) -> int: ...

    # Balls
    async def append_ball(
        self,
        match_id: str,
        innings: InningsNumber,
        over_num: int,
        ball_in_over: int,
        is_legal: bool,
        runs: int,
        extras: int,
        extra_type: ExtraType | None,
        is_wicket: bool,
        wicket_type: str | None,
        batter: str,
        bowler: str,
        commentary: str | None = None,
        seq: int | None = None,
        game_no: int | None = None,
    ) -> Ball: ...
    async def get_balls_since(self, match_id: str, since_seq: int) -> list[Ball]: ...
    async def get_game_balls(self, match_id: str, game_no: int) -> list[Ball]: ...
    async def get_all_balls(self, match_id: str) -> list[Ball]: ...
    async def update_ball_commentary(
        self, match_id: str, seq: int, commentary: str
    ) -> None: ...
    async def get_last_seq(self, match_id: str) -> int: ...
    async def reset_match_balls(self, match_id: str) -> None: ...

    # Predictions & Leaderboard
    async def create_prediction(
        self,
        match_id: str,
        user_id: str,
        innings: InningsNumber,
        over_num: int,
        bucket: PredictionBucket,
        game_no: int | None = None,
    ) -> PredictionRecord: ...
    async def get_unscored_predictions_for_over(
        self,
        match_id: str,
        innings: InningsNumber,
        over_num: int,
        game_no: int | None = None,
    ) -> list[PredictionRecord]: ...
    async def get_all_unscored_predictions(
        self, match_id: str, game_no: int | None = None
    ) -> list[PredictionRecord]: ...
    async def get_user_predictions(
        self, match_id: str, user_id: str, game_no: int | None = None
    ) -> list[PredictionRecord]: ...
    async def score_prediction_record(self, prediction_id: int, points: int) -> None: ...
    async def void_prediction_record(
        self, prediction_id: int, reason: str = "over_not_played"
    ) -> None: ...
    async def get_leaderboard(
        self, match_id: str, game_no: int | None = None
    ) -> list[LeaderboardEntry]: ...
    async def get_all_time_leaderboard(self) -> list[LeaderboardEntry]: ...

    # Privacy-minimal Metrics & Durable AI Daily Quota
    async def record_visit(self, returning: bool = False) -> None: ...
    async def get_admin_metrics(self) -> dict[str, Any]: ...
    async def get_daily_ai_rpd(self, quota_date: str, tier: str) -> int: ...
    async def increment_daily_ai_rpd(self, quota_date: str, tier: str) -> int: ...

    # Chat
    async def add_chat_message(
        self, match_id: str, user_id: str, user_name: str, text: str
    ) -> ChatMessage: ...
    async def get_recent_chat_messages(
        self, match_id: str, limit: int = 50
    ) -> list[ChatMessage]: ...

    # Innings Summaries
    async def save_innings_summary(
        self,
        match_id: str,
        innings: InningsNumber,
        highlights: dict[str, Any] | list[str],
        game_no: int | None = None,
    ) -> None: ...
    async def get_innings_summaries(
        self, match_id: str, game_no: int | None = None
    ) -> list[dict[str, Any]]: ...


class MemoryStore:
    """Thread-safe async in-memory store mirroring the Postgres schema 1:1."""

    mode = "memory"

    def __init__(self, admin_email: str = "", admin_password: str = "") -> None:
        self._lock = asyncio.Lock()
        self._profiles: dict[str, UserProfile] = {}
        self._passwords: dict[str, str] = {}
        self._emails: dict[str, str] = {}  # lower(email) -> user_id
        self._matches: dict[str, Match] = {}
        self._match_last_seq: dict[str, int] = {}
        self._balls: dict[str, list[Ball]] = {}
        self._ball_id_seq = 0
        self._predictions: list[PredictionRecord] = []
        self._prediction_id_seq = 0
        self._prediction_keys: set[tuple[str, int, str, int, int]] = set()
        self._chat: dict[str, list[ChatMessage]] = {}
        self._chat_id_seq = 0
        self._summaries: dict[tuple[str, int, int], dict[str, Any]] = {}
        self._daily_visits: dict[str, dict[str, int]] = {}
        self._ai_rpd_daily: dict[tuple[str, str], int] = {}
        self._admin_email = admin_email.strip().lower()
        self._admin_password = admin_password

    async def init(self) -> None:
        async with self._lock:
            if "demo" not in self._matches:
                self._matches["demo"] = Match(
                    id="demo",
                    team_a="India",
                    team_b="Australia",
                    status="live",
                    current_innings=1,
                    current_game_no=1,
                    created_at=_utc_now_iso(),
                )
            self._match_last_seq.setdefault("demo", 0)
            self._balls.setdefault("demo", [])
            self._chat.setdefault("demo", [])

            if self._admin_email and self._admin_password and self._admin_email not in self._emails:
                uid = str(uuid.uuid4())
                profile = UserProfile(
                    id=uid,
                    email=self._admin_email,
                    name="Admin",
                    role="admin",
                )
                self._profiles[uid] = profile
                self._emails[self._admin_email] = uid
                self._passwords[uid] = _hash_password(self._admin_password)

    async def close(self) -> None:
        return None

    async def get_profile_by_id(self, user_id: str) -> UserProfile | None:
        async with self._lock:
            return self._profiles.get(user_id)

    async def get_profile_by_email(self, email: str) -> UserProfile | None:
        async with self._lock:
            uid = self._emails.get(email.strip().lower())
            return self._profiles.get(uid) if uid else None

    async def upsert_profile(
        self, user_id: str, email: str, name: str, role: UserRole = "fan"
    ) -> UserProfile:
        async with self._lock:
            normalized = email.strip().lower()
            existing = self._profiles.get(user_id)
            if existing:
                return existing
            profile = UserProfile(id=user_id, email=normalized, name=name.strip(), role=role)
            self._profiles[user_id] = profile
            self._emails[normalized] = user_id
            return profile

    async def create_local_user(
        self, email: str, password: str, name: str, role: UserRole = "fan"
    ) -> UserProfile:
        async with self._lock:
            normalized = email.strip().lower()
            if normalized in self._emails:
                raise DuplicateUserError("Email is already registered.")
            uid = str(uuid.uuid4())
            profile = UserProfile(id=uid, email=normalized, name=name.strip(), role=role)
            self._profiles[uid] = profile
            self._emails[normalized] = uid
            self._passwords[uid] = _hash_password(password)
            return profile

    async def verify_local_user(self, email: str, password: str) -> UserProfile | None:
        async with self._lock:
            uid = self._emails.get(email.strip().lower())
            if not uid:
                return None
            pw_hash = self._passwords.get(uid)
            if not pw_hash or not _verify_password(password, pw_hash):
                return None
            return self._profiles.get(uid)

    async def list_matches(self) -> list[Match]:
        async with self._lock:
            return list(self._matches.values())

    async def get_match(self, match_id: str) -> Match | None:
        async with self._lock:
            return self._matches.get(match_id)

    async def upsert_match(self, match: Match) -> Match:
        async with self._lock:
            self._matches[match.id] = match
            self._match_last_seq.setdefault(match.id, 0)
            self._balls.setdefault(match.id, [])
            self._chat.setdefault(match.id, [])
            return match

    async def update_match_state(
        self, match_id: str, status: MatchStatus, current_innings: InningsNumber
    ) -> None:
        async with self._lock:
            m = self._matches.get(match_id)
            if m:
                self._matches[match_id] = m.model_copy(
                    update={"status": status, "current_innings": current_innings}
                )

    def _prune_old_games_locked(
        self, match_id: str, current_game_no: int, keep_games: int = RETAINED_GAMES_COUNT
    ) -> int:
        safe_keep = max(1, keep_games)
        min_retained = max(1, current_game_no - (safe_keep - 1))

        balls = self._balls.get(match_id, [])
        kept_balls = [b for b in balls if b.game_no >= min_retained]
        pruned = len(balls) - len(kept_balls)
        self._balls[match_id] = kept_balls

        kept_preds = [
            p
            for p in self._predictions
            if not (p.match_id == match_id and p.game_no < min_retained)
        ]
        pruned += len(self._predictions) - len(kept_preds)
        self._predictions = kept_preds
        self._prediction_keys = {
            k
            for k in self._prediction_keys
            if not (k[0] == match_id and k[1] < min_retained)
        }

        stale_summary_keys = [
            k
            for k in self._summaries
            if k[0] == match_id and k[1] < min_retained
        ]
        for k in stale_summary_keys:
            del self._summaries[k]
        pruned += len(stale_summary_keys)
        return pruned

    async def advance_match_game(
        self, match_id: str, keep_games: int = RETAINED_GAMES_COUNT
    ) -> Match | None:
        async with self._lock:
            m = self._matches.get(match_id)
            if not m:
                return None
            new_game_no = m.current_game_no + 1
            updated = m.model_copy(
                update={
                    "status": "live",
                    "current_innings": 1,
                    "current_game_no": new_game_no,
                }
            )
            self._matches[match_id] = updated
            self._prune_old_games_locked(match_id, new_game_no, keep_games=keep_games)
            return updated

    async def prune_old_games(
        self, match_id: str, keep_games: int = RETAINED_GAMES_COUNT
    ) -> int:
        async with self._lock:
            m = self._matches.get(match_id)
            if not m:
                return 0
            return self._prune_old_games_locked(
                match_id, m.current_game_no, keep_games=keep_games
            )

    async def append_ball(
        self,
        match_id: str,
        innings: InningsNumber,
        over_num: int,
        ball_in_over: int,
        is_legal: bool,
        runs: int,
        extras: int,
        extra_type: ExtraType | None,
        is_wicket: bool,
        wicket_type: str | None,
        batter: str,
        bowler: str,
        commentary: str | None = None,
        seq: int | None = None,
        game_no: int | None = None,
    ) -> Ball:
        async with self._lock:
            match = self._matches.get(match_id)
            assigned_game_no = (
                int(game_no)
                if game_no is not None
                else (match.current_game_no if match else 1)
            )
            balls = self._balls.setdefault(match_id, [])
            current_last = max(
                self._match_last_seq.get(match_id, 0),
                max((b.seq for b in balls), default=0),
            )
            assigned_seq = int(seq) if seq is not None else (current_last + 1)
            self._match_last_seq[match_id] = max(current_last, assigned_seq)
            self._ball_id_seq += 1
            ball = Ball(
                id=self._ball_id_seq,
                match_id=match_id,
                game_no=assigned_game_no,
                seq=assigned_seq,
                innings=innings,
                over_num=over_num,
                ball_in_over=ball_in_over,
                is_legal=is_legal,
                runs=runs,
                extras=extras,
                extra_type=extra_type,
                is_wicket=is_wicket,
                wicket_type=wicket_type,
                batter=batter,
                bowler=bowler,
                commentary=commentary,
                created_at=_utc_now_iso(),
            )
            balls.append(ball)
            balls.sort(key=lambda b: b.seq)
            return ball

    async def get_balls_since(self, match_id: str, since_seq: int) -> list[Ball]:
        async with self._lock:
            balls = self._balls.get(match_id, [])
            return [b for b in balls if b.seq > since_seq]

    async def get_game_balls(self, match_id: str, game_no: int) -> list[Ball]:
        async with self._lock:
            balls = self._balls.get(match_id, [])
            return [b for b in balls if b.game_no == int(game_no)]

    async def get_all_balls(self, match_id: str) -> list[Ball]:
        async with self._lock:
            return list(self._balls.get(match_id, []))

    async def update_ball_commentary(
        self, match_id: str, seq: int, commentary: str
    ) -> None:
        async with self._lock:
            balls = self._balls.get(match_id, [])
            for idx, b in enumerate(balls):
                if b.seq == seq:
                    balls[idx] = b.model_copy(update={"commentary": commentary})
                    return

    async def get_last_seq(self, match_id: str) -> int:
        async with self._lock:
            balls = self._balls.get(match_id, [])
            return max(
                self._match_last_seq.get(match_id, 0),
                max((b.seq for b in balls), default=0),
            )

    async def reset_match_balls(self, match_id: str) -> None:
        async with self._lock:
            self._balls[match_id] = []
            # Reset predictions for the match while preserving monotonic seq cursor
            self._predictions = [p for p in self._predictions if p.match_id != match_id]
            self._prediction_keys = {
                k for k in self._prediction_keys if k[0] != match_id
            }

    async def create_prediction(
        self,
        match_id: str,
        user_id: str,
        innings: InningsNumber,
        over_num: int,
        bucket: PredictionBucket,
        game_no: int | None = None,
    ) -> PredictionRecord:
        async with self._lock:
            match = self._matches.get(match_id)
            target_game = (
                int(game_no)
                if game_no is not None
                else (match.current_game_no if match else 1)
            )
            key = (match_id, target_game, user_id, int(innings), int(over_num))
            if key in self._prediction_keys:
                raise DuplicatePredictionError(
                    "Prediction already exists for this match, game, innings, and over."
                )
            self._prediction_keys.add(key)
            self._prediction_id_seq += 1
            rec = PredictionRecord(
                id=self._prediction_id_seq,
                match_id=match_id,
                game_no=target_game,
                user_id=user_id,
                innings=innings,
                over_num=over_num,
                bucket=bucket,
                points=None,
                scored=False,
                status="pending",
                void_reason=None,
                created_at=_utc_now_iso(),
            )
            self._predictions.append(rec)
            return rec

    async def get_unscored_predictions_for_over(
        self,
        match_id: str,
        innings: InningsNumber,
        over_num: int,
        game_no: int | None = None,
    ) -> list[PredictionRecord]:
        async with self._lock:
            match = self._matches.get(match_id)
            target_game = (
                int(game_no)
                if game_no is not None
                else (match.current_game_no if match else 1)
            )
            return [
                p
                for p in self._predictions
                if p.match_id == match_id
                and p.game_no == target_game
                and p.innings == innings
                and p.over_num == over_num
                and not p.scored
            ]

    async def get_all_unscored_predictions(
        self, match_id: str, game_no: int | None = None
    ) -> list[PredictionRecord]:
        async with self._lock:
            return [
                p
                for p in self._predictions
                if p.match_id == match_id
                and (game_no is None or p.game_no == int(game_no))
                and not p.scored
            ]

    async def get_user_predictions(
        self, match_id: str, user_id: str, game_no: int | None = None
    ) -> list[PredictionRecord]:
        async with self._lock:
            match = self._matches.get(match_id)
            target_game = (
                int(game_no)
                if game_no is not None
                else (match.current_game_no if match else 1)
            )
            mine = [
                p
                for p in self._predictions
                if p.match_id == match_id
                and p.game_no == target_game
                and p.user_id == user_id
            ]
            mine.sort(key=lambda p: (int(p.innings), int(p.over_num)), reverse=True)
            return mine

    async def score_prediction_record(self, prediction_id: int, points: int) -> None:
        async with self._lock:
            for idx, p in enumerate(self._predictions):
                if p.id == prediction_id and not p.scored:
                    self._predictions[idx] = p.model_copy(
                        update={
                            "points": points,
                            "scored": True,
                            "status": "scored",
                            "void_reason": None,
                        }
                    )
                    return

    async def void_prediction_record(
        self, prediction_id: int, reason: str = "over_not_played"
    ) -> None:
        async with self._lock:
            for idx, p in enumerate(self._predictions):
                if p.id == prediction_id and not p.scored:
                    self._predictions[idx] = p.model_copy(
                        update={
                            "points": 0,
                            "scored": True,
                            "status": "void",
                            "void_reason": reason,
                        }
                    )
                    return

    async def get_leaderboard(
        self, match_id: str, game_no: int | None = None
    ) -> list[LeaderboardEntry]:
        async with self._lock:
            match = self._matches.get(match_id)
            target_game = (
                int(game_no)
                if game_no is not None
                else (match.current_game_no if match else 1)
            )
            totals: dict[str, tuple[int, int]] = {}
            for p in self._predictions:
                if (
                    p.match_id != match_id
                    or p.game_no != target_game
                    or not p.scored
                    or p.status == "void"
                ):
                    continue
                pts, cnt = totals.get(p.user_id, (0, 0))
                totals[p.user_id] = (pts + (p.points or 0), cnt + 1)

            rows = []
            for uid, (pts, cnt) in totals.items():
                prof = self._profiles.get(uid)
                name = prof.name if prof else "Fan"
                rows.append((uid, name, pts, cnt))

            rows.sort(key=lambda r: (-r[2], -r[3], r[1].lower()))
            return [
                LeaderboardEntry(
                    rank=idx + 1,
                    user_id=uid,
                    user_name=name,
                    points=pts,
                    predictions_scored=cnt,
                )
                for idx, (uid, name, pts, cnt) in enumerate(rows)
            ]

    async def get_all_time_leaderboard(self) -> list[LeaderboardEntry]:
        async with self._lock:
            totals: dict[str, tuple[int, int]] = {}
            for p in self._predictions:
                if not p.scored or p.status == "void":
                    continue
                pts, cnt = totals.get(p.user_id, (0, 0))
                totals[p.user_id] = (pts + (p.points or 0), cnt + 1)

            rows = []
            for uid, (pts, cnt) in totals.items():
                prof = self._profiles.get(uid)
                name = prof.name if prof else "Fan"
                rows.append((uid, name, pts, cnt))

            rows.sort(key=lambda r: (-r[2], -r[3], r[1].lower()))
            return [
                LeaderboardEntry(
                    rank=idx + 1,
                    user_id=uid,
                    user_name=name,
                    points=pts,
                    predictions_scored=cnt,
                )
                for idx, (uid, name, pts, cnt) in enumerate(rows)
            ]

    async def record_visit(self, returning: bool = False) -> None:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        async with self._lock:
            row = self._daily_visits.setdefault(today, {"return_visits": 0, "total_visits": 0})
            row["total_visits"] += 1
            if returning:
                row["return_visits"] += 1

    async def get_admin_metrics(self) -> dict[str, Any]:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        async with self._lock:
            total_preds = len(self._predictions)
            unique_fans = len({p.user_id for p in self._predictions})
            ppf = round(total_preds / unique_fans, 2) if unique_fans > 0 else 0.0
            today_row = self._daily_visits.get(today, {"return_visits": 0, "total_visits": 0})
            total_returns = sum(v["return_visits"] for v in self._daily_visits.values())
            return {
                "total_predictions": total_preds,
                "unique_predictors": unique_fans,
                "predictions_per_fan": ppf,
                "return_visits_today": today_row["return_visits"],
                "return_visits_total": total_returns,
            }

    async def get_daily_ai_rpd(self, quota_date: str, tier: str) -> int:
        async with self._lock:
            return self._ai_rpd_daily.get((quota_date, tier), 0)

    async def increment_daily_ai_rpd(self, quota_date: str, tier: str) -> int:
        async with self._lock:
            key = (quota_date, tier)
            self._ai_rpd_daily[key] = self._ai_rpd_daily.get(key, 0) + 1
            return self._ai_rpd_daily[key]

    async def add_chat_message(
        self, match_id: str, user_id: str, user_name: str, text: str
    ) -> ChatMessage:
        async with self._lock:
            self._chat_id_seq += 1
            msg = ChatMessage(
                id=self._chat_id_seq,
                match_id=match_id,
                user_id=user_id,
                user_name=user_name,
                text=text,
                created_at=_utc_now_iso(),
            )
            self._chat.setdefault(match_id, []).append(msg)
            return msg

    async def get_recent_chat_messages(
        self, match_id: str, limit: int = 50
    ) -> list[ChatMessage]:
        async with self._lock:
            msgs = self._chat.get(match_id, [])
            return list(msgs[-limit:])

    async def save_innings_summary(
        self,
        match_id: str,
        innings: InningsNumber,
        highlights: dict[str, Any] | list[str],
        game_no: int | None = None,
    ) -> None:
        async with self._lock:
            match = self._matches.get(match_id)
            target_game = (
                int(game_no)
                if game_no is not None
                else (match.current_game_no if match else 1)
            )
            self._summaries[(match_id, target_game, int(innings))] = {
                "match_id": match_id,
                "game_no": target_game,
                "innings": innings,
                "highlights": highlights,
                "created_at": _utc_now_iso(),
            }

    async def get_innings_summaries(
        self, match_id: str, game_no: int | None = None
    ) -> list[dict[str, Any]]:
        async with self._lock:
            match = self._matches.get(match_id)
            target_game = (
                int(game_no)
                if game_no is not None
                else (match.current_game_no if match else 1)
            )
            return [
                val
                for (m_id, g_no, _), val in sorted(
                    self._summaries.items(), key=lambda x: (x[0][1], x[0][2])
                )
                if m_id == match_id and g_no == target_game
            ]


class PostgresStore:
    """Real PostgreSQL / Supabase repository using 100% parameterized asyncpg queries."""

    mode = "postgres"

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url
        self._pool: Any = None

    async def init(self) -> None:
        import asyncpg  # type: ignore

        self._pool = await asyncpg.create_pool(
            dsn=self._database_url,
            min_size=1,
            max_size=10,
            command_timeout=15,
        )
        # Ensure idempotent demo match seed exists
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO public.matches (
                    id, team_a, team_b, status, current_innings, current_game_no, last_seq
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7)
                ON CONFLICT (id) DO NOTHING
                """,
                "demo",
                "India",
                "Australia",
                "live",
                1,
                1,
                0,
            )

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    def _require_pool(self) -> Any:
        if self._pool is None:
            raise RuntimeError("PostgresStore is not initialized.")
        return self._pool

    @staticmethod
    def _row_to_ball(row: Any) -> Ball:
        return Ball(
            id=int(row["id"]),
            match_id=str(row["match_id"]),
            game_no=int(row["game_no"]),
            seq=int(row["seq"]),
            innings=int(row["innings"]),  # type: ignore[arg-type]
            over_num=int(row["over_num"]),
            ball_in_over=int(row["ball_in_over"]),
            is_legal=bool(row["is_legal"]),
            runs=int(row["runs"]),
            extras=int(row["extras"]),
            extra_type=row["extra_type"],
            is_wicket=bool(row["is_wicket"]),
            wicket_type=row["wicket_type"],
            batter=str(row["batter"]),
            bowler=str(row["bowler"]),
            commentary=row["commentary"],
            created_at=_to_iso(row["created_at"]),
        )

    @staticmethod
    def _row_to_match(row: Any) -> Match:
        return Match(
            id=str(row["id"]),
            team_a=str(row["team_a"]),
            team_b=str(row["team_b"]),
            status=row["status"],
            current_innings=int(row["current_innings"]),
            current_game_no=int(row["current_game_no"]),
            created_at=_to_iso(row["created_at"]),
        )

    @staticmethod
    def _row_to_prediction(row: Any) -> PredictionRecord:
        scored = bool(row["scored"])
        keys = row.keys() if hasattr(row, "keys") else ()
        raw_status = row["status"] if "status" in keys else None
        status_val = raw_status if raw_status in ("pending", "scored", "void") else (
            "scored" if scored else "pending"
        )
        void_reason = row["void_reason"] if "void_reason" in keys else None
        return PredictionRecord(
            id=int(row["id"]),
            match_id=str(row["match_id"]),
            game_no=int(row["game_no"]),
            user_id=str(row["user_id"]),
            innings=int(row["innings"]),
            over_num=int(row["over_num"]),
            bucket=row["bucket"],
            points=row["points"],
            scored=scored,
            status=status_val,
            void_reason=void_reason,
            created_at=_to_iso(row["created_at"]),
        )

    async def get_profile_by_id(self, user_id: str) -> UserProfile | None:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT id::text AS id, email, name, role
                FROM public.profiles
                WHERE id = $1::uuid
                """,
                user_id,
            )
        if not row:
            return None
        return UserProfile(
            id=row["id"],
            email=row["email"],
            name=row["name"],
            role=row["role"],
        )

    async def get_profile_by_email(self, email: str) -> UserProfile | None:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT id::text AS id, email, name, role
                FROM public.profiles
                WHERE LOWER(email) = LOWER($1)
                """,
                email.strip(),
            )
        if not row:
            return None
        return UserProfile(
            id=row["id"],
            email=row["email"],
            name=row["name"],
            role=row["role"],
        )

    async def upsert_profile(
        self, user_id: str, email: str, name: str, role: UserRole = "fan"
    ) -> UserProfile:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO public.profiles (id, email, name, role)
                VALUES ($1::uuid, LOWER($2), $3, $4)
                ON CONFLICT (id) DO UPDATE
                    SET name = EXCLUDED.name
                RETURNING id::text AS id, email, name, role
                """,
                user_id,
                email.strip(),
                name.strip(),
                role,
            )
        return UserProfile(
            id=row["id"],
            email=row["email"],
            name=row["name"],
            role=row["role"],
        )

    async def create_local_user(
        self, email: str, password: str, name: str, role: UserRole = "fan"
    ) -> UserProfile:
        raise RuntimeError(
            "Local user creation is disabled in Postgres mode; use Supabase Auth."
        )

    async def verify_local_user(self, email: str, password: str) -> UserProfile | None:
        return None

    async def list_matches(self) -> list[Match]:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT id, team_a, team_b, status, current_innings, current_game_no, created_at
                FROM public.matches
                ORDER BY created_at ASC
                """
            )
        return [self._row_to_match(r) for r in rows]

    async def get_match(self, match_id: str) -> Match | None:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            r = await conn.fetchrow(
                """
                SELECT id, team_a, team_b, status, current_innings, current_game_no, created_at
                FROM public.matches
                WHERE id = $1
                """,
                match_id,
            )
        if not r:
            return None
        return self._row_to_match(r)

    async def upsert_match(self, match: Match) -> Match:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            r = await conn.fetchrow(
                """
                INSERT INTO public.matches (
                    id, team_a, team_b, status, current_innings, current_game_no, last_seq
                )
                VALUES ($1, $2, $3, $4, $5, $6, 0)
                ON CONFLICT (id) DO UPDATE
                    SET team_a = EXCLUDED.team_a,
                        team_b = EXCLUDED.team_b,
                        status = EXCLUDED.status,
                        current_innings = EXCLUDED.current_innings,
                        current_game_no = EXCLUDED.current_game_no
                RETURNING id, team_a, team_b, status, current_innings, current_game_no, created_at
                """,
                match.id,
                match.team_a,
                match.team_b,
                match.status,
                int(match.current_innings),
                int(match.current_game_no),
            )
        return self._row_to_match(r)

    async def update_match_state(
        self, match_id: str, status: MatchStatus, current_innings: InningsNumber
    ) -> None:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE public.matches
                SET status = $2, current_innings = $3
                WHERE id = $1
                """,
                match_id,
                status,
                int(current_innings),
            )

    @staticmethod
    async def _prune_old_games_conn(
        conn: Any, match_id: str, current_game_no: int, keep_games: int = RETAINED_GAMES_COUNT
    ) -> int:
        safe_keep = max(1, keep_games)
        min_retained = max(1, current_game_no - (safe_keep - 1))
        total = 0
        for table in ("balls", "predictions", "innings_summaries"):
            status_str = await conn.execute(
                f"DELETE FROM public.{table} WHERE match_id = $1 AND game_no < $2",
                match_id,
                min_retained,
            )
            if isinstance(status_str, str):
                parts = status_str.split()
                if parts and parts[-1].isdigit():
                    total += int(parts[-1])
        return total

    async def advance_match_game(
        self, match_id: str, keep_games: int = RETAINED_GAMES_COUNT
    ) -> Match | None:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """
                    UPDATE public.matches
                    SET current_game_no = current_game_no + 1,
                        current_innings = 1,
                        status = 'live'
                    WHERE id = $1
                    RETURNING id, team_a, team_b, status, current_innings, current_game_no, created_at
                    """,
                    match_id,
                )
                if not row:
                    return None
                new_game_no = int(row["current_game_no"])
                await self._prune_old_games_conn(
                    conn, match_id, new_game_no, keep_games=keep_games
                )
        return self._row_to_match(row)

    async def prune_old_games(
        self, match_id: str, keep_games: int = RETAINED_GAMES_COUNT
    ) -> int:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                current_game_no = await conn.fetchval(
                    "SELECT current_game_no FROM public.matches WHERE id = $1 FOR UPDATE",
                    match_id,
                )
                if current_game_no is None:
                    return 0
                return await self._prune_old_games_conn(
                    conn, match_id, int(current_game_no), keep_games=keep_games
                )

    async def append_ball(
        self,
        match_id: str,
        innings: InningsNumber,
        over_num: int,
        ball_in_over: int,
        is_legal: bool,
        runs: int,
        extras: int,
        extra_type: ExtraType | None,
        is_wicket: bool,
        wicket_type: str | None,
        batter: str,
        bowler: str,
        commentary: str | None = None,
        seq: int | None = None,
        game_no: int | None = None,
    ) -> Ball:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                # Atomically lock the match row and allocate the next monotonic seq
                if seq is None:
                    meta = await conn.fetchrow(
                        """
                        UPDATE public.matches
                        SET last_seq = GREATEST(
                            last_seq,
                            COALESCE((SELECT MAX(seq) FROM public.balls WHERE match_id = $1), 0)
                        ) + 1
                        WHERE id = $1
                        RETURNING last_seq, current_game_no
                        """,
                        match_id,
                    )
                    if not meta:
                        raise ValueError(f"Match '{match_id}' not found.")
                    assigned_seq = int(meta["last_seq"])
                    assigned_game_no = (
                        int(game_no)
                        if game_no is not None
                        else int(meta["current_game_no"])
                    )
                else:
                    assigned_seq = int(seq)
                    meta = await conn.fetchrow(
                        """
                        UPDATE public.matches
                        SET last_seq = GREATEST(last_seq, $2)
                        WHERE id = $1
                        RETURNING current_game_no
                        """,
                        match_id,
                        assigned_seq,
                    )
                    if not meta:
                        raise ValueError(f"Match '{match_id}' not found.")
                    assigned_game_no = (
                        int(game_no)
                        if game_no is not None
                        else int(meta["current_game_no"])
                    )

                row = await conn.fetchrow(
                    """
                    INSERT INTO public.balls (
                        match_id, game_no, seq, innings, over_num, ball_in_over,
                        is_legal, runs, extras, extra_type, is_wicket,
                        wicket_type, batter, bowler, commentary
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15)
                    RETURNING id, match_id, game_no, seq, innings, over_num, ball_in_over,
                              is_legal, runs, extras, extra_type, is_wicket,
                              wicket_type, batter, bowler, commentary, created_at
                    """,
                    match_id,
                    assigned_game_no,
                    assigned_seq,
                    int(innings),
                    int(over_num),
                    int(ball_in_over),
                    bool(is_legal),
                    int(runs),
                    int(extras),
                    extra_type,
                    bool(is_wicket),
                    wicket_type,
                    batter,
                    bowler,
                    commentary,
                )
        return self._row_to_ball(row)

    async def get_balls_since(self, match_id: str, since_seq: int) -> list[Ball]:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT id, match_id, game_no, seq, innings, over_num, ball_in_over,
                       is_legal, runs, extras, extra_type, is_wicket,
                       wicket_type, batter, bowler, commentary, created_at
                FROM public.balls
                WHERE match_id = $1 AND seq > $2
                ORDER BY seq ASC
                """,
                match_id,
                int(since_seq),
            )
        return [self._row_to_ball(r) for r in rows]

    async def get_game_balls(self, match_id: str, game_no: int) -> list[Ball]:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT id, match_id, game_no, seq, innings, over_num, ball_in_over,
                       is_legal, runs, extras, extra_type, is_wicket,
                       wicket_type, batter, bowler, commentary, created_at
                FROM public.balls
                WHERE match_id = $1 AND game_no = $2
                ORDER BY seq ASC
                """,
                match_id,
                int(game_no),
            )
        return [self._row_to_ball(r) for r in rows]

    async def get_all_balls(self, match_id: str) -> list[Ball]:
        return await self.get_balls_since(match_id, 0)

    async def update_ball_commentary(
        self, match_id: str, seq: int, commentary: str
    ) -> None:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE public.balls
                SET commentary = $3
                WHERE match_id = $1 AND seq = $2
                """,
                match_id,
                int(seq),
                commentary,
            )

    async def get_last_seq(self, match_id: str) -> int:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            val = await conn.fetchval(
                """
                SELECT GREATEST(
                    COALESCE((SELECT last_seq FROM public.matches WHERE id = $1), 0),
                    COALESCE((SELECT MAX(seq) FROM public.balls WHERE match_id = $1), 0)
                )
                """,
                match_id,
            )
        return int(val or 0)

    async def reset_match_balls(self, match_id: str) -> None:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    "DELETE FROM public.balls WHERE match_id = $1",
                    match_id,
                )
                await conn.execute(
                    "DELETE FROM public.predictions WHERE match_id = $1",
                    match_id,
                )

    async def create_prediction(
        self,
        match_id: str,
        user_id: str,
        innings: InningsNumber,
        over_num: int,
        bucket: PredictionBucket,
        game_no: int | None = None,
    ) -> PredictionRecord:
        import asyncpg  # type: ignore

        pool = self._require_pool()
        try:
            async with pool.acquire() as conn:
                if game_no is None:
                    val = await conn.fetchval(
                        "SELECT current_game_no FROM public.matches WHERE id = $1",
                        match_id,
                    )
                    target_game = int(val or 1)
                else:
                    target_game = int(game_no)

                row = await conn.fetchrow(
                    """
                    INSERT INTO public.predictions (
                        match_id, game_no, user_id, innings, over_num, bucket
                    )
                    VALUES ($1, $2, $3::uuid, $4, $5, $6)
                    RETURNING id, match_id, game_no, user_id::text AS user_id,
                              innings, over_num, bucket, points, scored,
                              status, void_reason, created_at
                    """,
                    match_id,
                    target_game,
                    user_id,
                    int(innings),
                    int(over_num),
                    bucket,
                )
        except asyncpg.UniqueViolationError as exc:
            raise DuplicatePredictionError(
                "Prediction already exists for this match, game, innings, and over."
            ) from exc

        return self._row_to_prediction(row)

    async def get_unscored_predictions_for_over(
        self,
        match_id: str,
        innings: InningsNumber,
        over_num: int,
        game_no: int | None = None,
    ) -> list[PredictionRecord]:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            if game_no is None:
                val = await conn.fetchval(
                    "SELECT current_game_no FROM public.matches WHERE id = $1",
                    match_id,
                )
                target_game = int(val or 1)
            else:
                target_game = int(game_no)

            rows = await conn.fetch(
                """
                SELECT id, match_id, game_no, user_id::text AS user_id,
                       innings, over_num, bucket, points, scored,
                       status, void_reason, created_at
                FROM public.predictions
                WHERE match_id = $1 AND game_no = $2 AND innings = $3 AND over_num = $4 AND scored = FALSE
                """,
                match_id,
                target_game,
                int(innings),
                int(over_num),
            )
        return [self._row_to_prediction(r) for r in rows]

    async def get_all_unscored_predictions(
        self, match_id: str, game_no: int | None = None
    ) -> list[PredictionRecord]:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            if game_no is None:
                rows = await conn.fetch(
                    """
                    SELECT id, match_id, game_no, user_id::text AS user_id,
                           innings, over_num, bucket, points, scored,
                           status, void_reason, created_at
                    FROM public.predictions
                    WHERE match_id = $1 AND scored = FALSE
                    """,
                    match_id,
                )
            else:
                rows = await conn.fetch(
                    """
                    SELECT id, match_id, game_no, user_id::text AS user_id,
                           innings, over_num, bucket, points, scored,
                           status, void_reason, created_at
                    FROM public.predictions
                    WHERE match_id = $1 AND game_no = $2 AND scored = FALSE
                    """,
                    match_id,
                    int(game_no),
                )
        return [self._row_to_prediction(r) for r in rows]

    async def get_user_predictions(
        self, match_id: str, user_id: str, game_no: int | None = None
    ) -> list[PredictionRecord]:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            if game_no is None:
                val = await conn.fetchval(
                    "SELECT current_game_no FROM public.matches WHERE id = $1",
                    match_id,
                )
                target_game = int(val or 1)
            else:
                target_game = int(game_no)

            rows = await conn.fetch(
                """
                SELECT id, match_id, game_no, user_id::text AS user_id,
                       innings, over_num, bucket, points, scored,
                       status, void_reason, created_at
                FROM public.predictions
                WHERE match_id = $1 AND game_no = $2 AND user_id = $3::uuid
                ORDER BY innings DESC, over_num DESC
                """,
                match_id,
                target_game,
                user_id,
            )
        return [self._row_to_prediction(r) for r in rows]

    async def score_prediction_record(self, prediction_id: int, points: int) -> None:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE public.predictions
                SET points = $2, scored = TRUE, status = 'scored', void_reason = NULL
                WHERE id = $1 AND scored = FALSE
                """,
                int(prediction_id),
                int(points),
            )

    async def void_prediction_record(
        self, prediction_id: int, reason: str = "over_not_played"
    ) -> None:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE public.predictions
                SET points = 0, scored = TRUE, status = 'void', void_reason = $2
                WHERE id = $1 AND scored = FALSE
                """,
                int(prediction_id),
                str(reason),
            )

    async def get_leaderboard(
        self, match_id: str, game_no: int | None = None
    ) -> list[LeaderboardEntry]:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            if game_no is None:
                val = await conn.fetchval(
                    "SELECT current_game_no FROM public.matches WHERE id = $1",
                    match_id,
                )
                target_game = int(val or 1)
            else:
                target_game = int(game_no)

            rows = await conn.fetch(
                """
                SELECT p.user_id::text AS user_id,
                       COALESCE(pr.name, 'Fan') AS user_name,
                       COALESCE(SUM(p.points), 0)::int AS points,
                       COUNT(*)::int AS predictions_scored
                FROM public.predictions p
                LEFT JOIN public.profiles pr ON pr.id = p.user_id
                WHERE p.match_id = $1 AND p.game_no = $2 AND p.scored = TRUE AND p.status <> 'void'
                GROUP BY p.user_id, pr.name
                ORDER BY points DESC, predictions_scored DESC, user_name ASC
                """,
                match_id,
                target_game,
            )
        return [
            LeaderboardEntry(
                rank=idx + 1,
                user_id=str(r["user_id"]),
                user_name=str(r["user_name"]),
                points=int(r["points"]),
                predictions_scored=int(r["predictions_scored"]),
            )
            for idx, r in enumerate(rows)
        ]

    async def get_all_time_leaderboard(self) -> list[LeaderboardEntry]:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT p.user_id::text AS user_id,
                       COALESCE(pr.name, 'Fan') AS user_name,
                       COALESCE(SUM(p.points), 0)::int AS points,
                       COUNT(*)::int AS predictions_scored
                FROM public.predictions p
                LEFT JOIN public.profiles pr ON pr.id = p.user_id
                WHERE p.scored = TRUE AND p.status <> 'void'
                GROUP BY p.user_id, pr.name
                ORDER BY points DESC, predictions_scored DESC, user_name ASC
                """
            )
        return [
            LeaderboardEntry(
                rank=idx + 1,
                user_id=str(r["user_id"]),
                user_name=str(r["user_name"]),
                points=int(r["points"]),
                predictions_scored=int(r["predictions_scored"]),
            )
            for idx, r in enumerate(rows)
        ]

    async def record_visit(self, returning: bool = False) -> None:
        pool = self._require_pool()
        inc_ret = 1 if returning else 0
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO public.daily_visits (visit_date, return_visits, total_visits)
                VALUES (CURRENT_DATE, $1, 1)
                ON CONFLICT (visit_date) DO UPDATE
                    SET return_visits = public.daily_visits.return_visits + $1,
                        total_visits = public.daily_visits.total_visits + 1
                """,
                inc_ret,
            )

    async def get_admin_metrics(self) -> dict[str, Any]:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            pred_row = await conn.fetchrow(
                """
                SELECT COUNT(*)::int AS total_predictions,
                       COUNT(DISTINCT user_id)::int AS unique_predictors
                FROM public.predictions
                """
            )
            today_row = await conn.fetchrow(
                """
                SELECT COALESCE(return_visits, 0)::int AS return_visits_today
                FROM public.daily_visits
                WHERE visit_date = CURRENT_DATE
                """
            )
            total_returns = await conn.fetchval(
                "SELECT COALESCE(SUM(return_visits), 0)::int FROM public.daily_visits"
            )
        total_preds = int(pred_row["total_predictions"]) if pred_row else 0
        unique_fans = int(pred_row["unique_predictors"]) if pred_row else 0
        ppf = round(total_preds / unique_fans, 2) if unique_fans > 0 else 0.0
        return {
            "total_predictions": total_preds,
            "unique_predictors": unique_fans,
            "predictions_per_fan": ppf,
            "return_visits_today": int(today_row["return_visits_today"]) if today_row else 0,
            "return_visits_total": int(total_returns or 0),
        }

    async def get_daily_ai_rpd(self, quota_date: str, tier: str) -> int:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            val = await conn.fetchval(
                """
                SELECT rpd_used
                FROM public.ai_quota_daily
                WHERE quota_date = $1::date AND tier = $2
                """,
                quota_date,
                tier,
            )
        return int(val or 0)

    async def increment_daily_ai_rpd(self, quota_date: str, tier: str) -> int:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            val = await conn.fetchval(
                """
                INSERT INTO public.ai_quota_daily (quota_date, tier, rpd_used)
                VALUES ($1::date, $2, 1)
                ON CONFLICT (quota_date, tier) DO UPDATE
                    SET rpd_used = public.ai_quota_daily.rpd_used + 1
                RETURNING rpd_used
                """,
                quota_date,
                tier,
            )
        return int(val or 0)

    async def add_chat_message(
        self, match_id: str, user_id: str, user_name: str, text: str
    ) -> ChatMessage:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO public.chat_messages (match_id, user_id, user_name, text)
                VALUES ($1, $2::uuid, $3, $4)
                RETURNING id, match_id, user_id::text AS user_id, user_name, text, created_at
                """,
                match_id,
                user_id,
                user_name,
                text,
            )
        return ChatMessage(
            id=int(row["id"]),
            match_id=str(row["match_id"]),
            user_id=str(row["user_id"]),
            user_name=str(row["user_name"]),
            text=str(row["text"]),
            created_at=_to_iso(row["created_at"]) or _utc_now_iso(),
        )

    async def get_recent_chat_messages(
        self, match_id: str, limit: int = 50
    ) -> list[ChatMessage]:
        pool = self._require_pool()
        safe_limit = max(1, min(limit, 200))
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT id, match_id, user_id::text AS user_id, user_name, text, created_at
                FROM (
                    SELECT id, match_id, user_id, user_name, text, created_at
                    FROM public.chat_messages
                    WHERE match_id = $1
                    ORDER BY created_at DESC
                    LIMIT $2
                ) sub
                ORDER BY created_at ASC
                """,
                match_id,
                safe_limit,
            )
        return [
            ChatMessage(
                id=int(r["id"]),
                match_id=str(r["match_id"]),
                user_id=str(r["user_id"]),
                user_name=str(r["user_name"]),
                text=str(r["text"]),
                created_at=_to_iso(r["created_at"]) or _utc_now_iso(),
            )
            for r in rows
        ]

    async def save_innings_summary(
        self,
        match_id: str,
        innings: InningsNumber,
        highlights: dict[str, Any] | list[str],
        game_no: int | None = None,
    ) -> None:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            if game_no is None:
                val = await conn.fetchval(
                    "SELECT current_game_no FROM public.matches WHERE id = $1",
                    match_id,
                )
                target_game = int(val or 1)
            else:
                target_game = int(game_no)

            await conn.execute(
                """
                INSERT INTO public.innings_summaries (match_id, game_no, innings, highlights)
                VALUES ($1, $2, $3, $4::jsonb)
                ON CONFLICT (match_id, game_no, innings) DO UPDATE
                    SET highlights = EXCLUDED.highlights,
                        created_at = NOW()
                """,
                match_id,
                target_game,
                int(innings),
                json.dumps(highlights),
            )

    async def get_innings_summaries(
        self, match_id: str, game_no: int | None = None
    ) -> list[dict[str, Any]]:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            if game_no is None:
                val = await conn.fetchval(
                    "SELECT current_game_no FROM public.matches WHERE id = $1",
                    match_id,
                )
                target_game = int(val or 1)
            else:
                target_game = int(game_no)

            rows = await conn.fetch(
                """
                SELECT match_id, game_no, innings, highlights, created_at
                FROM public.innings_summaries
                WHERE match_id = $1 AND game_no = $2
                ORDER BY innings ASC
                """,
                match_id,
                target_game,
            )
        result = []
        for r in rows:
            hl = r["highlights"]
            if isinstance(hl, str):
                try:
                    hl = json.loads(hl)
                except Exception:
                    pass
            result.append(
                {
                    "match_id": str(r["match_id"]),
                    "game_no": int(r["game_no"]),
                    "innings": int(r["innings"]),
                    "highlights": hl,
                    "created_at": _to_iso(r["created_at"]),
                }
            )
        return result


def create_store(settings: Settings) -> StoreProtocol:
    if settings.should_use_memory_store:
        return MemoryStore(
            admin_email=settings.admin_email,
            admin_password=settings.admin_password,
        )
    return PostgresStore(database_url=settings.database_url)
