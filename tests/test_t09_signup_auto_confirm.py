"""T09 tests: Supabase signup auto-confirm via Admin API, safe error mapping,
non-admin role/metadata enforcement, and safe fallback when disabled or unconfigured.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI, HTTPException

from backend import auth as auth_module
from backend.auth import AuthService
from backend.config import Settings
from shared.contracts import SignupRequest, UserProfile

SUPABASE_URL = "https://demo.supabase.co"
ANON_KEY = "anon-key-test-value"
SERVICE_ROLE_KEY = "service-role-secret-test-value"
STRONG_PASSWORD = "ValidFanPassword123!"


def _supabase_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "storage_mode": "supabase",
        "use_memory_store": False,
        "supabase_url": SUPABASE_URL,
        "supabase_anon_key": ANON_KEY,
        "supabase_service_role_key": SERVICE_ROLE_KEY,
        "database_url": "postgresql://postgres:pw@db.demo.supabase.co:5432/postgres",
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


class _FakePostgresStore:
    """Minimal Postgres-mode store double capturing profile writes."""

    mode = "postgres"

    def __init__(self) -> None:
        self.profiles: dict[str, UserProfile] = {}
        self.upsert_calls: list[dict[str, str]] = []

    async def upsert_profile(
        self, user_id: str, email: str, name: str, role: str = "fan"
    ) -> UserProfile:
        self.upsert_calls.append(
            {"user_id": user_id, "email": email, "name": name, "role": role}
        )
        existing = self.profiles.get(user_id)
        if existing:
            return existing
        profile = UserProfile(
            id=user_id,
            email=email.strip().lower(),
            name=name.strip(),
            role=role,  # type: ignore[arg-type]
        )
        self.profiles[user_id] = profile
        return profile

    async def get_profile_by_id(self, user_id: str) -> UserProfile | None:
        return self.profiles.get(user_id)


def _install_mock_httpx(
    monkeypatch: pytest.MonkeyPatch,
    handler: Any,
) -> list[httpx.Request]:
    recorded: list[httpx.Request] = []
    real_async_client = httpx.AsyncClient

    def _recording_handler(request: httpx.Request) -> httpx.Response:
        recorded.append(request)
        return handler(request)

    transport = httpx.MockTransport(_recording_handler)

    def _client_factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs.setdefault("transport", transport)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(auth_module.httpx, "AsyncClient", _client_factory)
    return recorded


def _run_async(coro: Any) -> Any:
    return asyncio.run(coro)


def test_t09_auto_confirm_default_and_server_only_env():
    settings = Settings(_env_file=None)
    assert settings.auto_confirm_signups is True

    env_example = Path(".env.example").read_text(encoding="utf-8")
    assert "AUTO_CONFIRM_SIGNUPS=true" in env_example
    assert "NEXT_PUBLIC_AUTO_CONFIRM" not in env_example
    assert "NEXT_PUBLIC_SUPABASE_SERVICE_ROLE" not in env_example

    frontend_src = Path("frontend/src")
    if frontend_src.exists():
        pattern = re.compile(r"NEXT_PUBLIC_(?:AUTO_CONFIRM|SUPABASE_SERVICE_ROLE)")
        for path in frontend_src.rglob("*"):
            if path.is_file() and path.suffix in {".ts", ".tsx", ".js", ".jsx", ".mjs"}:
                content = path.read_text(encoding="utf-8")
                assert not pattern.search(content), f"Server-only env leaked in {path}"
                assert "AUTO_CONFIRM_SIGNUPS" not in content, f"Server-only env leaked in {path}"


def test_t09_auto_confirm_creates_confirmed_user_and_signs_in_as_fan(
    monkeypatch: pytest.MonkeyPatch,
):
    uid = "11111111-1111-1111-1111-111111111111"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/v1/admin/users":
            return httpx.Response(
                200,
                json={
                    "id": uid,
                    "email": "newfan@example.com",
                    "email_confirmed_at": "2026-12-29T00:00:00Z",
                    "user_metadata": {"name": "New Fan"},
                    "app_metadata": {"role": "fan"},
                },
            )
        if request.url.path == "/auth/v1/token" and request.url.params.get("grant_type") == "password":
            return httpx.Response(
                200,
                json={
                    "access_token": "supa-access-jwt",
                    "token_type": "bearer",
                    "user": {
                        "id": uid,
                        "email": "newfan@example.com",
                        "user_metadata": {"name": "New Fan", "role": "admin"},
                    },
                },
            )
        return httpx.Response(404, json={"msg": f"Unexpected {request.url}"})

    recorded = _install_mock_httpx(monkeypatch, handler)
    store = _FakePostgresStore()
    auth_service = AuthService(_supabase_settings(), store)  # type: ignore[arg-type]

    app = FastAPI()
    app.state.auth_service = auth_service

    @app.post("/api/auth/signup", status_code=201)
    async def signup(payload: SignupRequest):
        return await app.state.auth_service.signup(payload)

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post(
                "/api/auth/signup",
                json={
                    "email": "  NewFan@Example.com ",
                    "password": STRONG_PASSWORD,
                    "name": " New Fan ",
                    "role": "admin",
                    "user_metadata": {"role": "admin"},
                    "app_metadata": {"role": "admin"},
                },
            )

    resp = _run_async(scenario())
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["token"] == "supa-access-jwt"
    assert body["email_confirmation_required"] is False
    assert body["user"] == {
        "id": uid,
        "email": "newfan@example.com",
        "name": "New Fan",
        "role": "fan",
    }

    assert len(recorded) == 2
    admin_req, token_req = recorded
    assert admin_req.method == "POST"
    assert str(admin_req.url) == f"{SUPABASE_URL}/auth/v1/admin/users"
    assert admin_req.headers["apikey"] == SERVICE_ROLE_KEY
    assert admin_req.headers["Authorization"] == f"Bearer {SERVICE_ROLE_KEY}"
    admin_body = json.loads(admin_req.content.decode("utf-8"))
    assert admin_body == {
        "email": "newfan@example.com",
        "password": STRONG_PASSWORD,
        "email_confirm": True,
        "user_metadata": {"name": "New Fan"},
        "app_metadata": {"role": "fan"},
    }

    assert token_req.method == "POST"
    assert str(token_req.url) == f"{SUPABASE_URL}/auth/v1/token?grant_type=password"
    assert token_req.headers["apikey"] == ANON_KEY
    assert "Authorization" not in token_req.headers
    token_body = json.loads(token_req.content.decode("utf-8"))
    assert token_body == {"email": "newfan@example.com", "password": STRONG_PASSWORD}

    assert store.upsert_calls == [
        {
            "user_id": uid,
            "email": "newfan@example.com",
            "name": "New Fan",
            "role": "fan",
        }
    ]


@pytest.mark.parametrize(
    ("status_code", "payload"),
    [
        (
            422,
            {
                "code": 422,
                "error_code": "email_exists",
                "msg": "A user with this email address has already been registered (pg 23505)",
            },
        ),
        (
            409,
            {
                "code": 409,
                "error_code": "user_already_exists",
                "msg": "User already registered in auth.users",
            },
        ),
    ],
)
def test_t09_duplicate_email_returns_409_safe_message(
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
    payload: dict[str, Any],
):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json=payload)

    recorded = _install_mock_httpx(monkeypatch, handler)
    store = _FakePostgresStore()
    auth_service = AuthService(_supabase_settings(), store)  # type: ignore[arg-type]

    with pytest.raises(HTTPException) as exc_info:
        _run_async(
            auth_service.signup(
                SignupRequest(
                    email="dup@example.com",
                    password=STRONG_PASSWORD,
                    name="Dup Fan",
                )
            )
        )

    assert exc_info.value.status_code == 409
    detail = str(exc_info.value.detail)
    assert detail == "An account with this email already exists."
    assert "23505" not in detail
    assert "auth.users" not in detail
    assert SERVICE_ROLE_KEY not in detail
    assert len(recorded) == 1
    assert recorded[0].url.path == "/auth/v1/admin/users"


@pytest.mark.parametrize(
    "payload",
    [
        {
            "code": 422,
            "error_code": "weak_password",
            "msg": "Password is known to be weak; HIBP trace at line 42",
        },
        {
            "code": 422,
            "error_code": "validation_failed",
            "msg": "Password should be at least 8 characters.",
        },
    ],
)
def test_t09_weak_password_returns_400_safe_message(
    monkeypatch: pytest.MonkeyPatch,
    payload: dict[str, Any],
):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json=payload)

    recorded = _install_mock_httpx(monkeypatch, handler)
    store = _FakePostgresStore()
    auth_service = AuthService(_supabase_settings(), store)  # type: ignore[arg-type]

    with pytest.raises(HTTPException) as exc_info:
        _run_async(
            auth_service.signup(
                SignupRequest(
                    email="weak@example.com",
                    password="password",
                    name="Weak Pass",
                )
            )
        )

    assert exc_info.value.status_code == 400
    detail = str(exc_info.value.detail)
    assert "password" in detail.lower()
    assert "HIBP" not in detail
    assert "line 42" not in detail
    assert SERVICE_ROLE_KEY not in detail
    assert len(recorded) == 1
    assert recorded[0].url.path == "/auth/v1/admin/users"


def test_t09_auto_confirm_false_uses_standard_signup_without_service_role(
    monkeypatch: pytest.MonkeyPatch,
):
    uid = "22222222-2222-2222-2222-222222222222"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/v1/signup":
            return httpx.Response(
                200,
                json={
                    "user": {"id": uid, "email": "confirm@example.com"},
                    "access_token": "",
                },
            )
        return httpx.Response(500, json={"msg": f"Unexpected {request.url}"})

    recorded = _install_mock_httpx(monkeypatch, handler)
    store = _FakePostgresStore()
    auth_service = AuthService(
        _supabase_settings(auto_confirm_signups=False),
        store,  # type: ignore[arg-type]
    )

    resp = _run_async(
        auth_service.signup(
            SignupRequest(
                email="confirm@example.com",
                password=STRONG_PASSWORD,
                name="Confirm Fan",
            )
        )
    )
    assert resp.token == ""
    assert resp.email_confirmation_required is True
    assert resp.message is not None
    assert resp.user.role == "fan"
    assert len(recorded) == 1
    assert recorded[0].url.path == "/auth/v1/signup"
    assert recorded[0].headers["apikey"] == ANON_KEY
    assert SERVICE_ROLE_KEY not in str(recorded[0].headers)


def test_t09_auto_confirm_false_maps_duplicate_and_weak_password_safely(
    monkeypatch: pytest.MonkeyPatch,
):
    state = {"mode": "dup"}

    def handler(request: httpx.Request) -> httpx.Response:
        if state["mode"] == "dup":
            return httpx.Response(
                400,
                json={"error_code": "user_already_exists", "msg": "User already registered"},
            )
        return httpx.Response(
            422,
            json={"error_code": "weak_password", "msg": "Password is too weak (upstream dump)"},
        )

    _install_mock_httpx(monkeypatch, handler)
    auth_service = AuthService(
        _supabase_settings(auto_confirm_signups=False),
        _FakePostgresStore(),  # type: ignore[arg-type]
    )

    with pytest.raises(HTTPException) as dup_exc:
        _run_async(
            auth_service.signup(
                SignupRequest(email="dup@example.com", password=STRONG_PASSWORD, name="Dup")
            )
        )
    assert dup_exc.value.status_code == 409

    state["mode"] = "weak"
    with pytest.raises(HTTPException) as weak_exc:
        _run_async(
            auth_service.signup(
                SignupRequest(email="w@example.com", password="password", name="Weak")
            )
        )
    assert weak_exc.value.status_code == 400
    assert "upstream dump" not in str(weak_exc.value.detail)


@pytest.mark.parametrize("service_key", ["", "your-supabase-service-role-key"])
def test_t09_missing_service_role_key_falls_back_safely(
    monkeypatch: pytest.MonkeyPatch,
    service_key: str,
):
    uid = "33333333-3333-3333-3333-333333333333"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/v1/signup":
            return httpx.Response(
                200,
                json={
                    "id": uid,
                    "email": "fallback@example.com",
                },
            )
        return httpx.Response(500, json={"msg": f"Unexpected {request.url}"})

    recorded = _install_mock_httpx(monkeypatch, handler)
    store = _FakePostgresStore()
    auth_service = AuthService(
        _supabase_settings(auto_confirm_signups=True, supabase_service_role_key=service_key),
        store,  # type: ignore[arg-type]
    )

    resp = _run_async(
        auth_service.signup(
            SignupRequest(
                email="fallback@example.com",
                password=STRONG_PASSWORD,
                name="Fallback Fan",
            )
        )
    )
    assert resp.token == ""
    assert resp.email_confirmation_required is True
    assert resp.user.role == "fan"
    assert len(recorded) == 1
    assert recorded[0].url.path == "/auth/v1/signup"


def test_t09_non_admin_metadata_and_safe_signin_or_network_failure(
    monkeypatch: pytest.MonkeyPatch,
):
    uid = "44444444-4444-4444-4444-444444444444"
    mode = {"case": "ok"}

    def handler(request: httpx.Request) -> httpx.Response:
        if mode["case"] == "network_error":
            raise httpx.ConnectError("internal host 10.0.0.99 refused", request=request)
        if request.url.path == "/auth/v1/admin/users":
            return httpx.Response(
                200,
                json={
                    "id": uid,
                    "email": "sneaky@example.com",
                    "user_metadata": {"name": "Sneaky", "role": "admin"},
                    "app_metadata": {"role": "admin"},
                },
            )
        if mode["case"] == "signin_fail":
            return httpx.Response(500, json={"msg": "internal traceback leaked"})
        return httpx.Response(
            200,
            json={
                "access_token": "tok-fan-only",
                "user": {
                    "id": uid,
                    "email": "sneaky@example.com",
                    "user_metadata": {"name": "Sneaky", "role": "admin"},
                    "app_metadata": {"role": "admin"},
                },
            },
        )

    recorded = _install_mock_httpx(monkeypatch, handler)
    store = _FakePostgresStore()
    auth_service = AuthService(_supabase_settings(), store)  # type: ignore[arg-type]

    resp = _run_async(
        auth_service.signup(
            SignupRequest(
                email="Sneaky@Example.com",
                password=STRONG_PASSWORD,
                name="Sneaky",
            )
        )
    )
    assert resp.token == "tok-fan-only"
    assert resp.user.role == "fan"
    sent_admin = json.loads(recorded[0].content.decode("utf-8"))
    assert "role" not in sent_admin["user_metadata"]
    assert sent_admin["app_metadata"] == {"role": "fan"}

    mode["case"] = "signin_fail"
    with pytest.raises(HTTPException) as signin_exc:
        _run_async(
            auth_service.signup(
                SignupRequest(email="s2@example.com", password=STRONG_PASSWORD, name="S2")
            )
        )
    assert signin_exc.value.status_code == 502
    assert "traceback" not in str(signin_exc.value.detail).lower()

    mode["case"] = "network_error"
    with pytest.raises(HTTPException) as net_exc:
        _run_async(
            auth_service.signup(
                SignupRequest(email="s3@example.com", password=STRONG_PASSWORD, name="S3")
            )
        )
    assert net_exc.value.status_code == 502
    assert "10.0.0.99" not in str(net_exc.value.detail)
