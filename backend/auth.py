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


def _parse_json_dict(resp: httpx.Response) -> dict[str, Any] | None:
    try:
        data = resp.json()
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _map_supabase_signup_error(resp: httpx.Response, *, context: str) -> HTTPException:
    """Map Supabase Auth signup/admin errors to safe client-facing responses."""
    body = _parse_json_dict(resp) or {}
    error_code = str(body.get("error_code") or body.get("error") or "").strip().lower()
    raw_msg = (
        body.get("msg")
        or body.get("error_description")
        or body.get("message")
        or ""
    )
    upstream_msg = str(raw_msg).strip().replace("\r", " ").replace("\n", " ")
    msg_lower = upstream_msg.lower()

    if error_code or upstream_msg:
        logger.warning(
            "Supabase %s rejected (%s, code=%s): %s",
            context,
            resp.status_code,
            error_code[:64],
            upstream_msg[:200],
        )
    else:
        logger.warning("Supabase %s rejected (%s).", context, resp.status_code)

    is_duplicate = (
        resp.status_code == status.HTTP_409_CONFLICT
        or error_code in {"email_exists", "user_already_exists"}
        or "already registered" in msg_lower
        or "already exists" in msg_lower
        or "email_exists" in msg_lower
        or "duplicate" in msg_lower
    )
    if is_duplicate:
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    is_weak_password = (
        error_code == "weak_password"
        or "weak_password" in msg_lower
        or (
            "password" in msg_lower
            and any(
                marker in msg_lower
                for marker in (
                    "weak",
                    "at least",
                    "too short",
                    "strength",
                    "easy to guess",
                    "characters",
                )
            )
        )
    )
    if is_weak_password:
        return HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password does not meet security requirements. Please choose a stronger password.",
        )

    if resp.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
        return HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many signup attempts. Please try again later.",
        )

    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Signup failed. Please check your details and try again.",
    )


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
            base_url = self._settings.supabase_url.strip().rstrip("/")
            anon_key = self._settings.supabase_anon_key.strip()

            if (
                self._settings.auto_confirm_signups
                and self._settings.is_supabase_service_role_configured
            ):
                service_key = self._settings.supabase_service_role_key.strip()
                admin_url = f"{base_url}/auth/v1/admin/users"
                admin_headers = {
                    "apikey": service_key,
                    "Authorization": f"Bearer {service_key}",
                    "Content-Type": "application/json",
                }
                # SECURITY: Never forward client-supplied role or metadata.
                # Keep user_metadata free of authorization claims; force fan role.
                admin_payload = {
                    "email": email,
                    "password": req.password,
                    "email_confirm": True,
                    "user_metadata": {"name": name},
                    "app_metadata": {"role": "fan"},
                }
                token_url = f"{base_url}/auth/v1/token?grant_type=password"
                token_headers = {
                    "apikey": anon_key,
                    "Content-Type": "application/json",
                }
                token_payload = {"email": email, "password": req.password}

                try:
                    async with httpx.AsyncClient(timeout=10.0) as client:
                        admin_resp = await client.post(
                            admin_url, headers=admin_headers, json=admin_payload
                        )
                        if admin_resp.status_code >= 400:
                            raise _map_supabase_signup_error(
                                admin_resp, context="admin signup"
                            )
                        admin_data = _parse_json_dict(admin_resp)
                        if admin_data is None:
                            logger.warning("Supabase admin signup returned invalid JSON.")
                            raise HTTPException(
                                status_code=status.HTTP_502_BAD_GATEWAY,
                                detail="Authentication service returned an invalid response.",
                            )
                        nested_user = admin_data.get("user")
                        user_id = str(
                            admin_data.get("id")
                            or (
                                nested_user.get("id")
                                if isinstance(nested_user, dict)
                                else ""
                            )
                            or ""
                        ).strip()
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

                        token_resp = await client.post(
                            token_url, headers=token_headers, json=token_payload
                        )
                except HTTPException:
                    raise
                except httpx.HTTPError as exc:
                    logger.warning(
                        "Supabase auto-confirm signup request failed: %s",
                        type(exc).__name__,
                    )
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail="Authentication service is temporarily unavailable. Please try again.",
                    ) from exc

                if token_resp.status_code >= 400:
                    logger.warning(
                        "Supabase post-signup sign-in rejected (%s).",
                        token_resp.status_code,
                    )
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail="Account created, but automatic sign-in failed. Please try signing in.",
                    )
                token_data = _parse_json_dict(token_resp)
                token = str((token_data or {}).get("access_token") or "")
                if not token:
                    logger.warning("Supabase post-signup sign-in missing access_token.")
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail="Account created, but automatic sign-in failed. Please try signing in.",
                    )
                return AuthResponse(token=token, user=db_profile or profile)

            if self._settings.auto_confirm_signups:
                logger.warning(
                    "AUTO_CONFIRM_SIGNUPS is enabled, but SUPABASE_SERVICE_ROLE_KEY is not configured; falling back to standard signup."
                )

            url = f"{base_url}/auth/v1/signup"
            headers = {
                "apikey": anon_key,
                "Content-Type": "application/json",
            }
            payload = {
                "email": email,
                "password": req.password,
                "data": {"name": name},
            }
            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.post(url, headers=headers, json=payload)
            except httpx.HTTPError as exc:
                logger.warning("Supabase signup request failed: %s", type(exc).__name__)
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Authentication service is temporarily unavailable. Please try again.",
                ) from exc
            if resp.status_code >= 400:
                raise _map_supabase_signup_error(resp, context="signup")

            data = _parse_json_dict(resp)
            if data is None:
                logger.warning("Supabase signup returned invalid JSON.")
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Authentication service returned an invalid response.",
                )
            nested_user = data.get("user")
            supa_user = (
                nested_user
                if isinstance(nested_user, dict)
                else (data if data.get("id") else {})
            )
            user_id = str(supa_user.get("id") or "").strip()
            token = str(data.get("access_token") or "")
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
