# Krikbuzz Live Security Audit (`SECURITY_AUDIT.md`)

**Initial Audit:** Phase 3 (2026-12-27), Agent 4
**Re-Checks:** Phase 5 (2026-12-28) and v2 fix run T01 to T16 (2026-12-29)
**Scope:** Backend (`backend/`), Shared Contracts (`shared/`), Database & RLS (`supabase/`), Frontend (`frontend/`), Reverse Proxy (`nginx/nginx.conf`), Docker/Env (`.env.example`, `.gitignore`, `docker-compose.yml`).

---

## 1. Current Summary

- **Phase 3 findings:** 11 identified (`0` Critical, `2` High, `6` Medium, `3` Low). All 11 were patched in Phase 3. Note that `SEC-08` (per-IP WS cap `25`) was subsequently updated in T02 to `WS_MAX_CONNECTIONS_PER_IP` (default `200`).
- **v2 fix run additions (T01 to T14):** Public WS `leaderboard_update` now omits `user_id` (T10); `AUTO_CONFIRM_SIGNUPS` (server-only) maps duplicate/weak-password errors safely and keeps `role="fan"` (T09); Ask refuses predictions/opinions and verifies AI numbers against `STATS_JSON` (T05); batched commentary sends ball data only and sanitizes lines (T07); emit lock is strictly enforced (T01); predictions accept only the open over (T08).
- **Unverified checks:** Dependency audits (`pip-audit`, `npm audit`), live Gemini API smoke test (T12), Docker/Nginx runtime checks, and live Supabase/Redis tests were not run in this sandbox. See Section 5.

| Severity | Phase 3 Found | Patched | Remaining (Phase 3) |
| --- | ---: | ---: | ---: |
| Critical | 0 | 0 | 0 |
| High | 2 | 2 | 0 |
| Medium | 6 | 6 | 0 |
| Low | 3 | 3 | 0 |
| **Total** | **11** | **11** | **0** |

---

## 2. Checks Performed (Phase 3 Baseline)

### Trust Boundaries

```mermaid
flowchart LR
    Client["Untrusted Browser<br/>(no secrets or service_role)"]
    Nginx["Nginx Gateway<br/>auth 5r/s, api 30r/s<br/>ws_conn_limit 200, headers"]
    API["FastAPI Backend<br/>HS256 JWT + DB role<br/>sanitize_ws_event, emit lock"]
    Store["Postgres + Redis<br/>parameterized SQL, RLS<br/>user-keyed rate limits"]
    LLM["Gemini API<br/>ball data only, number check<br/>0 viewers = 0 calls"]

    Client --> Nginx --> API
    API --> Store
    API -.-> LLM
```

1. **Authentication & Authorization**
   - JWT decoding enforces `HS256` signature verification and required `["sub", "exp"]` claims (`backend/auth.py`). No `verify_signature=False` or `alg=none`.
   - `POST /api/auth/signup` ignores client-supplied `role` (`SignupRequest` has no `role` field and `auth.py` forces `role="fan"`).
   - `POST /api/matches/{id}/simulate` enforces `401` when unauthenticated and `403` when non-admin via server-side `profiles` lookup (`require_admin` -> `get_current_user` -> DB `profiles.role`).
   - Supabase RLS policies cover all 6 tables (`profiles`, `matches`, `balls`, `predictions`, `chat_messages`, `innings_summaries`) in `supabase/migrations/001_init.sql` (including `(SELECT auth.uid())`, `handle_new_user()` forcing `'fan'`, `prevent_role_escalation()` trigger, and `REVOKE EXECUTE` from `PUBLIC, anon, authenticated`).
   - Local/memory password hashing uses `hashlib.scrypt` (`n=2^14, r=8, p=1`) with random 16-byte salt and `hmac.compare_digest` (`backend/store.py`).

2. **AI & Prompt Injection Defense**
   - `AskRequest` and `ChatCreateRequest` enforce `max_length=500` in `shared/contracts.py`, reinforced by `_MAX_USER_INPUT_CHARS = 500` in `backend/ai_service.py`.
   - Deterministic profanity pre-filter executes before LLM moderation calls.
   - User text is sanitized (`_sanitize_user_text`) and JSON-encoded inside XML delimiters, with strict JSON object parsing (`_parse_strict_json_object`) and fail-closed rejection on malformed moderation JSON.

3. **Injection, XSS & Transport Security**
   - Parameterized SQL queries (`$1, $2, ...`) in `backend/store.py` (zero f-string / `%` / `.format()` SQL).
   - Phase 3 scan of `frontend/src/` and `frontend/public/` found 0 occurrences of `dangerouslySetInnerHTML`, `innerHTML`, `outerHTML`, `document.write`, `eval(`, `new Function`, and `javascript:` URLs.
   - `cors_origins_list` filters out literal `"*"` when paired with `allow_credentials=True` (`backend/config.py`).
   - Security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`) are set in `backend/main.py` (`security_headers_middleware`), `nginx/nginx.conf` (plus CSP), and `frontend/next.config.ts` (plus CSP).

4. **WebSocket & Rate-Limit Abuse**
   - `WS /ws?matchId=<id>&since=<seq>` validates `matchId` (`^[a-zA-Z0-9_-]{1,64}$`), `since` (`0..10_000_000`), max message frame size (`max_ws_message_bytes = 4096`), and per-IP concurrent WS limit (`ws_max_connections_per_ip`, raised from `25` to `200` in T02 and configurable via `WS_MAX_CONNECTIONS_PER_IP`).
   - Redis sliding-window chat rate limiter uses authenticated server-verified `user.id` (`rl:chat:{match_id}:{user.id}`), not spoofable IP headers.
   - Nginx rate limiting uses `$binary_remote_addr` and sets `X-Real-IP $remote_addr`, with a dedicated `auth_limit` zone (`5r/s`, `burst=10 nodelay`) on `/api/auth/`.

5. **Secrets & Logging Hygiene**
   - Phase 3 scan found 0 hardcoded API keys, JWT secrets, Supabase service-role keys, or real passwords in source files.
   - `.env` and `.env.*` (except `.env.example`) are excluded in `.gitignore`.
   - No `service_role` or server secrets appear in `frontend/`.
   - Global FastAPI unhandled exception handler returns generic `{"detail": "Internal server error."}` (HTTP 500); `backend/redis_hub.py` redacts Redis URL passwords before logging.

---

## 3. Phase 3 Findings & Patches Table

| ID | Severity | Location | Issue | Patch Applied | Status |
| --- | --- | --- | --- | --- | --- |
| SEC-03 | High | `backend/ai_service.py` | Chat moderation passed raw user text into `<user_message>` and failed open (`return True, None`) on malformed JSON. | Added `_MAX_USER_INPUT_CHARS` (500), `_sanitize_user_text()` + `json.dumps()` isolation, strict JSON schema check (`set(keys) == {"allow"}` and `bool`), and fail-closed rejection on malformed JSON. | Patched |
| SEC-04 | High | `backend/ai_service.py` | `ask_match` interpolated raw user text into `<user_question>` without neutralizing closing tags and missed common injection phrases. | Expanded `_OUT_OF_SCOPE_PATTERNS`, sanitized + JSON-encoded `<user_question>`, tightened prompt, and fell back to deterministic stats on invalid output. | Patched |
| SEC-01 | Medium | `backend/auth.py` | `sub` / `id` claim converted via `str(...)` without stripping whitespace. | Normalized `user_id` with `.strip() or None` on both HS256 JWT decode and Supabase Auth API fallback paths. | Patched |
| SEC-05 | Medium | `backend/ai_service.py` | `bool(parsed.get("grounded", True))` coerced non-empty string `"false"` to `True`. | Replaced regex extraction with `_parse_strict_json_object()` and enforced strict `isinstance(parsed.get("grounded"), bool)`. | Patched |
| SEC-06 | Medium | `backend/config.py`, `backend/main.py` | `cors_origins_list` did not filter `"*"`; direct FastAPI responses lacked security headers. | Filtered `"*"` out of `cors_origins_list` and added `security_headers_middleware` in `backend/main.py`. | Patched |
| SEC-07 | Medium | `nginx/nginx.conf`, `frontend/next.config.ts` | CSP lacked `object-src 'none'`, `frame-ancestors 'none'`, `base-uri 'self'`, `form-action 'self'`, and `Permissions-Policy`. | Added missing CSP directives and `Permissions-Policy` to `nginx/nginx.conf`; added `object-src 'none'` to `frontend/next.config.ts`. | Patched |
| SEC-08 | Medium | `backend/main.py` | WebSocket `matchId` lacked allowlist, `since` lacked bounds guard, and FastAPI lacked per-IP WS limit. | Added `_MATCH_ID_RE`, `since` range check (`0..10_000_000`), and per-IP tracker with cleanup in `finally`. Originally `25`; updated in T02 to `ws_max_connections_per_ip` (default `200`, configurable via `WS_MAX_CONNECTIONS_PER_IP`) and slot reserved before `await store.get_match(match_id)`. | Patched (updated in T02) |
| SEC-10 | Medium | `backend/main.py` | No global unhandled exception handler to prevent internal details leaking on unexpected 500s. | Added `@app.exception_handler(Exception)` logging server-side and returning generic HTTP 500 JSON. | Patched |
| SEC-02 | Low | `backend/auth.py` | Upstream Supabase signup errors forwarded directly to clients. | Logged upstream detail server-side and returned safe mapped error messages (further refined in T09). | Patched (updated in T09) |
| SEC-09 | Low | `nginx/nginx.conf` | `/api/auth/` shared the general 30 req/s API rate limit. | Added dedicated `auth_limit` (`5r/s`, `burst=10 nodelay`) on `location /api/auth/`. | Patched |
| SEC-11 | Low | `backend/redis_hub.py` | `REDIS_URL` could log embedded password. | Redacted password component via `urllib.parse.urlsplit`/`urlunsplit` prior to logging. | Patched |

---

## 4. Re-Check Updates

### Phase 5 Historical Note (2026-12-28)
- Fail-closed moderation cascades Tier 1 to Tier 2 and returns `503` when AI moderation is configured/required and unavailable or out of quota (`tests/test_phase2_safety_ai_rules.py`).
- `GET /api/health/quota` and `GET /api/admin/metrics` enforce `require_admin` (`401` unauthenticated, `403` fan, `200` admin).
- `POST /api/matches/{id}/ask` is rate-limited per user ID or trusted client IP; `POST /api/metrics/visit` is rate-limited per IP (10/min).
- `resolve_client_ip()` trusts `X-Real-IP` / `X-Forwarded-For` only when the peer IP is in `TRUSTED_PROXY_IPS`.
- Historical git history scan (`git log --all` on 2026-12-28) found 0 matches for `AIza`, `eyJhbGciOi`, `postgres://`, and `service_role` tokens.
- Historical Phase 5 note: `AuthService.signup()` previously returned `email_confirmation_required=True` with an empty token when Supabase required confirmation. In T09 (`2026-12-29`), this remains the behavior when `AUTO_CONFIRM_SIGNUPS=false` or when `SUPABASE_SERVICE_ROLE_KEY` is unset/placeholder, while `AUTO_CONFIRM_SIGNUPS=true` (new server-only default) confirms via the Admin API first.

### v2 Fix Run Updates (2026-12-29, T01 to T15)
- **T01 (Emit lock & schema migrations):** `emit_single_ball` never emits without holding `lock:simulator:emit:{match_id}` (returns `None` on contention; REST `simulate` returns `409`). Migrations `002_game_no.sql` and `003_prediction_status.sql` keep existing RLS policies in place (no new tables added; `001_init.sql` untouched).
- **T02 (Per-IP WS limit):** `ws_max_connections_per_ip` default raised from `25` to `200` (configurable via `WS_MAX_CONNECTIONS_PER_IP`, bounds `1..5000`); `backend/main.py` reserves the slot before `await store.get_match(match_id)` to close the check-then-increment race. `nginx/nginx.conf` default raised from `20` to `200`; `docker-compose.yml` validates `WS_MAX_CONNECTIONS_PER_IP` is a positive integer without leading zeros before templating it into Nginx config.
- **T05 (Ask hardening):** Word-boundary regex routing; expanded `_OUT_OF_SCOPE_PATTERNS` to refuse predictions and opinions with `grounded: false`; `Decimal` check verifies every number in AI answers exists in `STATS_JSON` (excluding `bool` and `match_id`), otherwise falls back to `deterministic_ask_answer`.
- **T07 (Batched commentary data minimization):** `generate_batch_commentary` sends structured ball fields only (no chat text, usernames, or predictions). Returned lines are stripped of control chars, flattened to one line, and capped at 220 characters (`clean_commentary_line`). Zero viewers means zero AI calls.
- **T08 (Prediction integrity):** Server accepts only `(scoreboard.open_prediction_innings, scoreboard.open_prediction_over)` and rejects completed scoreboards (`409`). Unplayed predictions are voided (`points = 0`, `status = 'void'`).
- **T09 (Signup auto-confirm & error mapping):** Server-only `AUTO_CONFIRM_SIGNUPS` (default `true`) creates users pre-confirmed via `POST {supabase_url}/auth/v1/admin/users` using `SUPABASE_SERVICE_ROLE_KEY` (never exposed in `NEXT_PUBLIC_*`), forces `app_metadata: {"role": "fan"}` and DB profile `role="fan"`, then signs in via `/auth/v1/token?grant_type=password`. Upstream errors are mapped safely: duplicate email (`409`), weak password (`400`), rate limit (`429`), other rejections (`400`), network/invalid JSON/sign-in failures (`502`). `.env` was never committed or printed.
- **T10 (Public WS leaderboard privacy):** `build_leaderboard_update_event` omits `user_id` and sets `is_self: false` on public WebSocket `leaderboard_update` events; `sanitize_ws_event` strips `user_id` and forces `is_self: False` again on both drain and live send loops. REST (`GET /api/leaderboard`, `GET /api/matches/{id}/leaderboard`) shares `sanitize_public_leaderboard_entries` and computes `is_self` server-side for authenticated requests.
- **T12 (Live Gemini smoke test):** `GEMINI_API_KEY` was never printed or logged (checked only presence, length, and placeholder status). Live calls were blocked by sandbox egress policy (`403 Forbidden`).

---

## 5. Known Gaps & Checks Not Run

### Known Code Items Noted Outside Task Scope
- **`ChatMessage` / `WsChatMessageEvent` expose `user_id`:** Observed in T10 (`backend/main.py`, `shared/contracts.py`, `shared/contracts.ts`). Not modified because T10 covered leaderboard events only.
- **`AuthService.login()` error handling:** Observed in T09 that `login()` does not yet catch `httpx.HTTPError` or malformed JSON the way `signup()` does.
- **`_all_numbers_in_stats` semantic binding:** Observed in T05 that numeric verification confirms each number exists in `STATS_JSON`, not that it is attributed to the right player (mitigated by prompt instructions and deterministic routing for common live queries).
- **CSP `'unsafe-inline'` / `'unsafe-eval'`:** Retained in `nginx/nginx.conf` and `frontend/next.config.ts` for Next.js runtime compatibility; not tightened in this run.
- **T15 Web Push / precache:** Not implemented (skipped because T12 was `NOT VERIFIED`).

### Checks Not Run / Not Verified in This Environment
| Check | Status | Notes |
| --- | --- | --- |
| `pip-audit -r backend/requirements.txt` | **NOT RUN** | Not installed in local `.venv` and outbound package install blocked in sandbox. |
| `npm audit --omit=dev` (in `frontend/`) | **NOT RUN** | Registry audit endpoint blocked (`403 Forbidden`) by sandbox network policy. |
| Real Gemini API smoke test (T12) | **NOT VERIFIED** | Outbound `POST` to `generativelanguage.googleapis.com` blocked (`403 Forbidden`); live acceptance of `gemini-3.1-flash-lite`, `gemini-3.5-flash-lite`, `gemini-helium`, and `max_output_tokens=16` moderation truncation were not verified. |
| Docker image builds & Nginx runtime templating | **NOT VERIFIED** | Docker unavailable in sandbox (`Access denied` on Docker config and `docker compose` unavailable); `nginx -t` and startup `sed` templating were not executed. |
| Live Supabase/Postgres migrations, RLS & Admin API signup | **NOT VERIFIED** | Verified with mocked `asyncpg` and `httpx` clients only (`tests/test_multiserver_integration.py` skipped). |

---

## 6. Verification Performed (This Run on `v2`)

- **Backend tests (`.\.venv\Scripts\python.exe -m pytest -q`):** **143 passed, 1 skipped** (in T14 report; `tests/test_multiserver_integration.py` skipped without live Redis/Postgres).
- **Frontend tests (`npm --prefix frontend test`):** **7 passed, 0 failed** (in T10 report; `src/lib/socketState.test.ts`).
- **Frontend build (`npm --prefix frontend run build`):** **PASS** (exit `0`, in T10 report).
- **Doc model-ID check (`tests/test_t11_rename_tier3_model.py`):** **3 passed** (re-run in T16 after updating `README.md` and `ARCHITECTURE.md`).
