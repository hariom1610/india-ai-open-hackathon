"""Idempotent seed script for Krikbuzz Live.

Ensures:
1. The 'demo' match (India vs Australia) exists in public.matches.
2. The admin user defined by ADMIN_EMAIL / ADMIN_PASSWORD exists in Supabase Auth
   (via the Auth Admin API) and has role='admin' in public.profiles.

Usage:
    python supabase/seed.py

Required environment variables (or .env file at repo root):
    SUPABASE_URL
    SUPABASE_SERVICE_ROLE_KEY
    ADMIN_EMAIL
    ADMIN_PASSWORD
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


def _load_dotenv_if_present() -> None:
    """Lightweight .env loader (does not overwrite existing env vars)."""
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def _http_json(
    method: str,
    url: str,
    service_role_key: str,
    payload: dict[str, Any] | list[dict[str, Any]] | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    headers = {
        "apikey": service_role_key,
        "Authorization": f"Bearer {service_role_key}",
        "Content-Type": "application/json",
    }
    if extra_headers:
        headers.update(extra_headers)

    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)

    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            body = {"raw": raw}
        return exc.code, body


def ensure_demo_match(supabase_url: str, service_role_key: str) -> None:
    """Idempotently insert the 'demo' match via PostgREST."""
    url = f"{supabase_url}/rest/v1/matches?on_conflict=id"
    payload = {
        "id": "demo",
        "team_a": "India",
        "team_b": "Australia",
        "status": "live",
        "current_innings": 1,
    }
    status, body = _http_json(
        "POST",
        url,
        service_role_key,
        payload=payload,
        extra_headers={"Prefer": "resolution=ignore-duplicates,return=minimal"},
    )
    if status not in (200, 201, 204):
        raise RuntimeError(f"Failed to seed demo match (HTTP {status}): {body}")
    print("[ok] Match 'demo' ensured (India vs Australia).")


def _find_user_id_by_email(
    supabase_url: str, service_role_key: str, email: str
) -> str | None:
    """Paginate through Supabase Auth admin users to find an existing email."""
    page = 1
    per_page = 100
    target = email.lower()

    while True:
        query = urllib.parse.urlencode({"page": page, "per_page": per_page})
        url = f"{supabase_url}/auth/v1/admin/users?{query}"
        status, body = _http_json("GET", url, service_role_key)
        if status != 200:
            raise RuntimeError(
                f"Failed to list auth users (HTTP {status}): {body}"
            )
        users = body.get("users", []) if isinstance(body, dict) else []
        for user in users:
            if str(user.get("email", "")).lower() == target:
                return str(user["id"])
        if len(users) < per_page:
            return None
        page += 1


def ensure_admin_user(
    supabase_url: str,
    service_role_key: str,
    admin_email: str,
    admin_password: str,
    admin_name: str = "Krikbuzz Admin",
) -> None:
    """Idempotently ensure the admin user exists in Auth and has role='admin'."""
    normalized_email = admin_email.strip().lower()
    user_id = _find_user_id_by_email(supabase_url, service_role_key, normalized_email)

    if user_id is None:
        create_url = f"{supabase_url}/auth/v1/admin/users"
        status, body = _http_json(
            "POST",
            create_url,
            service_role_key,
            payload={
                "email": normalized_email,
                "password": admin_password,
                "email_confirm": True,
                "user_metadata": {"name": admin_name},
            },
        )
        if status in (200, 201) and isinstance(body, dict):
            user_id = str(body.get("id") or body.get("user", {}).get("id", ""))
            print(f"[ok] Created admin auth user: {normalized_email}")
        elif status == 422:
            # Handle race condition where user already exists
            user_id = _find_user_id_by_email(
                supabase_url, service_role_key, normalized_email
            )
        else:
            raise RuntimeError(
                f"Failed to create admin user (HTTP {status}): {body}"
            )

    if not user_id:
        raise RuntimeError(f"Could not resolve user ID for admin: {normalized_email}")

    # Upsert profile row with role='admin' using service_role privileges
    profile_url = f"{supabase_url}/rest/v1/profiles?on_conflict=id"
    status, body = _http_json(
        "POST",
        profile_url,
        service_role_key,
        payload={
            "id": user_id,
            "email": normalized_email,
            "name": admin_name,
            "role": "admin",
        },
        extra_headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
    )
    if status not in (200, 201, 204):
        raise RuntimeError(f"Failed to upsert admin profile (HTTP {status}): {body}")
    print(f"[ok] Profile role='admin' ensured for: {normalized_email}")


def main() -> int:
    _load_dotenv_if_present()
    try:
        supabase_url = _require_env("SUPABASE_URL").rstrip("/")
        service_role_key = _require_env("SUPABASE_SERVICE_ROLE_KEY")
        admin_email = _require_env("ADMIN_EMAIL")
        admin_password = _require_env("ADMIN_PASSWORD")
    except RuntimeError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1

    try:
        ensure_demo_match(supabase_url, service_role_key)
        ensure_admin_user(supabase_url, service_role_key, admin_email, admin_password)
    except Exception as exc:  # noqa: BLE001
        print(f"[error] Seed failed: {exc}", file=sys.stderr)
        return 1

    print("[done] Krikbuzz Live seed completed successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
