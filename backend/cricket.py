"""Deterministic cricket scoreboard, stats engine, scoring & ball simulator."""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any

from shared.contracts import (
    Ball,
    BatterStats,
    BowlerStats,
    ExtraType,
    InningsNumber,
    Match,
    PredictionBucket,
    Scoreboard,
)

BUCKET_ORDER: tuple[PredictionBucket, ...] = ("0-5", "6-10", "11+")

MAX_OVERS_PER_INNINGS = 20
MAX_WICKETS_PER_INNINGS = 10

TEAM_ROSTERS: dict[str, tuple[list[str], list[str]]] = {
    "India": (
        [
            "R. Sharma",
            "S. Gill",
            "V. Kohli",
            "S. Yadav",
            "R. Pant",
            "H. Pandya",
            "R. Jadeja",
            "A. Patel",
            "K. Yadav",
            "J. Bumrah",
            "M. Siraj",
        ],
        [
            "J. Bumrah",
            "M. Siraj",
            "H. Pandya",
            "A. Patel",
            "K. Yadav",
            "R. Jadeja",
        ],
    ),
    "Australia": (
        [
            "T. Head",
            "D. Warner",
            "M. Marsh",
            "G. Maxwell",
            "M. Stoinis",
            "T. David",
            "M. Wade",
            "P. Cummins",
            "M. Starc",
            "A. Zampa",
            "J. Hazlewood",
        ],
        [
            "M. Starc",
            "P. Cummins",
            "J. Hazlewood",
            "A. Zampa",
            "G. Maxwell",
            "M. Stoinis",
        ],
    ),
}

DEFAULT_BATTERS = [f"Batter {i}" for i in range(1, 12)]
DEFAULT_BOWLERS = [f"Bowler {i}" for i in range(1, 7)]

WICKET_TYPES = ["caught", "bowled", "lbw", "caught behind", "run out"]


def _get_roster(team: str) -> tuple[list[str], list[str]]:
    if team in TEAM_ROSTERS:
        return TEAM_ROSTERS[team]
    return DEFAULT_BATTERS, DEFAULT_BOWLERS


def format_overs(legal_balls: int) -> str:
    """Format legal ball count into standard cricket overs notation (e.g. 27 -> '4.3')."""
    if legal_balls < 0:
        legal_balls = 0
    return f"{legal_balls // 6}.{legal_balls % 6}"


def compute_run_rate(runs: int, legal_balls: int) -> float:
    """Compute exact run rate = runs / (legal_balls / 6), rounded to 2 decimals."""
    if legal_balls <= 0:
        return 0.0
    return round(runs / (legal_balls / 6.0), 2)


def bucket_for_runs(total_runs: int) -> PredictionBucket:
    if total_runs <= 5:
        return "0-5"
    if total_runs <= 10:
        return "6-10"
    return "11+"


def score_prediction(predicted: PredictionBucket, actual_runs: int) -> int:
    """Score a prediction: 10 exact bucket, 3 adjacent bucket, 0 opposite."""
    actual = bucket_for_runs(actual_runs)
    if predicted == actual:
        return 10
    p_idx = BUCKET_ORDER.index(predicted)
    a_idx = BUCKET_ORDER.index(actual)
    if abs(p_idx - a_idx) == 1:
        return 3
    return 0


def format_ball_chip(ball: Ball) -> str:
    if ball.is_wicket:
        return "W"
    if ball.extra_type == "wide":
        return f"{ball.extras}wd" if ball.extras > 1 else "wd"
    if ball.extra_type == "noball":
        total = ball.runs + ball.extras
        return f"{total}nb" if total > 1 else "nb"
    if ball.extra_type in ("bye", "legbye"):
        suffix = "b" if ball.extra_type == "bye" else "lb"
        return f"{ball.extras}{suffix}"
    return str(ball.runs)


def _runs_crossed(ball: Ball) -> int:
    """Runs on which batters cross ends (determines strike rotation)."""
    if ball.extra_type in ("wide", "noball"):
        return ball.runs + max(0, ball.extras - 1)
    if ball.extra_type in ("bye", "legbye"):
        return ball.runs + ball.extras
    return ball.runs


def _compute_innings_totals(balls: list[Ball]) -> tuple[int, int, int]:
    """Return (total_runs, wickets, legal_balls) for a list of balls in one innings."""
    runs = 0
    wickets = 0
    legal_balls = 0
    for b in balls:
        runs += b.runs + b.extras
        if b.is_wicket:
            wickets += 1
        if b.is_legal:
            legal_balls += 1
    return runs, min(wickets, MAX_WICKETS_PER_INNINGS), legal_balls


def compute_scoreboard(
    match: Match,
    balls: list[Ball],
    last_seq_override: int | None = None,
) -> Scoreboard:
    """Compute exact scoreboard strictly from the current game's balls."""
    target_game_no = match.current_game_no
    game_balls = [b for b in balls if b.game_no == target_game_no]

    innings_1_balls = [b for b in game_balls if b.innings == 1]
    innings_2_balls = [b for b in game_balls if b.innings == 2]

    current_innings: InningsNumber = match.current_innings
    if game_balls:
        current_innings = game_balls[-1].innings

    batting_team = match.team_a if current_innings == 1 else match.team_b
    bowling_team = match.team_b if current_innings == 1 else match.team_a

    active_balls = innings_1_balls if current_innings == 1 else innings_2_balls
    runs, wickets, legal_balls = _compute_innings_totals(active_balls)
    overs_str = format_overs(legal_balls)
    run_rate = compute_run_rate(runs, legal_balls)

    target: int | None = None
    required_run_rate: float | None = None
    status = match.status
    result: str | None = None
    if current_innings == 2 and innings_1_balls:
        inn1_runs, _, _ = _compute_innings_totals(innings_1_balls)
        target = inn1_runs + 1
        remaining_balls = max(0, (MAX_OVERS_PER_INNINGS * 6) - legal_balls)
        runs_needed = max(0, target - runs)
        if remaining_balls > 0:
            required_run_rate = round(runs_needed / (remaining_balls / 6.0), 2)
        else:
            required_run_rate = 0.0

        # Determine match completion and result
        if runs >= target:
            status = "completed"
            wkts_left = max(0, MAX_WICKETS_PER_INNINGS - wickets)
            unit = "wicket" if wkts_left == 1 else "wickets"
            result = f"{batting_team} won by {wkts_left} {unit}"
        elif wickets >= MAX_WICKETS_PER_INNINGS or legal_balls >= MAX_OVERS_PER_INNINGS * 6:
            status = "completed"
            if runs == inn1_runs:
                result = "Match tied"
            else:
                margin = inn1_runs - runs
                unit = "run" if margin == 1 else "runs"
                result = f"{bowling_team} won by {margin} {unit}"

    roster_batters = _get_roster(batting_team)[0]
    roster_set = set(roster_batters)
    use_roster = bool(active_balls) and all(b.batter in roster_set for b in active_balls)

    # Batter stats (order of appearance, keep active batters at the crease)
    batter_map: dict[str, BatterStats] = {}
    out_batters: set[str] = set()
    used_names: set[str] = set()
    striker: str | None = roster_batters[0] if use_roster else None
    non_striker: str | None = roster_batters[1] if use_roster else None
    if use_roster:
        used_names.add(roster_batters[0])
        used_names.add(roster_batters[1])

    def _next_roster_batter() -> str | None:
        if not use_roster:
            return None
        for name in roster_batters:
            if name not in used_names and name not in out_batters:
                return name
        return None

    sim_runs = 0
    sim_wickets = 0
    sim_legal_balls = 0
    for b in active_balls:
        if b.batter not in batter_map:
            batter_map[b.batter] = BatterStats(name=b.batter)
        st = batter_map[b.batter]
        st.runs += b.runs
        if b.extra_type != "wide":
            st.balls += 1
        if b.runs == 4:
            st.fours += 1
        elif b.runs == 6:
            st.sixes += 1

        # Keep crease state aligned with who actually faced this delivery
        if striker is None:
            striker = b.batter
        elif b.batter == non_striker:
            striker, non_striker = non_striker, striker
        elif b.batter != striker:
            striker = b.batter
        used_names.add(b.batter)

        sim_runs += b.runs + b.extras
        if b.is_legal:
            sim_legal_balls += 1

        if b.is_wicket:
            out_batters.add(b.batter)
            sim_wickets = min(MAX_WICKETS_PER_INNINGS, sim_wickets + 1)
            striker = None
            target_reached = (
                current_innings == 2
                and target is not None
                and sim_runs >= target
            )
            if (
                sim_wickets < MAX_WICKETS_PER_INNINGS
                and sim_legal_balls < MAX_OVERS_PER_INNINGS * 6
                and not target_reached
            ):
                incoming = _next_roster_batter()
                if incoming is not None:
                    striker = incoming
                    used_names.add(incoming)
        elif _runs_crossed(b) % 2 == 1:
            striker, non_striker = non_striker, striker

        if b.is_legal and sim_legal_balls % 6 == 0:
            striker, non_striker = non_striker, striker

    innings_ended = (
        wickets >= MAX_WICKETS_PER_INNINGS
        or legal_balls >= MAX_OVERS_PER_INNINGS * 6
        or (current_innings == 2 and target is not None and runs >= target)
    )

    batters: list[BatterStats] = []
    if active_balls:
        # Preserve appearance order for batters who have faced; append incoming batter with 0(0)
        active_set = {
            name
            for name in (striker, non_striker)
            if name is not None and name not in out_batters
        }
        for name, st in batter_map.items():
            if name in active_set:
                st.on_strike = (not innings_ended) and (name == striker)
                batters.append(st)
        for name in (striker, non_striker):
            if name is not None and name not in out_batters and name not in batter_map:
                batters.append(
                    BatterStats(
                        name=name,
                        on_strike=(not innings_ended) and (name == striker),
                    )
                )
        if not batters:
            not_out_batters = [st for name, st in batter_map.items() if name not in out_batters]
            batters = not_out_batters[-2:] if not_out_batters else list(batter_map.values())[-2:]
            for st in batters:
                st.on_strike = False

    # Current bowler stats
    bowler_stats: BowlerStats | None = None
    if active_balls:
        current_bowler = active_balls[-1].bowler
        b_legal = 0
        b_runs = 0
        b_wkts = 0
        for b in active_balls:
            if b.bowler != current_bowler:
                continue
            if b.is_legal:
                b_legal += 1
            if b.extra_type not in ("bye", "legbye", "penalty"):
                b_runs += b.runs + b.extras
            if b.is_wicket and b.wicket_type != "run out":
                b_wkts += 1
        bowler_stats = BowlerStats(
            name=current_bowler,
            overs=format_overs(b_legal),
            runs=b_runs,
            wickets=b_wkts,
        )

    last_seq = max(
        max((b.seq for b in game_balls), default=0),
        last_seq_override or 0,
    )

    # Server-authoritative prediction open/lock state:
    # Locks on the FIRST delivery of an over (including wide/no-ball).
    # Closes after the last over (MAX_OVERS_PER_INNINGS - 1) of an innings has started.
    predictions_open = True
    open_prediction_innings: InningsNumber | None = current_innings
    open_prediction_over: int | None = 0

    if status == "completed":
        predictions_open = False
        open_prediction_innings = None
        open_prediction_over = None
    elif current_innings == 2 and (
        wickets >= MAX_WICKETS_PER_INNINGS
        or legal_balls >= MAX_OVERS_PER_INNINGS * 6
    ):
        predictions_open = False
        open_prediction_innings = None
        open_prediction_over = None
    elif current_innings == 1 and (
        wickets >= MAX_WICKETS_PER_INNINGS
        or legal_balls >= MAX_OVERS_PER_INNINGS * 6
    ):
        open_prediction_innings = 2
        open_prediction_over = 0
    elif not active_balls:
        open_prediction_innings = current_innings
        open_prediction_over = 0
    else:
        max_over_started = max(b.over_num for b in active_balls)
        next_over = max_over_started + 1
        if next_over < MAX_OVERS_PER_INNINGS:
            open_prediction_innings = current_innings
            open_prediction_over = next_over
        elif current_innings == 1:
            # No more overs in innings 1 -> open innings 2 over 0
            open_prediction_innings = 2
            open_prediction_over = 0
        else:
            predictions_open = False
            open_prediction_innings = None
            open_prediction_over = None

    return Scoreboard(
        match_id=match.id,
        game_no=target_game_no,
        team_a=match.team_a,
        team_b=match.team_b,
        batting_team=batting_team,
        bowling_team=bowling_team,
        innings=current_innings,
        runs=runs,
        wickets=wickets,
        overs=overs_str,
        legal_balls=legal_balls,
        run_rate=run_rate,
        target=target,
        required_run_rate=required_run_rate,
        status=status,
        result=result,
        predictions_open=predictions_open,
        open_prediction_innings=open_prediction_innings,
        open_prediction_over=open_prediction_over,
        last_seq=last_seq,
        batters=batters,
        bowler=bowler_stats,
    )


def _build_innings_stats(
    match: Match,
    game_balls: list[Ball],
    target_innings: InningsNumber,
) -> dict[str, Any]:
    """Compute complete stats for one innings of the current game."""
    inn_balls = [b for b in game_balls if b.innings == target_innings]
    total_runs, total_wickets, legal_balls = _compute_innings_totals(inn_balls)
    fours = sum(1 for b in inn_balls if b.runs == 4)
    sixes = sum(1 for b in inn_balls if b.runs == 6)

    extras_breakdown: dict[str, int] = {
        "wide": 0,
        "noball": 0,
        "bye": 0,
        "legbye": 0,
        "penalty": 0,
        "total": 0,
    }
    for b in inn_balls:
        if b.extras > 0:
            extras_breakdown["total"] += b.extras
            if b.extra_type in extras_breakdown:
                extras_breakdown[b.extra_type] += b.extras

    batter_totals: dict[str, dict[str, Any]] = {}
    bowler_totals: dict[str, dict[str, Any]] = {}
    over_totals: dict[int, int] = {}
    over_wickets: dict[int, int] = {}

    for b in inn_balls:
        bt = batter_totals.setdefault(
            b.batter,
            {"name": b.batter, "runs": 0, "balls": 0, "fours": 0, "sixes": 0, "out": False},
        )
        bt["runs"] += b.runs
        if b.extra_type != "wide":
            bt["balls"] += 1
        if b.runs == 4:
            bt["fours"] += 1
        elif b.runs == 6:
            bt["sixes"] += 1
        if b.is_wicket:
            bt["out"] = True

        bw = bowler_totals.setdefault(
            b.bowler,
            {"name": b.bowler, "legal_balls": 0, "runs": 0, "wickets": 0},
        )
        if b.is_legal:
            bw["legal_balls"] += 1
        if b.extra_type not in ("bye", "legbye", "penalty"):
            bw["runs"] += b.runs + b.extras
        if b.is_wicket and b.wicket_type != "run out":
            bw["wickets"] += 1

        over_totals[b.over_num] = over_totals.get(b.over_num, 0) + b.runs + b.extras
        if b.is_wicket:
            over_wickets[b.over_num] = over_wickets.get(b.over_num, 0) + 1

    all_batters = sorted(
        batter_totals.values(),
        key=lambda x: (-x["runs"], x["balls"], x["name"]),
    )
    for bt in all_batters:
        bt["strike_rate"] = round((bt["runs"] / bt["balls"]) * 100, 1) if bt["balls"] > 0 else 0.0

    all_bowlers = sorted(
        bowler_totals.values(),
        key=lambda x: (-x["wickets"], x["runs"], x["name"]),
    )
    for bw in all_bowlers:
        bw["overs"] = format_overs(bw["legal_balls"])
        bw["economy"] = compute_run_rate(bw["runs"], bw["legal_balls"])

    last_six_balls = [format_ball_chip(b) for b in inn_balls[-6:]]

    over_summary = [
        {"over": ov, "runs": over_totals[ov], "wickets": over_wickets.get(ov, 0)}
        for ov in sorted(over_totals.keys())
    ]

    batting_team = match.team_a if target_innings == 1 else match.team_b
    bowling_team = match.team_b if target_innings == 1 else match.team_a

    return {
        "innings": target_innings,
        "batting_team": batting_team,
        "bowling_team": bowling_team,
        "runs": total_runs,
        "wickets": total_wickets,
        "overs": format_overs(legal_balls),
        "legal_balls": legal_balls,
        "run_rate": compute_run_rate(total_runs, legal_balls),
        "fours": fours,
        "sixes": sixes,
        "boundaries": fours + sixes,
        "extras": extras_breakdown,
        "last_six_balls": last_six_balls,
        "top_batters": [dict(bt) for bt in all_batters[:5]],
        "top_bowlers": [dict(bw) for bw in all_bowlers[:5]],
        "all_batters": all_batters,
        "all_bowlers": all_bowlers,
        "over_summary": over_summary,
        "total_balls_recorded": len(inn_balls),
    }


def compute_match_stats(
    match: Match,
    balls: list[Ball],
    innings: InningsNumber | None = None,
) -> dict[str, Any]:
    """Build deterministic verified JSON stats snapshot for grounded AI Q&A & summaries."""
    game_balls = [b for b in balls if b.game_no == match.current_game_no]
    scoreboard = compute_scoreboard(match, game_balls)
    target_innings = innings or scoreboard.innings
    active_stats = _build_innings_stats(match, game_balls, target_innings)
    is_current_innings = target_innings == scoreboard.innings

    target = scoreboard.target if target_innings == 2 else None
    runs_needed = max(0, target - active_stats["runs"]) if target is not None else None

    result: dict[str, Any] = {
        "match_id": match.id,
        "game_no": match.current_game_no,
        "team_a": match.team_a,
        "team_b": match.team_b,
        "status": scoreboard.status,
        "result": scoreboard.result,
        **active_stats,
        "target": target,
        "runs_needed": runs_needed,
        "required_run_rate": scoreboard.required_run_rate if target_innings == 2 else None,
        "current_batters": [b.model_dump() for b in scoreboard.batters] if is_current_innings else [],
        "current_bowler": (
            scoreboard.bowler.model_dump()
            if (scoreboard.bowler and is_current_innings)
            else None
        ),
    }

    if innings is None:
        innings_stats: dict[str, dict[str, Any]] = {}
        inn1 = active_stats if target_innings == 1 else _build_innings_stats(match, game_balls, 1)
        innings_stats["1"] = inn1
        has_inn2 = scoreboard.innings == 2 or any(b.innings == 2 for b in game_balls)
        if has_inn2:
            inn2 = active_stats if target_innings == 2 else _build_innings_stats(match, game_balls, 2)
            innings_stats["2"] = inn2
        result["innings_stats"] = innings_stats

    return result


@dataclass
class GeneratedDelivery:
    innings: InningsNumber
    over_num: int
    ball_in_over: int
    is_legal: bool
    runs: int
    extras: int
    extra_type: ExtraType | None
    is_wicket: bool
    wicket_type: str | None
    batter: str
    bowler: str
    over_completed: bool
    innings_completed: bool
    match_reset_needed: bool


@dataclass
class MatchSimCursor:
    """In-memory cursor derived from persisted balls so restarts remain consistent."""

    innings: InningsNumber = 1
    legal_balls_in_innings: int = 0
    wickets_in_innings: int = 0
    runs_in_innings: int = 0
    target: int | None = None
    striker_idx: int = 0
    non_striker_idx: int = 1
    next_batter_idx: int = 2
    rng: random.Random = field(default_factory=random.Random)

    def _is_target_reached(self) -> bool:
        return (
            self.innings == 2
            and self.target is not None
            and self.runs_in_innings >= self.target
        )

    @classmethod
    def from_balls(cls, balls: list[Ball]) -> "MatchSimCursor":
        cursor = cls()
        if not balls:
            return cursor
        game_balls = [b for b in balls if b.game_no == balls[-1].game_no]
        last_innings = game_balls[-1].innings
        cursor.innings = last_innings
        inn1_balls = [b for b in game_balls if b.innings == 1]
        if last_innings == 2 and inn1_balls:
            inn1_runs, _, _ = _compute_innings_totals(inn1_balls)
            cursor.target = inn1_runs + 1
        inn_balls = [b for b in game_balls if b.innings == last_innings]
        cursor.legal_balls_in_innings = 0
        cursor.wickets_in_innings = 0
        cursor.runs_in_innings = 0
        cursor.striker_idx = 0
        cursor.non_striker_idx = 1
        cursor.next_batter_idx = 2

        for b in inn_balls:
            cursor.runs_in_innings += b.runs + b.extras
            if b.is_legal:
                cursor.legal_balls_in_innings += 1
            if b.is_wicket:
                cursor.wickets_in_innings = min(
                    MAX_WICKETS_PER_INNINGS, cursor.wickets_in_innings + 1
                )
                if cursor.next_batter_idx < 11:
                    cursor.striker_idx = cursor.next_batter_idx
                    cursor.next_batter_idx += 1
            elif _runs_crossed(b) % 2 == 1:
                cursor.striker_idx, cursor.non_striker_idx = (
                    cursor.non_striker_idx,
                    cursor.striker_idx,
                )

            if b.is_legal and cursor.legal_balls_in_innings % 6 == 0:
                cursor.striker_idx, cursor.non_striker_idx = (
                    cursor.non_striker_idx,
                    cursor.striker_idx,
                )
        return cursor

    def generate_next(
        self,
        match: Match,
        forced_outcome: str | None = None,
    ) -> GeneratedDelivery:
        # Advance innings or signal reset if previous innings already ended
        match_reset_needed = False
        if (
            self.legal_balls_in_innings >= MAX_OVERS_PER_INNINGS * 6
            or self.wickets_in_innings >= MAX_WICKETS_PER_INNINGS
            or self._is_target_reached()
        ):
            if self.innings == 1:
                self.innings = 2
                self.target = self.runs_in_innings + 1
                self.runs_in_innings = 0
                self.legal_balls_in_innings = 0
                self.wickets_in_innings = 0
                self.striker_idx = 0
                self.non_striker_idx = 1
                self.next_batter_idx = 2
            else:
                self.innings = 1
                self.target = None
                self.runs_in_innings = 0
                self.legal_balls_in_innings = 0
                self.wickets_in_innings = 0
                self.striker_idx = 0
                self.non_striker_idx = 1
                self.next_batter_idx = 2
                match_reset_needed = True

        batting_team = match.team_a if self.innings == 1 else match.team_b
        bowling_team = match.team_b if self.innings == 1 else match.team_a
        batters, bowlers = _get_roster(batting_team)[0], _get_roster(bowling_team)[1]

        over_num = self.legal_balls_in_innings // 6
        ball_in_over_before = self.legal_balls_in_innings % 6
        batter = batters[self.striker_idx % len(batters)]
        bowler = bowlers[over_num % len(bowlers)]

        runs = 0
        extras = 0
        extra_type: ExtraType | None = None
        is_legal = True
        is_wicket = False
        wicket_type: str | None = None

        outcome = forced_outcome.strip().upper() if forced_outcome else None
        if outcome == "W":
            is_wicket = True
            wicket_type = self.rng.choice(WICKET_TYPES)
        elif outcome in ("0", "1", "2", "3", "4", "6"):
            runs = int(outcome)
        else:
            roll = self.rng.random()
            if roll < 0.055:
                # Wide
                is_legal = False
                extra_type = "wide"
                extras = 1
            elif roll < 0.075:
                # No-ball
                is_legal = False
                extra_type = "noball"
                extras = 1
                runs = self.rng.choices([0, 1, 4], weights=[0.5, 0.3, 0.2])[0]
            elif roll < 0.125:
                # Wicket
                is_wicket = True
                wicket_type = self.rng.choice(WICKET_TYPES)
            elif roll < 0.38:
                runs = 0
            elif roll < 0.66:
                runs = 1
            elif roll < 0.78:
                runs = 2
            elif roll < 0.80:
                runs = 3
            elif roll < 0.92:
                runs = 4
            else:
                runs = 6

        ball_in_over = ball_in_over_before + (1 if is_legal else 0)
        if is_legal:
            self.legal_balls_in_innings += 1
        self.runs_in_innings += runs + extras

        if is_wicket:
            self.wickets_in_innings += 1
            if self.next_batter_idx < len(batters):
                self.striker_idx = self.next_batter_idx
                self.next_batter_idx += 1
        elif runs % 2 == 1:
            self.striker_idx, self.non_striker_idx = self.non_striker_idx, self.striker_idx

        over_completed = is_legal and (self.legal_balls_in_innings % 6 == 0)
        if over_completed:
            self.striker_idx, self.non_striker_idx = self.non_striker_idx, self.striker_idx

        innings_completed = (
            self.legal_balls_in_innings >= MAX_OVERS_PER_INNINGS * 6
            or self.wickets_in_innings >= MAX_WICKETS_PER_INNINGS
            or self._is_target_reached()
        )

        return GeneratedDelivery(
            innings=self.innings,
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
            over_completed=over_completed,
            innings_completed=innings_completed,
            match_reset_needed=match_reset_needed,
        )
