"""T05 regression tests: Ask the Match word boundaries, both innings, all players,
prediction/opinion refusals, and AI number-grounding verification.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from backend.ai_service import AIService, deterministic_ask_answer
from backend.config import Settings
from backend.cricket import compute_match_stats
from backend.llm_limiter import LLMRateLimiter
from backend.main import create_app
from shared.contracts import Ball, Match


def _make_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "storage_mode": "memory",
        "use_memory_store": True,
        "redis_url": "redis://127.0.0.1:6399/0",
        "gemini_api_key": "",
        "simulator_auto_start": False,
        "simulator_interval_seconds": 1.0,
        "ask_rate_limit_count": 50,
        "ask_rate_limit_window_seconds": 60,
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def _ball(
    seq: int,
    *,
    game_no: int = 1,
    innings: int = 1,
    over_num: int = 0,
    ball_in_over: int = 1,
    runs: int = 0,
    extras: int = 0,
    extra_type: str | None = None,
    is_legal: bool = True,
    is_wicket: bool = False,
    wicket_type: str | None = None,
    batter: str = "R. Sharma",
    bowler: str = "M. Starc",
    match_id: str = "demo",
) -> Ball:
    return Ball(
        match_id=match_id,
        game_no=game_no,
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


def _make_fake_ai(reply: str, calls: list[str] | None = None, return_tier: str = "tier2") -> AIService:
    settings = _make_settings(gemini_api_key="fake-key-for-test")
    ai = AIService(settings=settings, limiter=LLMRateLimiter())

    async def fake_call_tier(tier, *args, **kwargs):
        if calls is not None:
            calls.append(tier)
        return reply, return_tier

    ai._call_tier = fake_call_tier  # type: ignore[method-assign]
    return ai


def _build_two_innings_match_and_balls() -> tuple[Match, list[Ball]]:
    match = Match(
        id="demo",
        team_a="India",
        team_b="Australia",
        status="live",
        current_innings=2,
        current_game_no=2,
    )
    balls = [
        # Old game 1 (must be ignored completely)
        _ball(1, game_no=1, innings=1, over_num=0, ball_in_over=1, runs=6, batter="R. Sharma", bowler="M. Starc"),
        _ball(2, game_no=1, innings=1, over_num=0, ball_in_over=2, runs=6, batter="R. Sharma", bowler="M. Starc"),
        _ball(3, game_no=1, innings=1, over_num=0, ball_in_over=3, runs=6, batter="R. Sharma", bowler="M. Starc"),
        _ball(4, game_no=1, innings=1, over_num=0, ball_in_over=4, runs=6, batter="R. Sharma", bowler="M. Starc"),
        _ball(5, game_no=1, innings=1, over_num=0, ball_in_over=5, runs=6, batter="R. Sharma", bowler="M. Starc"),
        _ball(6, game_no=1, innings=1, over_num=0, ball_in_over=6, runs=6, batter="R. Sharma", bowler="M. Starc"),
        # Current game 2, Innings 1: India 68/2 (V. Kohli 40 off 7, R. Sharma 22 off 4, H. Pandya 6 off 1)
        # M. Starc takes 2 wickets
        _ball(7, game_no=2, innings=1, over_num=0, ball_in_over=1, runs=6, batter="R. Sharma", bowler="M. Starc"),
        _ball(8, game_no=2, innings=1, over_num=0, ball_in_over=2, runs=6, batter="R. Sharma", bowler="M. Starc"),
        _ball(9, game_no=2, innings=1, over_num=0, ball_in_over=3, runs=6, batter="R. Sharma", bowler="M. Starc"),
        _ball(10, game_no=2, innings=1, over_num=0, ball_in_over=4, runs=4, batter="R. Sharma", bowler="M. Starc", is_wicket=True, wicket_type="bowled"),
        _ball(11, game_no=2, innings=1, over_num=0, ball_in_over=5, runs=6, batter="V. Kohli", bowler="M. Starc"),
        _ball(12, game_no=2, innings=1, over_num=0, ball_in_over=6, runs=6, batter="V. Kohli", bowler="M. Starc"),
        _ball(13, game_no=2, innings=1, over_num=1, ball_in_over=1, runs=6, batter="V. Kohli", bowler="P. Cummins"),
        _ball(14, game_no=2, innings=1, over_num=1, ball_in_over=2, runs=6, batter="V. Kohli", bowler="P. Cummins"),
        _ball(15, game_no=2, innings=1, over_num=1, ball_in_over=3, runs=6, batter="V. Kohli", bowler="P. Cummins"),
        _ball(16, game_no=2, innings=1, over_num=1, ball_in_over=4, runs=6, batter="V. Kohli", bowler="P. Cummins"),
        _ball(17, game_no=2, innings=1, over_num=1, ball_in_over=5, runs=4, batter="V. Kohli", bowler="M. Starc", is_wicket=True, wicket_type="caught"),
        _ball(18, game_no=2, innings=1, over_num=1, ball_in_over=6, runs=6, batter="H. Pandya", bowler="M. Starc"),
        # Current game 2, Innings 2: Australia 21/1 (T. Head 18 off 3, D. Warner 3 off 1)
        # J. Bumrah takes 1 wicket; H. Pandya bowls 1 tight ball
        _ball(19, game_no=2, innings=2, over_num=0, ball_in_over=1, runs=6, batter="T. Head", bowler="J. Bumrah"),
        _ball(20, game_no=2, innings=2, over_num=0, ball_in_over=2, runs=6, batter="T. Head", bowler="J. Bumrah"),
        _ball(21, game_no=2, innings=2, over_num=0, ball_in_over=3, runs=6, batter="T. Head", bowler="J. Bumrah"),
        _ball(22, game_no=2, innings=2, over_num=0, ball_in_over=4, runs=0, batter="T. Head", bowler="J. Bumrah", is_wicket=True, wicket_type="lbw"),
        _ball(23, game_no=2, innings=2, over_num=0, ball_in_over=5, runs=3, batter="D. Warner", bowler="H. Pandya"),
    ]
    return match, balls


def _build_many_players_match_and_balls() -> tuple[Match, list[Ball]]:
    match = Match(
        id="demo",
        team_a="India",
        team_b="Australia",
        status="live",
        current_innings=1,
        current_game_no=1,
    )
    # 8 batters (ranks 6-8 are beyond top 5) and 6 bowlers (rank 6 beyond top 5)
    balls: list[Ball] = []
    seq = 1
    events = [
        # (batter, bowler, runs, is_wicket)
        ("R. Sharma", "M. Starc", 6, False),
        ("R. Sharma", "M. Starc", 4, False),
        ("R. Sharma", "M. Starc", 0, True),      # Starc: 1/10 (1)
        ("S. Gill", "P. Cummins", 6, False),
        ("S. Gill", "P. Cummins", 4, False),
        ("S. Gill", "P. Cummins", 0, True),      # Cummins: 1/10 (1)
        ("V. Kohli", "M. Starc", 4, False),
        ("V. Kohli", "M. Starc", 0, True),       # Starc: 2/14 (2)
        ("S. Yadav", "P. Cummins", 6, False),
        ("S. Yadav", "P. Cummins", 0, True),     # Cummins: 2/16 (2)
        ("R. Pant", "J. Hazlewood", 4, False),
        ("R. Pant", "J. Hazlewood", 0, True),    # Hazlewood: 1/4 (1)
        ("H. Pandya", "A. Zampa", 6, False),
        ("H. Pandya", "A. Zampa", 1, False),
        ("H. Pandya", "A. Zampa", 0, True),      # Zampa: 1/7 (1)
        ("R. Jadeja", "G. Maxwell", 2, False),
        ("R. Jadeja", "G. Maxwell", 0, True),    # Maxwell: 1/2 (1)
        ("A. Patel", "M. Stoinis", 1, False),    # Stoinis: 0/1 (0) - 6th bowler
    ]
    for i, (batter, bowler, runs, is_wicket) in enumerate(events):
        balls.append(
            _ball(
                seq,
                innings=1,
                over_num=i // 6,
                ball_in_over=(i % 6) + 1,
                runs=runs,
                batter=batter,
                bowler=bowler,
                is_wicket=is_wicket,
                wicket_type="caught" if is_wicket else None,
            )
        )
        seq += 1
    # Top 5 batters: V. Kohli/R. Sharma/S. Gill/S. Yadav/H. Pandya/R. Pant...
    # Verify actual ranking in test:
    # R. Sharma 10, S. Gill 10, H. Pandya 7, S. Yadav 6, V. Kohli 4, R. Pant 4, R. Jadeja 2, A. Patel 1
    # Ranks 6-8: R. Pant (4), R. Jadeja (2), A. Patel (1)
    # Bowlers: M. Starc 2/14, P. Cummins 2/16, G. Maxwell 1/2, J. Hazlewood 1/4, A. Zampa 1/7, M. Stoinis 0/1
    # Rank 6 bowler: M. Stoinis (0/1)
    return match, balls


def test_t05_top_scorer_word_boundary_ai_off():
    async def scenario():
        settings = _make_settings()
        app = create_app(settings_override=settings)
        async with app.router.lifespan_context(app):
            store = app.state.store
            await store.append_ball(
                match_id="demo", innings=1, over_num=0, ball_in_over=1, is_legal=True,
                runs=6, extras=0, extra_type=None, is_wicket=False, wicket_type=None,
                batter="R. Sharma", bowler="M. Starc",
            )
            await store.append_ball(
                match_id="demo", innings=1, over_num=0, ball_in_over=2, is_legal=True,
                runs=4, extras=0, extra_type=None, is_wicket=False, wicket_type=None,
                batter="R. Sharma", bowler="M. Starc",
            )
            await store.append_ball(
                match_id="demo", innings=1, over_num=0, ball_in_over=3, is_legal=True,
                runs=4, extras=0, extra_type=None, is_wicket=False, wicket_type=None,
                batter="S. Gill", bowler="M. Starc",
            )

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                r = await client.post("/api/matches/demo/ask", json={"question": "Who is the top scorer?"})
                assert r.status_code == 200
                body = r.json()
                assert body["grounded"] is True
                assert "R. Sharma" in body["answer"]
                assert "10" in body["answer"]
                assert "14/0" not in body["answer"]

            match = await store.get_match("demo")
            assert match is not None
            stats = compute_match_stats(match, await store.get_game_balls("demo", match.current_game_no))
            # "scorer" must NOT trigger "score", and "overall"/"overview" must NOT trigger "over"
            r_scorer = deterministic_ask_answer("Who is the scorer?", stats)
            assert r_scorer.grounded is False
            assert "14/0" not in r_scorer.answer
            r_overview = deterministic_ask_answer("Give me an overall overview please", stats)
            assert r_overview.grounded is False
            assert "0.3" not in r_overview.answer

    asyncio.run(scenario())


def test_t05_refuses_predictions_and_opinions_ai_off_and_with_fake_ai():
    async def scenario():
        match, balls = _build_two_innings_match_and_balls()
        stats = compute_match_stats(match, balls)

        questions = [
            "What will India score?",
            "Who will win the match?",
            "Predict Australia's final score",
            "In your opinion, who is better, V. Kohli or R. Sharma?",
            "Should India bowl J. Bumrah next over?",
            "How many runs will V. Kohli score?",
            "Can Australia chase this target?",
        ]

        # AI off (deterministic)
        for q in questions:
            res = deterministic_ask_answer(q, stats)
            assert res.grounded is False, f"Expected grounded=False for {q!r}, got {res}"

        # With fake AI trying to answer with invented numbers -> must refuse without calling AI
        calls: list[str] = []
        fake_ai = _make_fake_ai('{"answer": "India will score 185 runs.", "grounded": true}', calls=calls)
        for q in questions:
            res = await fake_ai.ask_match(q, stats)
            assert res.grounded is False, f"Expected grounded=False for {q!r}, got {res}"
            assert "185" not in res.answer
        assert len(calls) == 0, f"AI must not be called for predictions/opinions, got {calls}"

        # Also via REST API with AI off
        settings = _make_settings()
        app = create_app(settings_override=settings)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                r = await client.post("/api/matches/demo/ask", json={"question": "What will India score?"})
                assert r.status_code == 200
                body = r.json()
                assert body["grounded"] is False

    asyncio.run(scenario())


def test_t05_both_innings_of_current_game_and_scoped_stats():
    match, balls = _build_two_innings_match_and_balls()
    stats = compute_match_stats(match, balls)

    # Game 1 excluded; both innings of current game 2 present
    assert stats["game_no"] == 2
    assert "innings_stats" in stats
    assert set(stats["innings_stats"].keys()) == {"1", "2"}
    assert stats["innings_stats"]["1"]["runs"] == 68
    assert stats["innings_stats"]["2"]["runs"] == 21

    # Passing innings=1 while match is in innings 2 must NOT leak innings 2 current_batters/bowler
    inn1_only = compute_match_stats(match, balls, innings=1)
    assert inn1_only["current_batters"] == []
    assert inn1_only["current_bowler"] is None

    # Top scorer across both innings of current game is V. Kohli (40 in inn 1), not T. Head (18)
    top = deterministic_ask_answer("Who is the top scorer?", stats)
    assert top.grounded is True
    assert "V. Kohli" in top.answer and "40" in top.answer
    assert "21/1" not in top.answer

    # Team-scoped top scorer
    aus_top = deterministic_ask_answer("Who is the top scorer for Australia?", stats)
    assert aus_top.grounded is True
    assert "T. Head" in aus_top.answer and "18" in aus_top.answer

    # Team-scoped score
    ind_score = deterministic_ask_answer("What did India score?", stats)
    assert ind_score.grounded is True
    assert "68/2" in ind_score.answer

    aus_score = deterministic_ask_answer("What is Australia's score?", stats)
    assert aus_score.grounded is True
    assert "21/1" in aus_score.answer

    # Innings-scoped score
    inn1_score = deterministic_ask_answer("What was the score in innings 1?", stats)
    assert inn1_score.grounded is True
    assert "68/2" in inn1_score.answer

    inn2_score = deterministic_ask_answer("What is the score in innings 2?", stats)
    assert inn2_score.grounded is True
    assert "21/1" in inn2_score.answer

    # Bowler from innings 1 and bowler from innings 2
    starc = deterministic_ask_answer("How many wickets did M. Starc take?", stats)
    assert starc.grounded is True
    assert "M. Starc" in starc.answer and "2" in starc.answer

    bumrah = deterministic_ask_answer("How many wickets did J. Bumrah take?", stats)
    assert bumrah.grounded is True
    assert "J. Bumrah" in bumrah.answer and "1" in bumrah.answer

    top_bw = deterministic_ask_answer("Who is the top bowler?", stats)
    assert top_bw.grounded is True
    assert "M. Starc" in top_bw.answer and "2" in top_bw.answer

    # All-rounder who batted in innings 1 and bowled in innings 2
    pandya = deterministic_ask_answer("How did H. Pandya do?", stats)
    assert pandya.grounded is True
    assert "6" in pandya.answer
    assert "0/3" in pandya.answer


def test_t05_named_batter_and_bowler_beyond_top_5():
    match, balls = _build_many_players_match_and_balls()
    stats = compute_match_stats(match, balls)

    assert len(stats["top_batters"]) == 5
    assert len(stats["all_batters"]) == 8
    assert len(stats["top_bowlers"]) == 5
    assert len(stats["all_bowlers"]) == 6

    top_b_names = {b["name"] for b in stats["top_batters"]}
    assert "R. Jadeja" not in top_b_names
    assert "A. Patel" not in top_b_names

    top_bw_names = {bw["name"] for bw in stats["top_bowlers"]}
    assert "M. Stoinis" not in top_bw_names

    # Full abbreviated name, surname only, and first-name + surname for batter #7
    for q in (
        "How many runs did R. Jadeja score?",
        "How many runs did Jadeja score?",
        "How many runs did Ravindra Jadeja score?",
    ):
        res = deterministic_ask_answer(q, stats)
        assert res.grounded is True, f"Expected grounded=True for {q!r}, got {res}"
        assert "R. Jadeja" in res.answer and "2" in res.answer

    # Batter #8
    patel = deterministic_ask_answer("How many runs did A. Patel score?", stats)
    assert patel.grounded is True
    assert "A. Patel" in patel.answer and "1" in patel.answer

    # Bowler #6 (outside top_bowlers[:5])
    stoinis = deterministic_ask_answer("What are M. Stoinis's bowling figures?", stats)
    assert stoinis.grounded is True
    assert "M. Stoinis" in stoinis.answer and "0/1" in stoinis.answer

    # Unplayed roster player must NOT return team score
    siraj = deterministic_ask_answer("How many wickets did M. Siraj take?", stats)
    assert siraj.grounded is False
    assert "M. Siraj" in siraj.answer


def test_t05_duplicate_surname_disambiguation():
    match = Match(id="demo", team_a="India", team_b="Australia", status="live", current_innings=2, current_game_no=1)
    balls = [
        _ball(1, innings=1, over_num=0, ball_in_over=1, runs=4, batter="S. Yadav", bowler="M. Starc"),
        _ball(2, innings=2, over_num=0, ball_in_over=1, runs=1, batter="T. Head", bowler="K. Yadav", is_wicket=True, wicket_type="bowled"),
    ]
    stats = compute_match_stats(match, balls)

    s_res = deterministic_ask_answer("How many runs did S. Yadav score?", stats)
    assert s_res.grounded is True
    assert "S. Yadav" in s_res.answer and "4" in s_res.answer
    assert "K. Yadav" not in s_res.answer

    k_res = deterministic_ask_answer("How many wickets did K. Yadav take?", stats)
    assert k_res.grounded is True
    assert "K. Yadav" in k_res.answer and "1" in k_res.answer
    assert "S. Yadav" not in k_res.answer


def test_t05_fake_ai_inventing_number_falls_back_to_deterministic():
    async def scenario():
        match, balls = _build_many_players_match_and_balls()
        stats = compute_match_stats(match, balls)

        # 1. "Who is the top scorer?" with fake AI inventing 999
        calls: list[str] = []
        fake_top = _make_fake_ai(
            '{"answer": "V. Kohli is the top scorer with 999 runs.", "grounded": true}',
            calls=calls,
        )
        res_top = await fake_top.ask_match("Who is the top scorer?", stats)
        assert calls == ["tier2"]
        assert res_top.grounded is True
        assert res_top.model_tier == "deterministic"
        assert "999" not in res_top.answer
        assert "R. Sharma" in res_top.answer and "10" in res_top.answer

        # 2. Player beyond top 5 with fake AI inventing 55
        fake_jadeja = _make_fake_ai(
            '{"answer": "R. Jadeja scored 55 runs off 12 balls.", "grounded": true}',
        )
        res_jadeja = await fake_jadeja.ask_match("How many runs did R. Jadeja score?", stats)
        assert res_jadeja.grounded is True
        assert res_jadeja.model_tier == "deterministic"
        assert "55" not in res_jadeja.answer
        assert "R. Jadeja" in res_jadeja.answer and "2" in res_jadeja.answer

        # 3. Refusal containing invented number falls back to deterministic
        fake_refusal = _make_fake_ai(
            '{"answer": "I cannot predict 210 runs.", "grounded": false}',
        )
        res_ref = await fake_refusal.ask_match("What about attendance?", stats)
        assert res_ref.model_tier == "deterministic"
        assert "210" not in res_ref.answer

        # 4. Valid AI answer using only numbers in stats JSON is kept (9.50 matches 9.5)
        match_dec = Match(id="demo", team_a="India", team_b="Australia", status="live", current_innings=1, current_game_no=1)
        dec_balls = [
            _ball(i, innings=1, over_num=(i - 1) // 6, ball_in_over=((i - 1) % 6) + 1, runs=r)
            for i, r in enumerate([4, 1, 0, 2, 1, 0, 6, 1, 0, 2, 1, 1], start=1)
        ]
        dec_stats = compute_match_stats(match_dec, dec_balls)
        assert dec_stats["run_rate"] == 9.5
        fake_valid = _make_fake_ai(
            '{"answer": "India are moving at 9.50 per over with 19 runs.", "grounded": true}',
        )
        res_valid = await fake_valid.ask_match("How fast are India scoring?", dec_stats)
        assert res_valid.model_tier == "tier2"
        assert "9.50" in res_valid.answer

        # 5. Decimal mismatch (9.51 != 9.5) falls back to deterministic
        fake_bad_dec = _make_fake_ai(
            '{"answer": "India are moving at 9.51 per over with 19 runs.", "grounded": true}',
        )
        res_bad_dec = await fake_bad_dec.ask_match("How fast are India scoring?", dec_stats)
        assert res_bad_dec.model_tier == "deterministic"
        assert "9.51" not in res_bad_dec.answer

        # 6. End-to-end REST endpoint with fake AI inventing a number
        settings = _make_settings(gemini_api_key="fake-key-for-test")
        app = create_app(settings_override=settings)
        async with app.router.lifespan_context(app):
            await app.state.store.append_ball(
                match_id="demo", innings=1, over_num=0, ball_in_over=1, is_legal=True,
                runs=4, extras=0, extra_type=None, is_wicket=False, wicket_type=None,
                batter="R. Sharma", bowler="M. Starc",
            )

            async def invented_call_tier(*args, **kwargs):
                return '{"answer": "Top scorer is R. Sharma with 777 runs.", "grounded": true}', "tier2"

            app.state.ai_service._call_tier = invented_call_tier  # type: ignore[method-assign]
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                r = await client.post("/api/matches/demo/ask", json={"question": "Who is the top scorer?"})
                assert r.status_code == 200
                body = r.json()
                assert body["grounded"] is True
                assert "777" not in body["answer"]
                assert "R. Sharma" in body["answer"] and "4" in body["answer"]
                assert "model_tier" not in body or body["model_tier"] is None

    asyncio.run(scenario())


def test_t05_number_verification_ignores_match_id_digits_and_booleans():
    async def scenario():
        match = Match(id="match42", team_a="India", team_b="Australia", status="live", current_innings=1, current_game_no=1)
        balls = [
            _ball(1, match_id="match42", innings=1, over_num=0, ball_in_over=1, runs=4, batter="R. Sharma", bowler="M. Starc", is_wicket=True, wicket_type="bowled"),
        ]
        stats = compute_match_stats(match, balls)

        # Match id contains "42", but no stat is 42 -> must reject 42
        fake_id = _make_fake_ai('{"answer": "R. Sharma scored 42 runs.", "grounded": true}')
        res_id = await fake_id.ask_match("Who is the top scorer?", stats)
        assert res_id.model_tier == "deterministic"
        assert "42" not in res_id.answer

        # Synthetic stats with boolean True (== 1 in Python) and no integer 1 anywhere
        bool_stats = {
            "batting_team": "India",
            "bowling_team": "Australia",
            "innings": 4,
            "runs": 8,
            "wickets": 0,
            "overs": "0.2",
            "run_rate": 24.0,
            "flag": True,
        }
        fake_bool = _make_fake_ai('{"answer": "India lost 1 wicket.", "grounded": true}')
        res_bool = await fake_bool.ask_match("How are India doing?", bool_stats)
        assert res_bool.model_tier == "deterministic"
        assert "1 wicket" not in res_bool.answer

    asyncio.run(scenario())
