"""T07 tests: batched AI commentary per over/innings with instant templates."""

from __future__ import annotations

import asyncio
import json
import re
import threading
from types import SimpleNamespace
from typing import Any

from backend.ai_service import AIService, deterministic_commentary
from backend.config import Settings
from backend.llm_limiter import LLMRateLimiter
from backend.redis_hub import RedisHub
from backend.simulator import BallSimulator
from backend.store import MemoryStore


def _make_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "storage_mode": "memory",
        "use_memory_store": True,
        "redis_url": "redis://127.0.0.1:6399/0",
        "gemini_api_key": "",
        "simulator_auto_start": False,
        "simulator_interval_seconds": 1.0,
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


class _FakeModels:
    def __init__(self, handler):
        self._handler = handler

    def generate_content(self, model: str, contents: str, config: Any) -> Any:
        return self._handler(model, contents, config)


class _FakeGenAIClient:
    def __init__(self, handler):
        self.models = _FakeModels(handler)


def _extract_balls_json(prompt: str) -> list[dict[str, Any]]:
    m = re.search(r"BALLS_JSON:\s*(\[.*\])", prompt, flags=re.DOTALL)
    assert m is not None, f"Expected BALLS_JSON array in prompt, got: {prompt}"
    parsed = json.loads(m.group(1))
    assert isinstance(parsed, list)
    return parsed


def _drain_queue(q: asyncio.Queue[dict[str, Any]]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    while True:
        try:
            events.append(q.get_nowait())
        except asyncio.QueueEmpty:
            break
    return events


async def _wait_for_bg_tasks(sim: BallSimulator) -> None:
    if sim._bg_tasks:
        await asyncio.gather(*list(sim._bg_tasks), return_exceptions=True)


def _make_ai_with_fake_client(handler, limiter: LLMRateLimiter | None = None) -> tuple[AIService, LLMRateLimiter]:
    settings = _make_settings()
    lim = limiter or LLMRateLimiter()
    ai = AIService(settings=settings, limiter=lim)
    ai._client = _FakeGenAIClient(handler)
    return ai, lim


def test_t07_six_balls_one_batched_call_six_updates():
    async def scenario():
        recorded_calls: list[dict[str, Any]] = []

        def handler(model: str, contents: str, config: Any) -> Any:
            balls = _extract_balls_json(contents)
            recorded_calls.append({"model": model, "contents": contents, "balls": balls, "config": config})
            payload = [
                {"seq": b["seq"], "commentary": f"AI line for seq {b['seq']} ({b['runs']} runs)"}
                for b in balls
            ]
            return SimpleNamespace(
                text=json.dumps(payload),
                usage_metadata=SimpleNamespace(total_token_count=120),
            )

        store = MemoryStore()
        await store.init()
        hub = RedisHub("")
        await hub.register_viewer("demo", "viewer-1", ttl_seconds=60)
        ai, limiter = _make_ai_with_fake_client(handler)
        sim = BallSimulator(settings=_make_settings(), store=store, hub=hub, ai_service=ai)

        async with hub.subscribe("demo") as q:
            outcomes = ["0", "1", "4", "6", "W", "2"]
            for idx, outcome in enumerate(outcomes, start=1):
                ev = await sim.emit_single_ball("demo", forced_outcome=outcome)
                assert ev is not None
                # Template line must be present immediately on the emitted ball event and in store
                assert isinstance(ev.commentary, str) and ev.commentary.strip() != ""
                stored_now = await store.get_game_balls("demo", 1)
                assert stored_now[-1].commentary == ev.commentary
                if idx < 6:
                    await _wait_for_bg_tasks(sim)
                    assert len(recorded_calls) == 0, f"Unexpected mid-over AI call after ball {idx}"

            await _wait_for_bg_tasks(sim)
            events = _drain_queue(q)

        assert len(recorded_calls) == 1, f"Expected exactly 1 batched AI call, got {len(recorded_calls)}"
        assert [b["seq"] for b in recorded_calls[0]["balls"]] == [1, 2, 3, 4, 5, 6]

        ball_events = [e for e in events if e["type"] == "ball"]
        commentary_events = [e for e in events if e["type"] == "commentary_update"]
        assert len(ball_events) == 6
        assert all(isinstance(e.get("commentary"), str) and e["commentary"].strip() for e in ball_events)
        assert len(commentary_events) == 6
        assert [e["seq"] for e in commentary_events] == [1, 2, 3, 4, 5, 6]
        for e in commentary_events:
            assert e["game_no"] == 1
            assert e["commentary"].startswith(f"AI line for seq {e['seq']} ")

        persisted = await store.get_game_balls("demo", 1)
        assert len(persisted) == 6
        for b in persisted:
            assert b.commentary is not None and b.commentary.startswith(f"AI line for seq {b.seq} ")

        snap = await limiter.get_quota_snapshot()
        assert snap.tiers.tier1.rpm_used == 1
        assert snap.tiers.tier1.rpd_used == 1
        assert snap.tiers.tier1.tpm_used == 120

    asyncio.run(scenario())


def test_t07_over_with_wide_batches_all_deliveries_in_over():
    async def scenario():
        recorded_seqs: list[list[int]] = []

        def handler(model: str, contents: str, config: Any) -> Any:
            balls = _extract_balls_json(contents)
            recorded_seqs.append([b["seq"] for b in balls])
            payload = [{"seq": b["seq"], "commentary": f"Batch seq {b['seq']}"} for b in balls]
            return SimpleNamespace(text=json.dumps(payload), usage_metadata=None)

        store = MemoryStore()
        await store.init()
        hub = RedisHub("")
        await hub.register_viewer("demo", "viewer-1", ttl_seconds=60)
        ai, _ = _make_ai_with_fake_client(handler)
        sim = BallSimulator(settings=_make_settings(), store=store, hub=hub, ai_service=ai)

        # Insert a wide as seq=1 in over 0, then emit 6 legal balls completing over 0
        await store.append_ball(
            match_id="demo",
            game_no=1,
            innings=1,
            over_num=0,
            ball_in_over=0,
            is_legal=False,
            runs=0,
            extras=1,
            extra_type="wide",
            is_wicket=False,
            wicket_type=None,
            batter="R. Sharma",
            bowler="M. Starc",
            commentary="0.0 Wide ball from M. Starc, 1 extra added",
        )

        async with hub.subscribe("demo") as q:
            for idx in range(6):
                ev = await sim.emit_single_ball("demo", forced_outcome="1")
                assert ev is not None
                if idx < 5:
                    await _wait_for_bg_tasks(sim)
                    assert recorded_seqs == []
            await _wait_for_bg_tasks(sim)
            events = _drain_queue(q)

        assert recorded_seqs == [[1, 2, 3, 4, 5, 6, 7]]
        updates = [e for e in events if e["type"] == "commentary_update"]
        assert [e["seq"] for e in updates] == [1, 2, 3, 4, 5, 6, 7]

    asyncio.run(scenario())


def test_t07_zero_viewers_means_zero_ai_calls_and_templates_persisted():
    async def scenario():
        ai_calls = 0

        def handler(model: str, contents: str, config: Any) -> Any:
            nonlocal ai_calls
            ai_calls += 1
            return SimpleNamespace(text="[]", usage_metadata=None)

        store = MemoryStore()
        await store.init()
        hub = RedisHub("")
        ai, limiter = _make_ai_with_fake_client(handler)
        sim = BallSimulator(settings=_make_settings(), store=store, hub=hub, ai_service=ai)

        assert await hub.get_viewer_count("demo") == 0
        async with hub.subscribe("demo") as q:
            for outcome in ("4", "6", "W", "0", "1", "2"):
                ev = await sim.emit_single_ball("demo", forced_outcome=outcome)
                assert ev is not None
                assert isinstance(ev.commentary, str) and ev.commentary.strip() != ""
            await _wait_for_bg_tasks(sim)
            events = _drain_queue(q)

        assert ai_calls == 0
        assert [e for e in events if e["type"] == "commentary_update"] == []
        persisted = await store.get_game_balls("demo", 1)
        assert len(persisted) == 6
        for b in persisted:
            assert b.commentary == deterministic_commentary(b)

        snap = await limiter.get_quota_snapshot()
        assert snap.tiers.tier1.rpm_used == 0
        assert snap.tiers.tier2.rpm_used == 0

    asyncio.run(scenario())


def test_t07_partial_and_invalid_json_keep_templates():
    async def scenario():
        # Subcase A: partial + invalid entries (no retry on tier2)
        calls_a = 0

        def partial_handler(model: str, contents: str, config: Any) -> Any:
            nonlocal calls_a
            calls_a += 1
            return SimpleNamespace(
                text=json.dumps([
                    {"seq": 1, "commentary": "Valid line one"},
                    {"seq": 2, "commentary": "   "},
                    {"seq": 3, "commentary": 12345},
                    {"seq": 4, "commentary": "Valid line four"},
                    {"seq": 5},
                    {"seq": 999, "commentary": "Unknown seq"},
                    {"seq": True, "commentary": "Bool seq"},
                    {"seq": 6, "commentary": "Valid line six"},
                ]),
                usage_metadata=None,
            )

        store_a = MemoryStore()
        await store_a.init()
        hub_a = RedisHub("")
        await hub_a.register_viewer("demo", "v1", ttl_seconds=60)
        ai_a, _ = _make_ai_with_fake_client(partial_handler)
        sim_a = BallSimulator(settings=_make_settings(), store=store_a, hub=hub_a, ai_service=ai_a)

        templates_a: dict[int, str] = {}
        async with hub_a.subscribe("demo") as q:
            for outcome in ("0", "1", "2", "4", "6", "W"):
                ev = await sim_a.emit_single_ball("demo", forced_outcome=outcome)
                assert ev is not None and ev.commentary
                templates_a[ev.seq] = ev.commentary
            await _wait_for_bg_tasks(sim_a)
            events_a = _drain_queue(q)

        assert calls_a == 1
        updates_a = [e for e in events_a if e["type"] == "commentary_update"]
        assert [e["seq"] for e in updates_a] == [1, 4, 6]
        persisted_a = {b.seq: b.commentary for b in await store_a.get_game_balls("demo", 1)}
        assert persisted_a[1] == "Valid line one"
        assert persisted_a[4] == "Valid line four"
        assert persisted_a[6] == "Valid line six"
        for kept_seq in (2, 3, 5):
            assert persisted_a[kept_seq] == templates_a[kept_seq]

        # Subcase B: invalid JSON / wrong shape (no crash, no tier2 retry, all keep templates)
        for bad_text in ("not json at all", '{"seq": 1, "commentary": "dict not list"}', "[]"):
            calls_b = 0

            def bad_handler(model: str, contents: str, config: Any, _text=bad_text) -> Any:
                nonlocal calls_b
                calls_b += 1
                return SimpleNamespace(text=_text, usage_metadata=None)

            store_b = MemoryStore()
            await store_b.init()
            hub_b = RedisHub("")
            await hub_b.register_viewer("demo", "v1", ttl_seconds=60)
            ai_b, _ = _make_ai_with_fake_client(bad_handler)
            sim_b = BallSimulator(settings=_make_settings(), store=store_b, hub=hub_b, ai_service=ai_b)

            templates_b: dict[int, str] = {}
            async with hub_b.subscribe("demo") as q:
                for _ in range(6):
                    ev = await sim_b.emit_single_ball("demo", forced_outcome="1")
                    assert ev is not None and ev.commentary
                    templates_b[ev.seq] = ev.commentary
                await _wait_for_bg_tasks(sim_b)
                events_b = _drain_queue(q)

            assert calls_b == 1, f"Expected 1 call for bad payload {bad_text!r}, got {calls_b}"
            assert [e for e in events_b if e["type"] == "commentary_update"] == []
            persisted_b = {b.seq: b.commentary for b in await store_b.get_game_balls("demo", 1)}
            assert persisted_b == templates_b

        # Subcase C: markdown code-fenced valid JSON list
        def fenced_handler(model: str, contents: str, config: Any) -> Any:
            balls = _extract_balls_json(contents)
            body = json.dumps([{"seq": b["seq"], "commentary": f"Fenced {b['seq']}"} for b in balls])
            return SimpleNamespace(text=f"```json\n{body}\n```", usage_metadata=None)

        store_c = MemoryStore()
        await store_c.init()
        hub_c = RedisHub("")
        await hub_c.register_viewer("demo", "v1", ttl_seconds=60)
        ai_c, _ = _make_ai_with_fake_client(fenced_handler)
        sim_c = BallSimulator(settings=_make_settings(), store=store_c, hub=hub_c, ai_service=ai_c)
        async with hub_c.subscribe("demo") as q:
            for _ in range(6):
                await sim_c.emit_single_ball("demo", forced_outcome="0")
            await _wait_for_bg_tasks(sim_c)
            events_c = _drain_queue(q)
        updates_c = [e for e in events_c if e["type"] == "commentary_update"]
        assert [e["seq"] for e in updates_c] == [1, 2, 3, 4, 5, 6]

    asyncio.run(scenario())


def test_t07_mid_over_innings_end_triggers_batch_for_remaining_balls():
    async def scenario():
        batched_seqs: list[list[int]] = []

        def handler(model: str, contents: str, config: Any) -> Any:
            # Skip innings summary prompts (which do not have BALLS_JSON)
            if "BALLS_JSON:" not in contents:
                return SimpleNamespace(
                    text=json.dumps({"bullets": ["Summary 1", "Summary 2", "Summary 3"]}),
                    usage_metadata=None,
                )
            balls = _extract_balls_json(contents)
            batched_seqs.append([b["seq"] for b in balls])
            return SimpleNamespace(
                text=json.dumps([{"seq": b["seq"], "commentary": f"End batch {b['seq']}"} for b in balls]),
                usage_metadata=None,
            )

        store = MemoryStore()
        await store.init()
        hub = RedisHub("")
        await hub.register_viewer("demo", "viewer-1", ttl_seconds=60)
        ai, _ = _make_ai_with_fake_client(handler)
        sim = BallSimulator(settings=_make_settings(), store=store, hub=hub, ai_service=ai)

        async with hub.subscribe("demo") as q:
            # Innings 1: over 0 has 6 wickets (batch #1: seq 1..6),
            # over 1 has 1 run then 4 wickets ending mid-over at 1.5 (batch #2: seq 7..11)
            for _ in range(6):
                await sim.emit_single_ball("demo", forced_outcome="W")
            await _wait_for_bg_tasks(sim)
            assert batched_seqs == [[1, 2, 3, 4, 5, 6]]

            await sim.emit_single_ball("demo", forced_outcome="1")
            await _wait_for_bg_tasks(sim)
            assert len(batched_seqs) == 1, "Mid-over single must not trigger batch"

            for idx in range(3):
                await sim.emit_single_ball("demo", forced_outcome="W")
                await _wait_for_bg_tasks(sim)
                assert len(batched_seqs) == 1, f"Mid-over ball {idx + 2} must not trigger batch"

            # 10th wicket ends innings 1 mid-over (1.5) with score 1/10 (target 2)
            end_inn1 = await sim.emit_single_ball("demo", forced_outcome="W")
            assert end_inn1 is not None and end_inn1.innings == 1 and end_inn1.over_num == 1
            await _wait_for_bg_tasks(sim)
            assert batched_seqs == [[1, 2, 3, 4, 5, 6], [7, 8, 9, 10, 11]]

            # Innings 2: target is 2. Single leaves chase open (no batch yet), then FOUR wins mid-over at 0.2 -> batch #3: [12, 13]
            inn2_ball1 = await sim.emit_single_ball("demo", forced_outcome="1")
            assert inn2_ball1 is not None and inn2_ball1.innings == 2
            await _wait_for_bg_tasks(sim)
            assert batched_seqs == [[1, 2, 3, 4, 5, 6], [7, 8, 9, 10, 11]]

            end_inn2 = await sim.emit_single_ball("demo", forced_outcome="4")
            assert end_inn2 is not None and end_inn2.innings == 2
            await _wait_for_bg_tasks(sim)
            assert batched_seqs == [[1, 2, 3, 4, 5, 6], [7, 8, 9, 10, 11], [12, 13]]

            events = _drain_queue(q)

        updates = [e for e in events if e["type"] == "commentary_update"]
        assert [e["seq"] for e in updates] == list(range(1, 14))

    asyncio.run(scenario())


def test_t07_prompt_sends_ball_data_only():
    async def scenario():
        captured_prompts: list[tuple[str, str]] = []

        def handler(model: str, contents: str, config: Any) -> Any:
            captured_prompts.append((contents, getattr(config, "system_instruction", "") or ""))
            balls = _extract_balls_json(contents)
            return SimpleNamespace(
                text=json.dumps([{"seq": b["seq"], "commentary": f"Clean {b['seq']}"} for b in balls]),
                usage_metadata=None,
            )

        store = MemoryStore()
        await store.init()
        fan = await store.create_local_user("fan@example.com", "Password123!", "USER_NAME_MARKER_654", "fan")
        await store.add_chat_message("demo", fan.id, fan.name, "CHAT_SECRET_USER_TEXT_987")
        await store.create_prediction("demo", fan.id, 1, 0, "6-10")

        hub = RedisHub("")
        await hub.register_viewer("demo", "viewer-1", ttl_seconds=60)
        ai, _ = _make_ai_with_fake_client(handler)
        sim = BallSimulator(settings=_make_settings(), store=store, hub=hub, ai_service=ai)

        for _ in range(6):
            await sim.emit_single_ball("demo", forced_outcome="1")
        await _wait_for_bg_tasks(sim)

        assert len(captured_prompts) == 1
        prompt, sys_inst = captured_prompts[0]
        combined = prompt + "\n" + sys_inst
        assert "CHAT_SECRET_USER_TEXT_987" not in combined
        assert "USER_NAME_MARKER_654" not in combined
        assert "prediction" not in combined.lower()
        assert "chat" not in combined.lower()

        allowed_keys = {
            "seq",
            "over",
            "is_legal",
            "batter",
            "bowler",
            "runs",
            "extras",
            "extra_type",
            "is_wicket",
            "wicket_type",
        }
        balls = _extract_balls_json(prompt)
        assert len(balls) == 6
        for entry in balls:
            assert set(entry.keys()).issubset(allowed_keys)

    asyncio.run(scenario())


def test_t07_respects_quota_limiter():
    async def scenario():
        # Subcase 1: tier1 exhausted -> falls back to tier2 (1 call)
        called_models: list[str] = []

        def handler(model: str, contents: str, config: Any) -> Any:
            called_models.append(model)
            balls = _extract_balls_json(contents)
            return SimpleNamespace(
                text=json.dumps([{"seq": b["seq"], "commentary": f"Tier2 {b['seq']}"} for b in balls]),
                usage_metadata=None,
            )

        limiter = LLMRateLimiter()
        t1_limit = limiter.tiers["tier1"].rpm_limit
        for _ in range(t1_limit):
            assert await limiter.try_acquire("tier1", 10) is not None

        store = MemoryStore()
        await store.init()
        hub = RedisHub("")
        await hub.register_viewer("demo", "viewer-1", ttl_seconds=60)
        ai, _ = _make_ai_with_fake_client(handler, limiter=limiter)
        sim = BallSimulator(settings=_make_settings(), store=store, hub=hub, ai_service=ai)

        for _ in range(6):
            await sim.emit_single_ball("demo", forced_outcome="0")
        await _wait_for_bg_tasks(sim)

        assert called_models == [limiter.tiers["tier2"].model]
        persisted = await store.get_game_balls("demo", 1)
        assert all(b.commentary == f"Tier2 {b.seq}" for b in persisted)

        # Subcase 2: both tier1 and tier2 exhausted -> 0 calls, templates kept
        called_models.clear()
        t2_limit = limiter.tiers["tier2"].rpm_limit
        for _ in range(t2_limit - 1):
            assert await limiter.try_acquire("tier2", 10) is not None

        templates: dict[int, str] = {}
        async with hub.subscribe("demo") as q:
            for _ in range(6):
                ev = await sim.emit_single_ball("demo", forced_outcome="4")
                assert ev is not None and ev.commentary
                templates[ev.seq] = ev.commentary
            await _wait_for_bg_tasks(sim)
            events = _drain_queue(q)

        assert called_models == []
        assert [e for e in events if e["type"] == "commentary_update"] == []
        persisted_after = {b.seq: b.commentary for b in await store.get_game_balls("demo", 1)}
        for seq, tpl in templates.items():
            assert persisted_after[seq] == tpl

    asyncio.run(scenario())


def test_t07_template_line_never_blocked_by_slow_ai():
    async def scenario():
        started = threading.Event()
        release = threading.Event()

        def slow_handler(model: str, contents: str, config: Any) -> Any:
            started.set()
            release.wait(timeout=5.0)
            balls = _extract_balls_json(contents)
            return SimpleNamespace(
                text=json.dumps([{"seq": b["seq"], "commentary": f"Delayed AI {b['seq']}"} for b in balls]),
                usage_metadata=None,
            )

        store = MemoryStore()
        await store.init()
        hub = RedisHub("")
        await hub.register_viewer("demo", "viewer-1", ttl_seconds=60)
        ai, _ = _make_ai_with_fake_client(slow_handler)
        sim = BallSimulator(settings=_make_settings(), store=store, hub=hub, ai_service=ai)

        async with hub.subscribe("demo") as q:
            for _ in range(5):
                ev = await asyncio.wait_for(sim.emit_single_ball("demo", forced_outcome="1"), timeout=0.5)
                assert ev is not None and ev.commentary

            # Ball 6 triggers slow AI in background, yet returns immediately with template commentary
            ev6 = await asyncio.wait_for(sim.emit_single_ball("demo", forced_outcome="6"), timeout=0.5)
            assert ev6 is not None and ev6.commentary
            assert "Delayed AI" not in ev6.commentary

            # Wait briefly until background AI call is actively blocked
            assert await asyncio.to_thread(started.wait, 2.0)
            release.set()
            await _wait_for_bg_tasks(sim)
            events = _drain_queue(q)

        updates = [e for e in events if e["type"] == "commentary_update"]
        assert [e["seq"] for e in updates] == [1, 2, 3, 4, 5, 6]
        assert all(e["commentary"] == f"Delayed AI {e['seq']}" for e in updates)

    asyncio.run(scenario())
