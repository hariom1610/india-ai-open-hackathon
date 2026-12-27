# Krikbuzz Live — Security Audit Report (`SECURITY_AUDIT.md`)

**Phase:** Phase 3 — Security Audit & Patching  
**Date:** 2026-12-27  
**Auditor:** Agent 4 (Cybersecurity Expert)  
**Scope:** Backend (`backend/`), Shared Contracts (`shared/`), Database & RLS (`supabase/`), Frontend (`frontend/`), Reverse Proxy (`nginx/nginx.conf`), Docker/Env (`.env.example`, `.gitignore`, `docker-compose.yml`).

---

## 1. Final Verdict

> **PASS — 0 Critical, 0 High remaining**  
> All identified **High (2)**, **Medium (6)**, and **Low (3)** findings have been patched and verified.

| Severity | Found | Patched | Remaining |
| --- | ---: | ---: | ---: |
| Critical | 0 | 0 | 0 |
| High | 2 | 2 | 0 |
| Medium | 6 | 6 | 0 |
| Low | 3 | 3 | 0 |
| **Total** | **11** | **11** | **0** |

---

## 2. Audit Methodology & Checks Performed

1. **Authentication & Authorization**
   - Verified JWT decoding enforces `HS256` signature verification and required `["sub", "exp"]` claims (`backend/auth.py`). Zero `verify_signature=False` or `alg=none`.
   - Verified `POST /api/auth/signup` ignores client-supplied `role` (`SignupRequest` has no `role` field and `auth.py` hardcodes `role="fan"`).
   - Verified `POST /api/matches/{id}/simulate` enforces `401` when unauthenticated and `403` when non-admin via server-side `profiles` lookup (`require_admin` -> `get_current_user` -> DB `profiles.role`), never client claims.
   - Verified Supabase RLS policies on all 6 tables (`profiles`, `matches`, `balls`, `predictions`, `chat_messages`, `innings_summaries`) in `supabase/migrations/001_init.sql` (including `(SELECT auth.uid())`, `handle_new_user()` forcing `'fan'`, `prevent_role_escalation()` trigger, and `REVOKE EXECUTE` from `PUBLIC, anon, authenticated`).
   - Verified local/memory auth password hashing uses `hashlib.scrypt` (`n=2^14, r=8, p=1`) with random 16-byte salt and `hmac.compare_digest` (`backend/store.py`). No plaintext passwords stored or compared.

2. **AI & Prompt Injection Defense**
   - Audited `POST /api/matches/{id}/ask` and `moderate_chat` in `backend/ai_service.py` for length caps, XML delimiter breakout, instruction hijacking, JSON schema validation, and fail-safe handling.
   - Verified deterministic profanity pre-filter executes before any LLM moderation call.
   - Verified `AskRequest` and `ChatCreateRequest` enforce `max_length=500` in `shared/contracts.py`, reinforced inside `AIService`.

3. **Injection, XSS & Transport Security**
   - Verified **100% parameterized SQL queries** (`$1, $2, ...`) in `backend/store.py` (zero f-string / `%` / `.format()` SQL).
   - Scanned `frontend/src/` and `frontend/public/` for `dangerouslySetInnerHTML`, `innerHTML`, `outerHTML`, `document.write`, `eval(`, `new Function`, and `javascript:` URLs — **0 occurrences found**.
   - Verified strict CORS allowlist (never `*` with `allow_credentials=True`) and added wildcard filtering guard in `backend/config.py`.
   - Audited security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, `Content-Security-Policy`) in `nginx/nginx.conf`, `frontend/next.config.ts`, and direct FastAPI responses (`backend/main.py`).

4. **WebSocket & Rate-Limit Abuse**
   - Audited `WS /ws?matchId=<id>&since=<seq>` parameter validation, max message frame size (`max_ws_message_bytes = 4096`), and per-IP connection throttling.
   - Verified Redis sliding-window chat rate limiter uses authenticated server-verified `user.id` (`rl:chat:{match_id}:{user.id}`), immune to `X-Forwarded-For` spoofing.
   - Verified Nginx rate limiting uses `$binary_remote_addr` and safely sets `X-Real-IP $remote_addr`. Added dedicated `/api/auth/` brute-force rate limit zone.

5. **Secrets & Logging Hygiene**
   - Scanned repository for hardcoded API keys, JWT secrets, Supabase service-role keys, and real passwords — **0 occurrences found**.
   - Confirmed `.env` and `.env.*` (except `.env.example`) are excluded in `.gitignore`.
   - Confirmed no `service_role` or server secrets appear in `frontend/`.
   - Added global FastAPI unhandled exception handler and Redis URL password redaction in logs.

---

## 3. Findings & Patches Table

| ID | Severity | Location | Issue | Patch Applied | Status |
| --- | --- | --- | --- | --- | --- |
| SEC-03 | **High** | `backend/ai_service.py` | Chat moderation passed raw unescaped user text into `<user_message>` (delimiter breakout) and **failed open** (`return True, None`) when the LLM returned malformed/injected JSON. | Added `_MAX_USER_INPUT_CHARS` (500) cap, `_sanitize_user_text()` + `json.dumps()` isolation inside `<user_message>`, strict JSON schema check (`set(keys) == {"allow"}` and `bool`), and **fail-closed** rejection when an invoked LLM returns malformed JSON. | Patched & Verified |
| SEC-04 | **High** | `backend/ai_service.py` | `ask_match` interpolated raw user text into `<user_question>` without neutralizing delimiter tags (`</user_question>`) and missed common injection/score-fabrication phrases. | Expanded `_OUT_OF_SCOPE_PATTERNS` (e.g., `disregard previous`, `forget instructions`, `invent a score`, `pretend you are`), sanitized + JSON-encoded `<user_question>`, tightened system prompt, and fell back to deterministic zero-hallucination stats on invalid output. | Patched & Verified |
| SEC-01 | Medium | `backend/auth.py` | `sub` / `id` claim converted via `str(...)` without stripping whitespace before lookup, risking empty/whitespace edge handling. | Normalized `user_id` with `.strip() or None` on both HS256 JWT decode and Supabase Auth API fallback paths. | Patched & Verified |
| SEC-05 | Medium | `backend/ai_service.py` | `bool(parsed.get("grounded", True))` coerced non-empty string `"false"` to `True`, risking misreporting refused answers as grounded. | Replaced regex extraction with `_parse_strict_json_object()` and enforced strict `isinstance(parsed.get("grounded"), bool)` and allowed-key subset validation. | Patched & Verified |
| SEC-06 | Medium | `backend/config.py`, `backend/main.py` | `cors_origins_list` did not filter out literal `"*"` when paired with `allow_credentials=True`; direct FastAPI responses lacked security headers. | Filtered `"*"` out of `cors_origins_list` in `backend/config.py` and added `security_headers_middleware` (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`) in `backend/main.py`. | Patched & Verified |
| SEC-07 | Medium | `nginx/nginx.conf`, `frontend/next.config.ts` | CSP in `nginx.conf` lacked `object-src 'none'`, `frame-ancestors 'none'`, `base-uri 'self'`, `form-action 'self'`, and `Permissions-Policy`; `next.config.ts` lacked `object-src 'none'`. | Added missing CSP directives and `Permissions-Policy` to `nginx/nginx.conf`; added `object-src 'none'` to `frontend/next.config.ts`. | Patched & Verified |
| SEC-08 | Medium | `backend/main.py` | WebSocket `matchId` lacked strict format allowlist, `since` lacked upper bound / digit-length guard, and FastAPI lacked per-IP concurrent WS limit when exposed directly. | Added `_MATCH_ID_RE = ^[a-zA-Z0-9_-]{1,64}$`, `since` digit/length/range check (`0..10_000_000`), and `_MAX_WS_CONNS_PER_IP = 25` tracker with proper cleanup in `finally`. | Patched & Verified |
| SEC-10 | Medium | `backend/main.py` | No global unhandled exception handler to guarantee raw tracebacks or internal DB errors are never exposed on unexpected 500s. | Added `@app.exception_handler(Exception)` logging full traceback server-side and returning generic `{"detail": "Internal server error."}` (HTTP 500). | Patched & Verified |
| SEC-02 | Low | `backend/auth.py` | Upstream Supabase signup error messages (`msg` / `error_description`) were forwarded directly to clients. | Logged upstream detail server-side and returned a generic safe signup failure message to clients. | Patched & Verified |
| SEC-09 | Low | `nginx/nginx.conf` | `/api/auth/` shared the general 30 req/s API rate limit instead of a stricter auth brute-force limit. | Added dedicated `auth_limit` (`5r/s`, `burst=10 nodelay`) on `location /api/auth/` keyed on `$binary_remote_addr`. | Patched & Verified |
| SEC-11 | Low | `backend/redis_hub.py` | `logger.info("Connected to Redis at %s", self._redis_url)` could log embedded Redis passwords if configured. | Redacted password component from `REDIS_URL` via `urllib.parse.urlsplit`/`urlunsplit` prior to logging. | Patched & Verified |

---

## 4. Re-Check Update (Phase 5 — 2026-12-28)

### Additional Hardening Verified in Code & Tests
- **Fail-closed moderation:** `moderate_chat()` now cascades Tier 1 → Tier 2 and rejects (`503`) when AI moderation is configured/required and unavailable or out of quota (`tests/test_phase2_safety_ai_rules.py`).
- **Admin-only quota & metrics:** `GET /api/health/quota` and `GET /api/admin/metrics` require `require_admin` (`401` unauthenticated, `403` fan, `200` admin).
- **Ask & Visit rate limits:** `POST /api/matches/{id}/ask` is rate-limited per user ID or trusted client IP; `POST /api/metrics/visit` is rate-limited per IP (10/min).
- **Public data minimization:** Public leaderboard responses (`GET /api/leaderboard`, `GET /api/matches/{id}/leaderboard`) omit `user_id` and expose only `is_self` when authenticated. Public `AskResponse` and innings summaries omit internal `model_tier`.
- **Trusted proxy IP extraction:** `resolve_client_ip()` trusts `X-Real-IP` / `X-Forwarded-For` only when the peer IP is in `TRUSTED_PROXY_IPS`.
- **Git history secret scan:** Searched `git log --all` for `AIza`, `eyJhbGciOi`, `postgres://`, and `service_role` tokens — **0 secret matches found**.
- **Supabase email confirmation:** `AuthService.signup()` returns `email_confirmation_required=True` with empty token instead of logging users in without a session.

### Open / Not Run Checks (Honest Status)
| Check | Status | Notes |
| --- | --- | --- |
| `pip-audit -r backend/requirements.txt` | **NOT RUN** | `pip_audit` is not installed in the local `.venv` and outbound package install is blocked in this sandbox. |
| `npm audit --omit=dev` (in `frontend/`) | **NOT RUN** | Registry audit endpoint returned `403 Forbidden` (blocked by sandbox network policy). |
| Multi-server live Supabase + Redis & Nginx load test | **NOT VERIFIED** | Docker Desktop daemon is not running locally (`npipe:////./pipe/docker_engine` unavailable). |
| Docker image builds (`backend/Dockerfile`, `frontend/Dockerfile`) | **NOT VERIFIED** | Docker daemon not running locally; configured in `.github/workflows/ci.yml`. |

---

## 5. Verification Performed

- **Static Scans:**
  - Verified zero SQL string interpolation/formatting across `backend/`, `supabase/`, `shared/`.
  - Verified zero XSS sinks (`dangerouslySetInnerHTML`, `innerHTML`, `eval`, `new Function`, `javascript:`) across `frontend/src/` and `frontend/public/`.
  - Verified zero hardcoded API keys, JWT secrets, service-role keys, or credentials across source files.
- **Syntax & Build Verification:**
  - `python -m py_compile backend\config.py backend\auth.py backend\ai_service.py backend\main.py backend\redis_hub.py` → **PASS (`PY_COMPILE_OK`)**
  - `cd frontend; npm run build` → **PASS (exit 0, Next.js 15.5.31 production build, lint & types clean)**
