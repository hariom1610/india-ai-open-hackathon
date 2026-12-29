"""T11: Rename Tier 3 model default and references from bare helium to gemini-helium."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from backend.config import Settings
from backend.llm_limiter import LLMRateLimiter

REPO_ROOT = Path(__file__).resolve().parent.parent
BARE_HELIUM_RE = re.compile(r"(?<!gemini-)\bhelium\b", re.IGNORECASE)


def test_t11_settings_default_big_model_name(monkeypatch) -> None:
    monkeypatch.delenv("BIG_MODEL_NAME", raising=False)
    settings = Settings(_env_file=None)
    assert settings.big_model_name == "gemini-helium"


def test_t11_llm_rate_limiter_default_big_model() -> None:
    limiter = LLMRateLimiter()
    assert limiter.tiers["tier3"].model == "gemini-helium"
    snapshot = asyncio.run(limiter.get_quota_snapshot())
    assert snapshot.tiers.tier3.model == "gemini-helium"


def test_t11_env_example_and_docs_have_no_bare_helium() -> None:
    env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    assert "BIG_MODEL_NAME=gemini-helium" in env_example

    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "gemini-helium" in readme

    architecture = (REPO_ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "gemini-helium" in architecture

    for rel_path in (
        "backend/config.py",
        "backend/llm_limiter.py",
        ".env.example",
        "README.md",
        "ARCHITECTURE.md",
    ):
        text = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
        assert not BARE_HELIUM_RE.search(text), f"Bare 'helium' found in {rel_path}"
