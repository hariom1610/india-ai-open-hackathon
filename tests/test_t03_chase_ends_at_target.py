"""T03 Chase ends at target tests: MatchSimCursor and BallSimulator stop innings 2
immediately when runs >= target (mid-over, wide, no-ball, legbye, exact tie vs win)
and never emit later balls or wickets in that innings or game.
"""

from __future__ import annotations

import asyncio
import random
from typing import Any

from backend.config import Settings
from backend.cricket import (
    MAX_OVERS_PER_INNINGS,
    MatchSimCursor,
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


def _find_seed_for_roll(predicate: Any) -> int:
    for seed in range(10_000):
        r = random.Random(seed).random()
        if predicate(r):
            return seed
    raise AssertionError("Could not find RNG seed matching roll predicate")


def _all_out_innings1_balls(runs_first_ball: int = 10) -> list[Ball]:
    balls: list[Ball] = []
    seq = 1
    over_num = 0
    ball_in_over = 0
    if runs_first_ball > 0:
        ball_in_over += 1
        balls.append(
            Ball(
                match_id="demo",
                game_no=1,
                seq=seq,
                innings=1,
                over_num=over_num,
                ball_in_over=ball_in_over,
                is_legal=True,
                runs=runs_first_ball,
                batter="R. Sharma",
                bowler="M. Starc",
            )
        )
        seq += 1
    for _ in range(10):
        ball_in_over += 1
        if ball_in_over > 6:
            over_num += 1
            ball_in_over = 1
        balls.append(
            Ball(
                match_id="demo",
                game_no=1,
                seq=seq,
                innings=1,
                over_num=over_num,
                ball_in_over=ball_in_over,
                is_legal=True,
                runs=0,
                is_wicket=True,
                wicket_type="bowled",
                batter="R. Sharma",
                bowler="M. Starc",
            )
        )
        seq += 1
    return balls


def test_t03_cursor_ends_chase_mid_over_and_never_emits_later_ball():
    match = Match(id="demo", team_a="India", team_b="Australia", status="live", current_innings=1)
    # Innings 1 all out for 10 -> target 11
    cursor = MatchSimCursor.from_balls(_all_out_innings1_balls(runs_first_ball=10))

    d1 = cursor.generate_next(match, forced_outcome="6")
    assert d1.innings == 2
    assert d1.runs == 6
    assert d1.innings_completed is False
    assert d1.match_reset_needed is False

    # Ball 2 reaches 12 >= 11 mid-over (0.2 overs) -> innings ends immediately
    d2 = cursor.generate_next(match, forced_outcome="6")
    assert d2.innings == 2
    assert d2.over_num == 0
    assert d2.ball_in_over == 2
    assert d2.runs == 6
    assert d2.over_completed is False
    assert d2.innings_completed is True
    assert d2.match_reset_needed is False

    # Next delivery must roll over to game N+1 innings 1, never innings 2
    d3 = cursor.generate_next(match, forced_outcome="W")
    assert d3.match_reset_needed is True
    assert d3.innings == 1


def test_t03_cursor_from_balls_after_mid_over_chase_win_starts_next_game():
    match = Match(id="demo", team_a="India", team_b="Australia", status="live", current_innings=2)
    balls = _all_out_innings1_balls(runs_first_ball=10)
    next_seq = len(balls) + 1
    balls.extend(
        [
            Ball(
                match_id="demo", game_no=1, seq=next_seq, innings=2, over_num=0, ball_in_over=1,
                is_legal=True, runs=6, batter="T. Head", bowler="J. Bumrah",
            ),
            Ball(
                match_id="demo", game_no=1, seq=next_seq + 1, innings=2, over_num=0, ball_in_over=2,
                is_legal=True, runs=4, batter="T. Head", bowler="J. Bumrah",
            ),
            Ball(
                match_id="demo", game_no=1, seq=next_seq + 2, innings=2, over_num=0, ball_in_over=3,
                is_legal=True, runs=1, batter="D. Warner", bowler="J. Bumrah",
            ),
        ]
    )

    cursor = MatchSimCursor.from_balls(balls)
    assert cursor.innings == 2
    assert cursor.target == 11
    assert cursor.runs_in_innings == 11

    d = cursor.generate_next(match, forced_outcome="W")
    assert d.match_reset_needed is True
    assert d.innings == 1


def test_t03_cursor_wide_reaching_target_ends_chase_immediately():
    match = Match(id="demo", team_a="India", team_b="Australia", status="live", current_innings=1)
    wide_seed = _find_seed_for_roll(lambda r: r < 0.055)
    # Innings 1 all out for 0 -> target 1
    cursor = MatchSimCursor.from_balls(_all_out_innings1_balls(runs_first_ball=0))
    cursor.rng = random.Random(wide_seed)

    d1 = cursor.generate_next(match)
    assert d1.innings == 2
    assert d1.extra_type == "wide"
    assert d1.is_legal is False
    assert d1.extras == 1
    assert d1.runs == 0
    assert d1.over_completed is False
    assert d1.innings_completed is True
    assert d1.match_reset_needed is False

    d2 = cursor.generate_next(match, forced_outcome="W")
    assert d2.match_reset_needed is True
    assert d2.innings == 1

    # Also verify rebuilding cursor from persisted wide winning ball
    balls = _all_out_innings1_balls(runs_first_ball=0)
    balls.append(
        Ball(
            match_id="demo", game_no=1, seq=len(balls) + 1, innings=2, over_num=0, ball_in_over=0,
            is_legal=False, runs=0, extras=1, extra_type="wide", batter="T. Head", bowler="J. Bumrah",
        )
    )
    rebuilt = MatchSimCursor.from_balls(balls)
    assert rebuilt.target == 1
    assert rebuilt.runs_in_innings == 1
    d3 = rebuilt.generate_next(match, forced_outcome="W")
    assert d3.match_reset_needed is True
    assert d3.innings == 1


def test_t03_cursor_noball_reaching_target_ends_chase_immediately():
    match = Match(id="demo", team_a="India", team_b="Australia", status="live", current_innings=1)
    noball_seed = _find_seed_for_roll(lambda r: 0.055 <= r < 0.075)
    # Innings 1 all out for 0 -> target 1; any no-ball adds >= 1 extra
    cursor = MatchSimCursor.from_balls(_all_out_innings1_balls(runs_first_ball=0))
    cursor.rng = random.Random(noball_seed)

    d1 = cursor.generate_next(match)
    assert d1.innings == 2
    assert d1.extra_type == "noball"
    assert d1.is_legal is False
    assert d1.runs + d1.extras >= 1
    assert d1.innings_completed is True
    assert d1.match_reset_needed is False

    d2 = cursor.generate_next(match, forced_outcome="0")
    assert d2.match_reset_needed is True
    assert d2.innings == 1


def test_t03_cursor_legbye_reaching_target_ends_chase_on_from_balls():
    match = Match(id="demo", team_a="India", team_b="Australia", status="live", current_innings=2)
    balls = _all_out_innings1_balls(runs_first_ball=10)
    next_seq = len(balls) + 1
    balls.extend(
        [
            Ball(
                match_id="demo", game_no=1, seq=next_seq, innings=2, over_num=0, ball_in_over=1,
                is_legal=True, runs=6, batter="T. Head", bowler="J. Bumrah",
            ),
            Ball(
                match_id="demo", game_no=1, seq=next_seq + 1, innings=2, over_num=0, ball_in_over=2,
                is_legal=True, runs=4, batter="T. Head", bowler="J. Bumrah",
            ),
            Ball(
                match_id="demo", game_no=1, seq=next_seq + 2, innings=2, over_num=0, ball_in_over=3,
                is_legal=True, runs=0, extras=1, extra_type="legbye", batter="D. Warner", bowler="J. Bumrah",
            ),
        ]
    )
    cursor = MatchSimCursor.from_balls(balls)
    assert cursor.target == 11
    assert cursor.runs_in_innings == 11
    d = cursor.generate_next(match, forced_outcome="W")
    assert d.match_reset_needed is True
    assert d.innings == 1


def test_t03_cursor_scores_level_does_not_end_chase():
    match = Match(id="demo", team_a="India", team_b="Australia", status="live", current_innings=1)
    cursor = MatchSimCursor.from_balls(_all_out_innings1_balls(runs_first_ball=10))

    cursor.generate_next(match, forced_outcome="6")
    d_level = cursor.generate_next(match, forced_outcome="4")
    assert d_level.innings == 2
    assert cursor.runs_in_innings == 10
    assert cursor.target == 11
    assert d_level.innings_completed is False

    # Wicket while scores are level (wickets = 1 < 10) still stays in innings 2
    d_wkt = cursor.generate_next(match, forced_outcome="W")
    assert d_wkt.innings == 2
    assert d_wkt.match_reset_needed is False
    assert d_wkt.innings_completed is False

    d_win = cursor.generate_next(match, forced_outcome="1")
    assert d_win.innings == 2
    assert d_win.innings_completed is True


def test_t03_cursor_from_balls_filters_to_latest_game_no():
    balls = _all_out_innings1_balls(runs_first_ball=10)
    balls.extend(
        [
            Ball(
                match_id="demo", game_no=1, seq=12, innings=2, over_num=0, ball_in_over=1,
                is_legal=True, runs=6, batter="T. Head", bowler="J. Bumrah",
            ),
            Ball(
                match_id="demo", game_no=1, seq=13, innings=2, over_num=0, ball_in_over=2,
                is_legal=True, runs=6, batter="T. Head", bowler="J. Bumrah",
            ),
            Ball(
                match_id="demo", game_no=2, seq=14, innings=1, over_num=0, ball_in_over=1,
                is_legal=True, runs=4, batter="R. Sharma", bowler="M. Starc",
            ),
        ]
    )
    cursor = MatchSimCursor.from_balls(balls)
    assert cursor.innings == 1
    assert cursor.target is None
    assert cursor.runs_in_innings == 4


def test_t03_simulator_mid_over_chase_win_emits_no_later_ball_or_wicket():
    async def scenario():
        app = create_app(settings_override=_make_settings())
        async with app.router.lifespan_context(app):
            store = app.state.store
            sim = app.state.simulator

            # Innings 1: 10 runs, then all out (11 balls, target 11)
            for out in ["6", "4", *(["W"] * 10)]:
                ev = await sim.emit_single_ball("demo", forced_outcome=out)
                assert ev is not None
                assert ev.game_no == 1
                assert ev.innings == 1

            # Innings 2: 6, W, 6 -> 12/1 in 0.3 overs, chase won mid-over
            e1 = await sim.emit_single_ball("demo", forced_outcome="6")
            e2 = await sim.emit_single_ball("demo", forced_outcome="W")
            e3 = await sim.emit_single_ball("demo", forced_outcome="6")
            assert e1 is not None and e1.innings == 2 and e1.scoreboard.status == "live"
            assert e2 is not None and e2.innings == 2 and e2.scoreboard.status == "live"
            assert e3 is not None
            assert e3.game_no == 1
            assert e3.innings == 2
            assert e3.scoreboard.status == "completed"
            assert e3.scoreboard.runs == 12
            assert e3.scoreboard.wickets == 1
            assert e3.scoreboard.target == 11
            assert e3.scoreboard.overs == "0.3"
            assert e3.scoreboard.result == "Australia won by 9 wickets"
            assert e3.scoreboard.predictions_open is False
            assert e3.scoreboard.open_prediction_innings is None
            assert e3.scoreboard.open_prediction_over is None

            await asyncio.sleep(0.05)

            game1_balls = await store.get_game_balls("demo", 1)
            assert len(game1_balls) == 15

            # Next ball (even forced wicket) starts game 2 innings 1; game 1 stays untouched
            e4 = await sim.emit_single_ball("demo", forced_outcome="W")
            assert e4 is not None
            assert e4.game_no == 2
            assert e4.innings == 1
            assert e4.scoreboard.status == "live"

            game1_balls_after = await store.get_game_balls("demo", 1)
            assert len(game1_balls_after) == 15
            assert game1_balls_after[-1].seq == e3.seq

    asyncio.run(scenario())


def test_t03_simulator_recovers_if_db_status_still_live_after_winning_ball():
    async def scenario():
        app = create_app(settings_override=_make_settings())
        async with app.router.lifespan_context(app):
            store = app.state.store
            sim = app.state.simulator

            for out in ["4", *(["W"] * 10), "6"]:
                ev = await sim.emit_single_ball("demo", forced_outcome=out)
                assert ev is not None
            assert ev.scoreboard.status == "completed"

            # Simulate crash window where winning ball was saved but status stayed 'live'
            await store.update_match_state("demo", "live", 2)
            game1_count = len(await store.get_game_balls("demo", 1))

            next_ev = await sim.emit_single_ball("demo", forced_outcome="W")
            assert next_ev is not None
            assert next_ev.game_no == 2
            assert next_ev.innings == 1
            assert len(await store.get_game_balls("demo", 1)) == game1_count

    asyncio.run(scenario())


def test_t03_scoreboard_chase_edge_cases():
    match = Match(id="demo", team_a="India", team_b="Australia", status="live", current_innings=2)

    # 1. Target 1 reached on first-ball wide (0.0 overs)
    inn1_zero = _all_out_innings1_balls(runs_first_ball=0)
    wide_win = [
        *inn1_zero,
        Ball(
            match_id="demo", game_no=1, seq=11, innings=2, over_num=0, ball_in_over=0,
            is_legal=False, runs=0, extras=1, extra_type="wide", batter="T. Head", bowler="J. Bumrah",
        ),
    ]
    sb_wide = compute_scoreboard(match, wide_win)
    assert sb_wide.status == "completed"
    assert sb_wide.overs == "0.0"
    assert sb_wide.target == 1
    assert sb_wide.required_run_rate == 0.0
    assert sb_wide.result == "Australia won by 10 wickets"

    # 2. Target reached on the final legal ball of over 20
    inn1_ten = _all_out_innings1_balls(runs_first_ball=10)
    dots_119 = [
        Ball(
            match_id="demo", game_no=1, seq=12 + i, innings=2, over_num=i // 6, ball_in_over=(i % 6) + 1,
            is_legal=True, runs=0, batter="T. Head", bowler="J. Bumrah",
        )
        for i in range(MAX_OVERS_PER_INNINGS * 6 - 1)
    ]
    last_ball_win = [
        *inn1_ten,
        *dots_119,
        Ball(
            match_id="demo", game_no=1, seq=131, innings=2, over_num=19, ball_in_over=6,
            is_legal=True, runs=11, batter="T. Head", bowler="J. Bumrah",
        ),
    ]
    sb_last = compute_scoreboard(match, last_ball_win)
    assert sb_last.status == "completed"
    assert sb_last.overs == "20.0"
    assert sb_last.result == "Australia won by 10 wickets"

    # 3. Run-out on winning run (external Ball record with both runs=1 and is_wicket=True)
    runout_win = [
        *inn1_ten,
        Ball(
            match_id="demo", game_no=1, seq=12, innings=2, over_num=0, ball_in_over=1,
            is_legal=True, runs=10, batter="T. Head", bowler="J. Bumrah",
        ),
        Ball(
            match_id="demo", game_no=1, seq=13, innings=2, over_num=0, ball_in_over=2,
            is_legal=True, runs=1, is_wicket=True, wicket_type="run out", batter="D. Warner", bowler="J. Bumrah",
        ),
    ]
    sb_runout = compute_scoreboard(match, runout_win)
    assert sb_runout.status == "completed"
    assert sb_runout.result == "Australia won by 9 wickets"


def test_t03_random_chases_always_stop_at_target():
    match = Match(id="demo", team_a="India", team_b="Australia", status="live", current_innings=1)
    chases_won = 0
    for seed in range(30):
        cursor = MatchSimCursor(rng=random.Random(seed))
        inn1_runs = 0
        # Play innings 1 until completion
        while True:
            d = cursor.generate_next(match)
            inn1_runs += d.runs + d.extras
            if d.innings_completed:
                break
        target = inn1_runs + 1

        # Play innings 2 until completion
        inn2_runs = 0
        while True:
            d = cursor.generate_next(match)
            assert d.innings == 2
            inn2_runs += d.runs + d.extras
            if inn2_runs >= target:
                assert d.innings_completed is True, f"seed={seed}: chase passed target {target} without ending"
                next_d = cursor.generate_next(match)
                assert next_d.match_reset_needed is True, f"seed={seed}: emitted another ball in inn 2 after target"
                assert next_d.innings == 1
                chases_won += 1
                break
            if d.innings_completed:
                break
    assert chases_won >= 1
