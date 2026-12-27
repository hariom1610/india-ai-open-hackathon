"""Authentication & authorization: Supabase JWT verification + profiles role lookup."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.config import Settings
from backend.store import DuplicateUserError, StoreProtocol
from shared.contracts import AuthResponse, LoginRequest, SignupRequest, UserProfile

logger = logging.getLogger(__name__)

_bearer_scheme = HTTPBearer(auto_error=False)


class AuthService:
    """Handles signup, login, JWT verification, and DB-backed role lookup."""

    def __init__(self, settings: Settings, store: StoreProtocol) -> None:
        self._settings = settings
        self._store = store

    def _mint_local_jwt(self, user: UserProfile) -> str:
        now = datetime.now(timezone.utc)
        payload = {
            "sub": user.id,
            "email": user.email,
            "name": user.name,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(hours=24)).timestamp()),
            "iss": "krikbuzz-local",
        }
        return jwt.encode(
            payload,
            self._settings.effective_jwt_secret,
            algorithm="HS256",
        )

    async def signup(self, req: SignupRequest) -> AuthResponse:
        # SECURITY: Always ignore any client-supplied role and force 'fan'.
        email = str(req.email).strip().lower()
        name = req.name.strip()

        if self._settings.is_supabase_auth_configured and self._store.mode == "postgres":
            url = f"{self._settings.supabase_url.rstrip('/')}/auth/v1/signup"
            headers = {
                "apikey": self._settings.supabase_anon_key,
                "Content-Type": "application/json",
            }
            payload = {
                "email": email,
                "password": req.password,
                "data": {"name": name},
            }
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code >= 400:
                try:
                    body = resp.json()
                    upstream_msg = body.get("msg") or body.get("error_description") or ""
                    logger.warning("Supabase signup rejected (%s): %s", resp.status_code, str(upstream_msg)[:200])
                except Exception:
                    logger.warning("Supabase signup rejected (%s).", resp.status_code)
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Signup failed. Please check your details and try again.",
                )

            data = resp.json()
            supa_user = data.get("user") or {}
            user_id = supa_user.get("id")
            token = data.get("access_token") or ""
            if not user_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Signup succeeded without user ID.",
                )
            profile = await self._store.upsert_profile(
                user_id=user_id,
                email=email,
                name=name,
                role="fan",
            )
            # Re-fetch profile from DB to guarantee authoritative role
            db_profile = await self._store.get_profile_by_id(user_id)
            if not token:
                return AuthResponse(
                    token="",
                    user=db_profile or profile,
                    email_confirmation_required=True,
                    message="Please check your email to confirm your account before signing in.",
                )
            return AuthResponse(token=token, user=db_profile or profile)

        # Local / Memory mode
        try:
            profile = await self._store.create_local_user(
                email=email,
                password=req.password,
                name=name,
                role="fan",
            )
        except DuplicateUserError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email already exists.",
            ) from exc

        token = self._mint_local_jwt(profile)
        return AuthResponse(token=token, user=profile)

    async def login(self, req: LoginRequest) -> AuthResponse:
        email = str(req.email).strip().lower()

        if self._settings.is_supabase_auth_configured and self._store.mode == "postgres":
            url = f"{self._settings.supabase_url.rstrip('/')}/auth/v1/token?grant_type=password"
            headers = {
                "apikey": self._settings.supabase_anon_key,
                "Content-Type": "application/json",
            }
            payload = {"email": email, "password": req.password}
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code >= 400:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid email or password.",
                )
            data = resp.json()
            supa_user = data.get("user") or {}
            user_id = supa_user.get("id")
            token = data.get("access_token") or ""
            if not user_id or not token:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid authentication response.",
                )
            profile = await self._store.get_profile_by_id(user_id)
            if profile is None:
                derived_name = (
                    (supa_user.get("user_metadata") or {}).get("name")
                    or email.split("@")[0]
                )
                profile = await self._store.upsert_profile(
                    user_id=user_id,
                    email=email,
                    name=str(derived_name),
                    role="fan",
                )
            return AuthResponse(token=token, user=profile)

        # Local / Memory mode
        profile = await self._store.verify_local_user(email=email, password=req.password)
        if profile is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password.",
            )
        token = self._mint_local_jwt(profile)
        return AuthResponse(token=token, user=profile)

    async def verify_token(self, token: str) -> UserProfile:
        """Verify JWT signature + expiry server-side, then fetch role strictly from profiles."""
        if not token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing authentication token.",
            )

        user_id: str | None = None
        email_claim: str | None = None
        name_claim: str | None = None

        # 1. Verify HS256 JWT signature + exp using SUPABASE_JWT_SECRET / effective secret
        try:
            decoded: dict[str, Any] = jwt.decode(
                token,
                self._settings.effective_jwt_secret,
                algorithms=["HS256"],
                options={"verify_aud": False, "require": ["sub", "exp"]},
            )
            user_id = str(decoded.get("sub") or "").strip() or None
            email_claim = decoded.get("email")
            user_meta = decoded.get("user_metadata") or {}
            name_claim = decoded.get("name") or (
                user_meta.get("name") if isinstance(user_meta, dict) else None
            )
        except jwt.ExpiredSignatureError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication token has expired.",
            ) from exc
        except jwt.InvalidTokenError:
            user_id = None

        # 2. Fallback: verify via Supabase Auth API if configured
        if not user_id and self._settings.is_supabase_auth_configured:
            url = f"{self._settings.supabase_url.rstrip('/')}/auth/v1/user"
            headers = {
                "apikey": self._settings.supabase_anon_key,
                "Authorization": f"Bearer {token}",
            }
            try:
                async with httpx.AsyncClient(timeout=8.0) as client:
                    resp = await client.get(url, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    user_id = str(data.get("id") or "").strip() or None
                    email_claim = data.get("email")
                    meta = data.get("user_metadata") or {}
                    name_claim = meta.get("name") if isinstance(meta, dict) else None
            except Exception as exc:
                logger.warning("Supabase Auth API fallback failed: %s", exc)

        if not user_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid authentication token.",
            )

        # ALWAYS fetch role from profiles table — NEVER trust JWT claims for role!
        profile = await self._store.get_profile_by_id(user_id)
        if profile is None:
            if self._store.mode == "postgres" and email_claim:
                profile = await self._store.upsert_profile(
                    user_id=user_id,
                    email=str(email_claim),
                    name=str(name_claim or str(email_claim).split("@")[0]),
                    role="fan",
                )
            else:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="User profile not found.",
                )
        return profile


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> UserProfile:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer authentication required.",
        )
    auth_service: AuthService = request.app.state.auth_service
    return await auth_service.verify_token(credentials.credentials)


async def require_admin(
    user: UserProfile = Depends(get_current_user),
) -> UserProfile:
    if user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required.",
        )
    return user
