"""Tests for T04: Striker mark on scoreboard and new batter visibility before first ball."""

from __future__ import annotations

import asyncio
import random

from typing import Any

import pytest

from backend.config import Settings
from backend.cricket import (
    MAX_OVERS_PER_INNINGS,
    MAX_WICKETS_PER_INNINGS,
    MatchSimCursor,
    compute_match_stats,
    compute_scoreboard,
)
from backend.main import create_app
from shared.contracts import Ball, Match


def _make_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "storage_mode": "memory",
        "use_memory_store": True,
        "redis_url": "redis://127.0.0.1:6399/0",
        "gemini_api_key": "",
        "simulator_auto_start": False,
        "simulator_interval_seconds": 0.25,
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def _make_match(status: str = "live", current_innings: int = 1) -> Match:
    return Match(
        id="demo",
        team_a="India",
        team_b="Australia",
        status=status,  # type: ignore[arg-type]
        current_innings=current_innings,  # type: ignore[arg-type]
        current_game_no=1,
    )


def _ball(
    seq: int,
    *,
    innings: int = 1,
    over_num: int = 0,
    ball_in_over: int = 1,
    is_legal: bool = True,
    runs: int = 0,
    extras: int = 0,
    extra_type: str | None = None,
    is_wicket: bool = False,
    wicket_type: str | None = None,
    batter: str = "R. Sharma",
    bowler: str = "M. Starc",
) -> Ball:
    return Ball(
        match_id="demo",
        game_no=1,
        seq=seq,
        innings=innings,  # type: ignore[arg-type]
        over_num=over_num,
        ball_in_over=ball_in_over,
        is_legal=is_legal,
        runs=runs,
        extras=extras,
        extra_type=extra_type,  # type: ignore[arg-type]
        is_wicket=is_wicket,
        wicket_type=wicket_type,
        batter=batter,
        bowler=bowler,
    )


def _batter_map(sb):
    return {b.name: b for b in sb.batters}


@pytest.mark.parametrize("runs", [1, 3])
def test_t04_odd_runs_rotate_strike_and_show_unbatted_partner(runs: int):
    match = _make_match()
    balls = [_ball(1, runs=runs, batter="R. Sharma")]
    sb = compute_scoreboard(match, balls)
    by_name = _batter_map(sb)

    assert set(by_name.keys()) == {"R. Sharma", "S. Gill"}
    assert by_name["R. Sharma"].runs == runs
    assert by_name["R. Sharma"].balls == 1
    assert by_name["R. Sharma"].on_strike is False
    assert by_name["S. Gill"].runs == 0
    assert by_name["S. Gill"].balls == 0
    assert by_name["S. Gill"].on_strike is True


@pytest.mark.parametrize("runs", [0, 2, 4, 6])
def test_t04_even_runs_keep_strike_and_show_partner(runs: int):
    match = _make_match()
    balls = [_ball(1, runs=runs, batter="R. Sharma")]
    sb = compute_scoreboard(match, balls)
    by_name = _batter_map(sb)

    assert set(by_name.keys()) == {"R. Sharma", "S. Gill"}
    assert by_name["R. Sharma"].runs == runs
    assert by_name["R. Sharma"].balls == 1
    assert by_name["R. Sharma"].on_strike is True
    assert by_name["S. Gill"].runs == 0
    assert by_name["S. Gill"].balls == 0
    assert by_name["S. Gill"].on_strike is False


@pytest.mark.parametrize("last_runs", [0, 2, 4, 6])
def test_t04_over_end_with_even_run_swaps_strike(last_runs: int):
    match = _make_match()
    balls = [
        _ball(i, over_num=0, ball_in_over=i, runs=0, batter="R. Sharma")
        for i in range(1, 6)
    ]
    balls.append(
        _ball(6, over_num=0, ball_in_over=6, runs=last_runs, batter="R. Sharma")
    )
    sb = compute_scoreboard(match, balls)
    by_name = _batter_map(sb)

    assert set(by_name.keys()) == {"R. Sharma", "S. Gill"}
    assert by_name["R. Sharma"].runs == last_runs
    assert by_name["R. Sharma"].balls == 6
    assert by_name["R. Sharma"].on_strike is False
    assert by_name["S. Gill"].runs == 0
    assert by_name["S. Gill"].balls == 0
    assert by_name["S. Gill"].on_strike is True


@pytest.mark.parametrize("last_runs", [1, 3])
def test_t04_over_end_with_odd_run_keeps_batter_on_strike(last_runs: int):
    match = _make_match()
    balls = [
        _ball(i, over_num=0, ball_in_over=i, runs=0, batter="R. Sharma")
        for i in range(1, 6)
    ]
    balls.append(
        _ball(6, over_num=0, ball_in_over=6, runs=last_runs, batter="R. Sharma")
    )
    sb = compute_scoreboard(match, balls)
    by_name = _batter_map(sb)

    assert set(by_name.keys()) == {"R. Sharma", "S. Gill"}
    assert by_name["R. Sharma"].runs == last_runs
    assert by_name["R. Sharma"].balls == 6
    assert by_name["R. Sharma"].on_strike is True
    assert by_name["S. Gill"].runs == 0
    assert by_name["S. Gill"].balls == 0
    assert by_name["S. Gill"].on_strike is False


def test_t04_over_end_last_ball_wicket_shows_new_batter_and_swaps_strike():
    match = _make_match()
    balls = [
        _ball(i, over_num=0, ball_in_over=i, runs=0, batter="R. Sharma")
        for i in range(1, 6)
    ]
    balls.append(
        _ball(
            6,
            over_num=0,
            ball_in_over=6,
            runs=0,
            is_wicket=True,
            wicket_type="caught",
            batter="R. Sharma",
        )
    )
    sb = compute_scoreboard(match, balls)
    by_name = _batter_map(sb)

    # New batter V. Kohli enters at striker's end, then over ends so S. Gill faces next over
    assert set(by_name.keys()) == {"S. Gill", "V. Kohli"}
    assert by_name["S. Gill"].on_strike is True
    assert by_name["S. Gill"].runs == 0
    assert by_name["S. Gill"].balls == 0
    assert by_name["V. Kohli"].on_strike is False
    assert by_name["V. Kohli"].runs == 0
    assert by_name["V. Kohli"].balls == 0

    cursor = MatchSimCursor.from_balls(balls)
    next_delivery = cursor.generate_next(match, forced_outcome="0")
    assert next_delivery.batter == "S. Gill"


def test_t04_mid_over_wicket_on_ball_1_shows_new_batter_on_strike():
    match = _make_match()
    balls = [
        _ball(
            1,
            runs=0,
            is_wicket=True,
            wicket_type="bowled",
            batter="R. Sharma",
        )
    ]
    sb = compute_scoreboard(match, balls)
    by_name = _batter_map(sb)

    assert set(by_name.keys()) == {"V. Kohli", "S. Gill"}
    assert by_name["V. Kohli"].runs == 0
    assert by_name["V. Kohli"].balls == 0
    assert by_name["V. Kohli"].on_strike is True
    assert by_name["S. Gill"].runs == 0
    assert by_name["S. Gill"].balls == 0
    assert by_name["S. Gill"].on_strike is False


def test_t04_mid_over_wicket_after_odd_run_puts_new_batter_on_strike():
    match = _make_match()
    balls = [
        _ball(1, ball_in_over=1, runs=1, batter="R. Sharma"),
        _ball(2, ball_in_over=2, runs=2, batter="S. Gill"),
        _ball(
            3,
            ball_in_over=3,
            runs=0,
            is_wicket=True,
            wicket_type="lbw",
            batter="S. Gill",
        ),
    ]
    sb = compute_scoreboard(match, balls)
    by_name = _batter_map(sb)

    assert set(by_name.keys()) == {"R. Sharma", "V. Kohli"}
    assert by_name["R. Sharma"].runs == 1
    assert by_name["R. Sharma"].balls == 1
    assert by_name["R. Sharma"].on_strike is False
    assert by_name["V. Kohli"].runs == 0
    assert by_name["V. Kohli"].balls == 0
    assert by_name["V. Kohli"].on_strike is True

    # Also verify compute_match_stats surfaces the new batter before first ball
    stats = compute_match_stats(match, balls)
    stat_batters = {b["name"]: b for b in stats["current_batters"]}
    assert stat_batters["V. Kohli"]["on_strike"] is True
    assert stat_batters["V. Kohli"]["balls"] == 0


def test_t04_extras_and_non_legal_balls_at_over_boundary():
    match = _make_match()
    five_dots = [
        _ball(i, over_num=0, ball_in_over=i, runs=0, batter="R. Sharma")
        for i in range(1, 6)
    ]

    # Wide on 6th delivery attempt does NOT end over or rotate strike
    with_wide = [
        *five_dots,
        _ball(
            6,
            over_num=0,
            ball_in_over=5,
            is_legal=False,
            runs=0,
            extras=1,
            extra_type="wide",
            batter="R. Sharma",
        ),
    ]
    sb_wide = compute_scoreboard(match, with_wide)
    assert _batter_map(sb_wide)["R. Sharma"].on_strike is True
    assert _batter_map(sb_wide)["R. Sharma"].balls == 5

    # No-ball with 1 run off bat swaps strike but does NOT end over
    with_nb1 = [
        *five_dots,
        _ball(
            6,
            over_num=0,
            ball_in_over=5,
            is_legal=False,
            runs=1,
            extras=1,
            extra_type="noball",
            batter="R. Sharma",
        ),
    ]
    sb_nb1 = compute_scoreboard(match, with_nb1)
    assert _batter_map(sb_nb1)["S. Gill"].on_strike is True
    assert _batter_map(sb_nb1)["R. Sharma"].on_strike is False

    # Wide with 2 total extras (1 run crossed) swaps strike
    with_2wd = [
        _ball(
            1,
            over_num=0,
            ball_in_over=0,
            is_legal=False,
            runs=0,
            extras=2,
            extra_type="wide",
            batter="R. Sharma",
        )
    ]
    sb_2wd = compute_scoreboard(match, with_2wd)
    assert _batter_map(sb_2wd)["S. Gill"].on_strike is True
    cursor_2wd = MatchSimCursor.from_balls(with_2wd)
    assert cursor_2wd.striker_idx == 1

    # Odd legbye swaps strike; even bye keeps strike
    with_1lb = [
        _ball(
            1,
            over_num=0,
            ball_in_over=1,
            runs=0,
            extras=1,
            extra_type="legbye",
            batter="R. Sharma",
        )
    ]
    assert _batter_map(compute_scoreboard(match, with_1lb))["S. Gill"].on_strike is True
    assert MatchSimCursor.from_balls(with_1lb).striker_idx == 1

    with_2b = [
        _ball(
            1,
            over_num=0,
            ball_in_over=1,
            runs=0,
            extras=2,
            extra_type="bye",
            batter="R. Sharma",
        )
    ]
    assert _batter_map(compute_scoreboard(match, with_2b))["R. Sharma"].on_strike is True
    assert MatchSimCursor.from_balls(with_2b).striker_idx == 0


def test_t04_innings_2_uses_team_b_roster_and_clears_strike_on_chase_win():
    match = _make_match()
    inn1 = [_ball(1, innings=1, over_num=0, ball_in_over=1, runs=6, batter="R. Sharma")]
    inn2_single = [
        _ball(
            2,
            innings=2,
            over_num=0,
            ball_in_over=1,
            runs=1,
            batter="T. Head",
            bowler="J. Bumrah",
        )
    ]
    sb_mid = compute_scoreboard(match, [*inn1, *inn2_single])
    by_name = _batter_map(sb_mid)
    assert set(by_name.keys()) == {"T. Head", "D. Warner"}
    assert by_name["D. Warner"].on_strike is True
    assert by_name["T. Head"].on_strike is False

    # Chase ends on next ball (target = 7, 1 + 6 = 7) -> no next ball, on_strike False
    inn2_win = _ball(
        3,
        innings=2,
        over_num=0,
        ball_in_over=2,
        runs=6,
        batter="D. Warner",
        bowler="J. Bumrah",
    )
    sb_win = compute_scoreboard(match, [*inn1, *inn2_single, inn2_win])
    assert sb_win.status == "completed"
    assert all(b.on_strike is False for b in sb_win.batters)


def test_t04_all_out_and_overs_end_have_no_phantom_batter_or_striker():
    match = _make_match()
    india_batters = [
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
    ]
    # 10 consecutive wickets: R. Sharma, V. Kohli, ..., M. Siraj out; S. Gill remains not out
    all_out_balls = [
        _ball(
            1,
            over_num=0,
            ball_in_over=1,
            runs=0,
            is_wicket=True,
            wicket_type="bowled",
            batter=india_batters[0],
        )
    ]
    for i in range(1, MAX_WICKETS_PER_INNINGS):
        all_out_balls.append(
            _ball(
                i + 1,
                over_num=i // 6,
                ball_in_over=(i % 6) + 1,
                runs=0,
                is_wicket=True,
                wicket_type="bowled",
                batter=india_batters[i + 1],
            )
        )
    sb_all_out = compute_scoreboard(match, all_out_balls)
    assert sb_all_out.wickets == MAX_WICKETS_PER_INNINGS
    assert [b.name for b in sb_all_out.batters] == ["S. Gill"]
    assert sb_all_out.batters[0].on_strike is False

    # 120 legal dots ending on a wicket on 19.6 -> innings over, no batter on strike
    balls_120 = [
        _ball(
            i + 1,
            over_num=i // 6,
            ball_in_over=(i % 6) + 1,
            runs=0,
            is_wicket=(i == MAX_OVERS_PER_INNINGS * 6 - 1),
            wicket_type="caught" if i == MAX_OVERS_PER_INNINGS * 6 - 1 else None,
            batter="R. Sharma" if (i // 6) % 2 == 0 else "S. Gill",
        )
        for i in range(MAX_OVERS_PER_INNINGS * 6)
    ]
    sb_120 = compute_scoreboard(match, balls_120)
    assert sb_120.legal_balls == MAX_OVERS_PER_INNINGS * 6
    assert "V. Kohli" not in _batter_map(sb_120)
    assert all(b.on_strike is False for b in sb_120.batters)


def test_t04_custom_non_roster_names_do_not_inject_roster_players():
    match = _make_match()
    balls = [
        _ball(1, ball_in_over=1, runs=1, batter="Alice", bowler="Zoe"),
        _ball(2, ball_in_over=2, runs=0, batter="Bob", bowler="Zoe"),
    ]
    sb = compute_scoreboard(match, balls)
    by_name = _batter_map(sb)
    assert set(by_name.keys()) == {"Alice", "Bob"}
    assert by_name["Bob"].on_strike is True
    assert by_name["Alice"].on_strike is False

    # After Alice gets odd run with no partner seen yet, Alice is not on strike
    single_custom = [_ball(1, ball_in_over=1, runs=1, batter="Alice", bowler="Zoe")]
    sb_single = compute_scoreboard(match, single_custom)
    assert [b.name for b in sb_single.batters] == ["Alice"]
    assert sb_single.batters[0].on_strike is False


def test_t04_scoreboard_matches_cursor_striker_across_full_simulated_games():
    for seed in range(5):
        match = _make_match()
        cursor = MatchSimCursor(rng=random.Random(seed))
        game_balls: list[Ball] = []
        seq = 1
        prev_striker: str | None = None
        prev_innings: int | None = None

        while True:
            d = cursor.generate_next(match)
            if d.match_reset_needed:
                break
            if prev_striker is not None and d.innings == prev_innings:
                assert d.batter == prev_striker, (
                    f"seed={seed} seq={seq} inn={d.innings} ov={d.over_num}.{d.ball_in_over}: "
                    f"scoreboard marked {prev_striker!r} on strike, cursor bowled to {d.batter!r}"
                )

            ball = Ball(
                match_id=match.id,
                game_no=match.current_game_no,
                seq=seq,
                innings=d.innings,
                over_num=d.over_num,
                ball_in_over=d.ball_in_over,
                is_legal=d.is_legal,
                runs=d.runs,
                extras=d.extras,
                extra_type=d.extra_type,
                is_wicket=d.is_wicket,
                wicket_type=d.wicket_type,
                batter=d.batter,
                bowler=d.bowler,
            )
            game_balls.append(ball)
            sb = compute_scoreboard(match, game_balls)
            on_strike = [b.name for b in sb.batters if b.on_strike]

            if d.innings_completed:
                assert on_strike == [], (
                    f"seed={seed} seq={seq}: expected no striker at innings end, got {on_strike}"
                )
                prev_striker = None
            else:
                assert len(on_strike) == 1, (
                    f"seed={seed} seq={seq}: expected 1 striker, got {sb.batters}"
                )
                assert len(sb.batters) == 2, (
                    f"seed={seed} seq={seq}: expected 2 batters at crease, got {sb.batters}"
                )
                prev_striker = on_strike[0]

            prev_innings = d.innings
            seq += 1


def test_t04_simulator_emits_striker_mark_matching_next_delivery():
    async def scenario():
        app = create_app(settings_override=_make_settings())
        async with app.router.lifespan_context(app):
            sim = app.state.simulator

            # Ball 1: R. Sharma hits 1 -> S. Gill must be shown and marked on strike
            ev1 = await sim.emit_single_ball("demo", forced_outcome="1")
            assert ev1 is not None
            b1 = {b.name: b for b in ev1.scoreboard.batters}
            assert b1["S. Gill"].on_strike is True
            assert b1["S. Gill"].balls == 0
            assert b1["R. Sharma"].on_strike is False

            # Ball 2: S. Gill is out -> V. Kohli shown with 0(0) and marked on strike
            ev2 = await sim.emit_single_ball("demo", forced_outcome="W")
            assert ev2 is not None
            assert ev2.batter == "S. Gill"
            b2 = {b.name: b for b in ev2.scoreboard.batters}
            assert b2["V. Kohli"].on_strike is True
            assert b2["V. Kohli"].runs == 0
            assert b2["V. Kohli"].balls == 0
            assert b2["R. Sharma"].on_strike is False

            # Balls 3..6: V. Kohli dots to end over 0 -> R. Sharma faces over 1
            for _ in range(3):
                ev = await sim.emit_single_ball("demo", forced_outcome="0")
                assert ev is not None
                assert ev.batter == "V. Kohli"
                assert _batter_map(ev.scoreboard)["V. Kohli"].on_strike is True

            ev6 = await sim.emit_single_ball("demo", forced_outcome="0")
            assert ev6 is not None
            assert ev6.batter == "V. Kohli"
            b6 = {b.name: b for b in ev6.scoreboard.batters}
            assert b6["R. Sharma"].on_strike is True
            assert b6["V. Kohli"].on_strike is False

            ev7 = await sim.emit_single_ball("demo", forced_outcome="0")
            assert ev7 is not None
            assert ev7.batter == "R. Sharma"

    asyncio.run(scenario())
