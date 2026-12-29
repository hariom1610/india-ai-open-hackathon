"""Environment-driven configuration for Krikbuzz Live backend."""

from __future__ import annotations

import secrets
from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Storage mode: auto uses Postgres if DATABASE_URL is configured, else memory.
    storage_mode: Literal["auto", "supabase", "memory"] = "auto"
    use_memory_store: bool = False

    # Supabase / Postgres
    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_service_role_key: str = ""
    supabase_jwt_secret: str = ""
    auto_confirm_signups: bool = True
    database_url: str = ""

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # AI Models
    gemini_api_key: str = ""
    small_model_name: str = "gemini-3.1-flash-lite"
    mid_model_name: str = "gemini-3.5-flash-lite"
    big_model_name: str = "gemini-helium"

    # Seed Admin Account (optional, never hardcoded)
    admin_email: str = ""
    admin_password: str = ""

    # Runtime
    cors_origins: str = "http://localhost:3000"
    require_shared_store: bool = False
    trusted_proxy_ips: str = "127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
    simulator_interval_seconds: float = Field(default=2.5, gt=0.1, le=30.0)
    simulator_auto_start: bool = True
    simulator_lock_ttl_ms: int = 8000
    max_ws_message_bytes: int = 4096
    ws_max_connections_per_ip: int = Field(default=200, ge=1, le=5000)
    viewer_ttl_seconds: int = Field(default=60, ge=5, le=3600)
    viewer_heartbeat_interval_seconds: float = Field(default=20.0, gt=0.0, le=600.0)
    chat_rate_limit_count: int = 5
    chat_rate_limit_window_seconds: int = 10
    ask_rate_limit_count: int = 10
    ask_rate_limit_window_seconds: int = 60
    require_ai_moderation: bool = False

    # Ephemeral fallback secret for local dev/tests when SUPABASE_JWT_SECRET is unset
    ephemeral_jwt_secret: str = Field(default_factory=lambda: secrets.token_urlsafe(32))

    @property
    def cors_origins_list(self) -> list[str]:
        origins = [
            o.strip()
            for o in self.cors_origins.split(",")
            if o.strip() and o.strip() != "*"
        ]
        return origins or ["http://localhost:3000"]

    @property
    def trusted_proxies_set(self) -> set[str]:
        return {p.strip() for p in self.trusted_proxy_ips.split(",") if p.strip()}

    @property
    def is_postgres_configured(self) -> bool:
        url = self.database_url.strip()
        return bool(url) and "your-project-ref" not in url and "your-password" not in url

    @property
    def is_supabase_auth_configured(self) -> bool:
        url = self.supabase_url.strip()
        key = self.supabase_anon_key.strip()
        return (
            bool(url)
            and bool(key)
            and "your-project-ref" not in url
            and "your-supabase-" not in key
        )

    @property
    def is_supabase_service_role_configured(self) -> bool:
        key = self.supabase_service_role_key.strip()
        return bool(key) and "your-supabase-" not in key

    @property
    def is_jwt_secret_configured(self) -> bool:
        secret = self.supabase_jwt_secret.strip()
        return bool(secret) and "your-supabase-" not in secret

    @property
    def effective_jwt_secret(self) -> str:
        if self.is_jwt_secret_configured:
            return self.supabase_jwt_secret.strip()
        return self.ephemeral_jwt_secret

    @property
    def is_gemini_configured(self) -> bool:
        key = self.gemini_api_key.strip()
        return bool(key) and "your-gemini-" not in key

    @property
    def should_use_memory_store(self) -> bool:
        if self.use_memory_store or self.storage_mode == "memory":
            return True
        if self.storage_mode == "supabase":
            return False
        return not self.is_postgres_configured


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
