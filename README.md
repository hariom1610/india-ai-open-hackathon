# Krikbuzz Live

A mobile-first, real-time cricket match centre. It streams live balls over WebSocket with sequence-based catch-up, runs over-by-over predictions, moderates fan chat, and answers match questions using deterministic stats with an optional Gemini layer.

Built for the **India AI Open Hackathon**.

---

## Features

- **Always-Live `demo` Match & Ball Feed:** The match ID stays `demo` forever. Each restart increments `game_no` while `seq` keeps rising across games, with no `match_switch` event. The backend keeps the last 5 games and prunes older ones. Scoreboard, stats, Ask, and prediction locks are scoped to the current game only. Mid-over chase wins stop the innings immediately at the target (`MatchSimCursor`), and the striker mark tracks odd runs, over ends, wickets, and incoming batters before they face a ball.
- **Reconnect Catch-Up:** Every delivery gets a strictly increasing integer `seq`. Connecting with `since=0` replays the current game only; connecting with `since>0` replays all retained deliveries after `since` in order before live balls resume. The frontend clears the feed when `game_no` advances while keeping its `seq` cursor.
- **Next-Over Predictions & Leaderboard:** Fans predict the server's single open over (`0-5`, `6-10`, or `11+` runs). The `+1`/`+2` future-over buttons are removed, and the server rejects non-open overs (`409`). Scoring is `10` exact, `3` adjacent, `0` miss. Unplayed predictions when an innings or game ends are voided with `0 pts` (`status = 'void'`). Public WebSocket `leaderboard_update` events omit `user_id` and set `is_self: false`; signed-in clients refetch authenticated REST to keep the `"You"` highlight.
- **Moderated Fan Chat:** Authenticated chat with server-side RBAC (`fan` or `admin`), Redis sliding-window rate limiting (`5` per `10s`), profanity filtering, and fail-closed AI moderation when enabled.
- **Ask the Match (Text or Voice):** Uses word-boundary matching (so `"scorer"` does not match `"score"`), covers both innings of the current game and all batters and bowlers (not only the top 5), and refuses predictions and opinions with `grounded: false`. When an AI answer is returned, every number is checked against `STATS_JSON` using `Decimal` equality; any unverified number falls back to the deterministic answer.
- **Template + Batched AI Commentary:** Every ball gets a template line immediately and never waits on AI. When an over or innings ends (and at least one viewer is connected), one batched AI call runs using ball data only and pushes `commentary_update` events keyed by `seq`. Invalid or missing entries keep the template line. Zero viewers means zero AI calls.
- **Viewer Presence Heartbeat:** Each open WebSocket refreshes viewer presence every `20s` with a `60s` TTL and removes it on close, keeping AI active while someone is watching and stopping AI when nobody is connected.
- **Browser Wicket Alerts & Partial Offline Support:** Opt-in wicket alerts fire via the Web Notifications API while the tab is open. The service worker caches the app shell (`/`, `/manifest.json`, icons) and visited static assets, and `offlineCache.ts` saves the scoreboard and last 50 balls of the current game. Background Web Push (tab closed) and install-time precaching of built JS/CSS assets are not built yet.

---

## How It Works

```mermaid
flowchart LR
    Fan["Fan on Phone or Laptop<br/>(Scoreboard, Chat, Voice Q&A)"]
    Gate["Nginx Gateway<br/>Least-conn LB & WS limits"]
    Desk["API Servers (api-1 & api-2)<br/>FastAPI replicas"]
    Radio["Redis<br/>Pub/Sub, Locks & Rate Limits"]
    Vault["Supabase Postgres + Auth<br/>Balls, predictions & roles"]
    Analyst["Gemini AI (3 Tiers)<br/>Quota guard + deterministic fallback"]

    Fan <-->|"REST & WebSocket"| Gate
    Gate <--> Desk
    Desk <-->|"1 sub/match fan-out"| Radio
    Desk <-->|"Permanent record"| Vault
    Desk -.->|"Batched post-over / Q&A"| Analyst
```

- **Nginx** distributes HTTP and WebSocket traffic across `api-1` and `api-2`. Production `nginx/nginx.conf` defaults `limit_conn ws_conn_limit` to `200` per IP, and `docker-compose.yml` templates it from `WS_MAX_CONNECTIONS_PER_IP`.
- **Redis** provides a single Pub/Sub subscription per match per server fanned out in memory to local sockets, sliding-window rate limits, viewer presence sorted sets, and distributed locks (`lock:simulator:demo` and `lock:simulator:emit:demo`) so only one server emits a ball at a time.
- **Supabase (PostgreSQL + Auth)** stores matches, balls, predictions, chat, innings summaries, and user profiles with RLS enabled. `seq` is allocated atomically in Postgres across servers.
- **Gemini AI** runs behind a 3-tier `LLMRateLimiter` (`gemini-3.1-flash-lite`, `gemini-3.5-flash-lite`, `gemini-helium`). With `0` viewers, commentary and summary AI calls are skipped completely.

### Life of a Ball and an Over

```mermaid
flowchart LR
    Sim["Simulator (every 2.0s)<br/>holds emit lock"]
    DB["Save ball to Postgres<br/>atomic seq, current game_no"]
    Live["Broadcast ball event<br/>with template commentary"]
    Check{"Over or innings<br/>ended?"}
    Settle["Settle or void<br/>predictions (always)"]
    Viewers{"Any viewers<br/>connected?"}
    AI["1 batched AI call<br/>ball data only"]
    Patch["Push commentary_update<br/>for each valid seq"]
    Keep["Keep template lines<br/>0 AI calls"]

    Sim --> DB --> Live --> Check
    Check -- "No" --> Keep
    Check -- "Yes" --> Settle
    Check -- "Yes" --> Viewers
    Viewers -- "Yes" --> AI --> Patch
    Viewers -- "No" --> Keep
```

See [ARCHITECTURE.md](./ARCHITECTURE.md) for the replay flow, caching details, AI grounding rules, and scaling bottlenecks.

---

## Stack

| Layer | Technology | Notes |
|---|---|---|
| Frontend | Next.js 15 (App Router), TypeScript, Tailwind CSS v4, Motion-Primitives, Service Worker | Single light theme (`#F7F5EF`), Web Speech input, open-tab wicket notifications, current-game offline snapshot |
| Backend | FastAPI (Python), Pydantic v2, async WebSockets | Stateless replicas (`api-1`, `api-2`), `CurrentGameBallCache`, incremental O(N) replay scoreboard |
| Proxy & Real-Time | Nginx (`least_conn`), Redis Pub/Sub & distributed locks | Per-match Redis fan-out, `WS_MAX_CONNECTIONS_PER_IP=200` default |
| Database & Auth | Supabase PostgreSQL (RLS) + Supabase Auth | Migrations `001_init.sql`, `002_game_no.sql`, `003_prediction_status.sql`; `AUTO_CONFIRM_SIGNUPS=true` default via Admin API |
| AI & Quotas | 3-tier `LLMRateLimiter` (`gemini-3.1-flash-lite`, `gemini-3.5-flash-lite`, `gemini-helium`) | Atomic RPM/TPM/RPD checks, daily RPD persisted in Postgres, deterministic fallbacks |

---

## Running Locally

### Option 1: Docker Compose

1. Copy `.env.example` to `.env` and fill in your values:
   ```bash
   cp .env.example .env
   ```
   Required for full Supabase/Postgres mode: `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_JWT_SECRET`, `DATABASE_URL`, `GEMINI_API_KEY`, `ADMIN_EMAIL`, and `ADMIN_PASSWORD`.
   Key defaults:
   - `BIG_MODEL_NAME=gemini-helium` (update your own `.env` if it still has an older value)
   - `AUTO_CONFIRM_SIGNUPS=true` (server-only, never expose via `NEXT_PUBLIC_*`)
   - `WS_MAX_CONNECTIONS_PER_IP=200`
   - `SIMULATOR_AUTO_START=true`
   - `SIMULATOR_INTERVAL_SECONDS=2.0`

2. Apply the SQL migrations in order in your Supabase SQL Editor (`002` and `003` are idempotent and safe to run twice):
   - `supabase/migrations/001_init.sql`
   - `supabase/migrations/002_game_no.sql`
   - `supabase/migrations/003_prediction_status.sql`

3. Seed the demo match and admin account:
   ```bash
   python supabase/seed.py
   ```

4. Start Redis, `api-1`, `api-2`, Nginx, and the frontend:
   ```bash
   docker compose up --build
   ```
   - App, API & WebSocket gateway (Nginx): `http://localhost:8080`
   - Health check: `http://localhost:8080/api/health`
   - AI quota dashboard (admin only): `http://localhost:8080/api/health/quota`
   - Simulator auto-starts by default at `2.0s` intervals in both code and Docker Compose. Because of the viewer presence guard (T06 + T07), zero viewers means zero commentary or summary AI calls.

### Option 2: Direct Local Run (No Docker or Cloud DB)

If `DATABASE_URL` and `REDIS_URL` are not set, the backend falls back to in-memory storage and hub with the same behavior:

```powershell
# Backend
python -m venv .venv
.\.venv\Scripts\pip install -r backend\requirements.txt
.\.venv\Scripts\uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload

# Frontend (separate terminal)
cd frontend
npm install
npm run dev
```

---

## Verification Status (This Run on `v2`)

### Verified Locally

- **Backend tests (`.\.venv\Scripts\python.exe -m pytest -q`):** **143 passed, 1 skipped** (in-memory/fallback mode, mocked Supabase/Redis/AI where needed).
  - Covers contract sync (`shared/contracts.py` vs `shared/contracts.ts`), permanent `demo` with `game_no` and 5-game retention (T01), `WS_MAX_CONNECTIONS_PER_IP` default `200` and 60 concurrent clients on local `uvicorn` (T02), mid-over chase termination (T03), striker mark tracking (T04), Ask word boundaries, both innings, all players, refusals, and numeric grounding (T05), 20s/60s viewer heartbeat (T06), batched per-over commentary with zero-viewer guard (T07), open-over-only predictions and voiding unplayed overs (T08), `AUTO_CONFIRM_SIGNUPS` and safe error mapping (T09), public WS leaderboard `user_id` stripping (T10), `gemini-helium` default and no bare model ID in repo docs/code (T11), per-match Redis fan-out, current-game ball cache with version guard, incremental O(N) replay scoreboard, and 50 clients with 10 reconnecting on local `uvicorn` (T13), and auto-start defaults at `2.0s` with zero-viewer AI guard (T14).
  - Skipped: `tests/test_multiserver_integration.py` (1 skipped) because live `REDIS_URL` and `TEST_DATABASE_URL` are not configured in this sandbox.
- **Frontend tests (`npm --prefix frontend test`):** **7 passed, 0 failed** (`src/lib/socketState.test.ts`). No JSX/DOM component test runner is configured.
- **Frontend build (`npm --prefix frontend run build`):** Exited `0` (verified in T10; `/` 69.6 kB, First Load JS 172 kB).

### Not Verified / Skipped in This Run

- **Real AI smoke test (T12): NOT VERIFIED.** Outbound HTTPS `POST` requests to `generativelanguage.googleapis.com` were blocked by sandbox egress policy (`403 Forbidden`). Live model acceptance (including `gemini-helium`), JSON formatting, and moderation output token behavior (`max_output_tokens=16`) were not tested against the live Gemini API.
- **Docker Compose, Nginx & Live Load Test: NOT VERIFIED.** Docker could not run in this sandbox (`Access denied` on Docker config and `docker compose` unavailable). The 60-client (T02) and 50-client / 10-reconnect (T13) WebSocket tests ran directly against local `uvicorn`, not through Nginx, Redis, Postgres, or a deployed URL. Earlier latency spread numbers from outside this run were removed because they were not measured on Docker/Nginx or a live setup.
- **Live Supabase / Postgres Migrations & Auth: NOT VERIFIED.** `002_game_no.sql`, `003_prediction_status.sql`, and `AUTO_CONFIRM_SIGNUPS` Admin API calls were tested via mocked `asyncpg` and `httpx` clients only.
- **Bonus Web Push & Install-Time Asset Precaching (T15): SKIPPED / NOT IMPLEMENTED.** Skipped per plan because T12 is `NOT VERIFIED`.

### Security Audit

See [SECURITY_AUDIT.md](./SECURITY_AUDIT.md) for the historical Phase 3 findings, v2 hardening updates (T01 to T14), and checks that were not run in this sandbox (`pip-audit`, `npm audit`, Docker/Nginx, live Gemini).

---

## Repository Layout

```text
.
├── backend/         # FastAPI app, auth, Redis fan-out hub, ball cache, AI service, simulator, quota limiter
├── frontend/        # Next.js 15 app (scoreboard, predictions, chat, voice Q&A, offline snapshot)
├── nginx/           # Reverse proxy config (default ws_conn_limit 200) and load-test config
├── shared/          # Locked REST & WebSocket contracts (Pydantic + TypeScript)
├── supabase/        # Migrations (001_init, 002_game_no, 003_prediction_status) & demo seeder
├── tests/           # Automated test suite + WebSocket load/replay script (load_test_ws.py)
├── ARCHITECTURE.md  # System flow, replay ordering, AI grounding, and scaling limits
└── SECURITY_AUDIT.md
```

---

## API Summary

| Endpoint | Purpose |
|---|---|
| `GET /api/health` | Liveness check (`{"status":"ok"}`) |
| `GET /api/health/quota` | Remaining RPM/TPM/RPD across all 3 AI tiers (admin only) |
| `POST /api/auth/signup` | Creates a `fan` account (`AUTO_CONFIRM_SIGNUPS=true` confirms via Admin API and returns a token) |
| `POST /api/auth/login` | Authenticates and returns `{token, user}` |
| `GET /api/matches` | Lists matches (always includes `id: "demo"`) |
| `GET /api/matches/:id/balls?since=<seq>` | Returns every retained ball after `seq` |
| `GET /api/matches/:id/scoreboard` | Current-game scoreboard |
| `GET /api/matches/:id/summaries` | Current-game innings summaries |
| `WS /ws?matchId=<id>&since=<seq>` | Live ball stream (`since=0`: current game; `since>0`: retained history after `since`) |
| `POST /api/matches/:id/predictions` | Submits a prediction (`0-5`, `6-10`, `11+`) for the open innings and over only |
| `GET /api/matches/:id/predictions/me` | Current user's predictions for the current game |
| `GET /api/matches/:id/leaderboard` | Current-game leaderboard (`user_id` omitted; `is_self` set when signed in) |
| `GET /api/leaderboard` | All-time retained leaderboard (`user_id` omitted; `is_self` set when signed in) |
| `POST /api/matches/:id/chat` | Posts fan chat (`429` rate limit, `422` blocked, `503` moderation unavailable) |
| `POST /api/matches/:id/ask` | Match Q&A grounded in current-game stats |
| `POST /api/matches/:id/simulate` | Admin-only manual ball trigger (`401`/`403` for non-admins, `409` if emit lock busy) |
| `POST /api/metrics/visit` | Privacy-minimal visit counter (IP rate-limited) |
| `GET /api/admin/metrics` | Visit metrics (admin only) |

---

## Not Built Yet

- **VAPID Web Push & install-time asset precaching (T15 bonus):** Skipped because T12 was not verified. Current wicket alerts work only while the tab is open, and offline mode relies on the app shell plus visited static assets and the current-game snapshot (`localStorage`/IndexedDB, last 50 balls).
- **Multi-match selector:** Browse multiple live, upcoming, and completed matches backed by `GET /api/matches` with per-match routes.
- **External live-score provider:** Plug a licensed cricket feed into `StoreProtocol` and the `Ball` contract.
- **Match moment sharing:** Share cards for wickets, milestones, and results.
