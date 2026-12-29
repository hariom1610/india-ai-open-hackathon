# Krikbuzz Live

A mobile-first, real-time cricket match centre that keeps fans glued to every ball — even on flaky mobile data. It streams live scores without missing a delivery, runs over-by-over prediction games, moderates fan chat on the fly, and lets you ask questions about the match by typing or speaking — without ever making up a stat.

Built for the **India AI Open Hackathon**.

---

## What It Feels Like to Use

Imagine sitting on a train watching a tense T20 chase. Your signal drops for ten seconds. When it comes back, you don't refresh and hope for the best — Krikbuzz Live quietly fills in the exact balls you missed, in order, with zero duplicates. You didn't miss a wicket, and you can even opt in for browser alerts the moment one falls.

- **Live Scoreboard & Ball Feed** — Exact runs, wickets, legal-only overs, and run rate, updated the instant a ball is bowled.
- **Over Predictions & Leaderboard** — Guess the next over (`0-5`, `6-10`, or `11+` runs). Picks lock automatically once the over starts, and points (`10` exact, `3` close, `0` miss) update when it ends.
- **Moderated Fan Chat** — Rate-limited and filtered so the crowd stays lively instead of chaotic.
- **Ask the Match (Text or Voice)** — Ask *"How many sixes so far?"* or *"Who's the best bowler?"* using your keyboard or mic, with optional read-aloud replies. If you ask something outside the match (or try to trick the AI), it politely refuses.
- **Works Offline (PWA)** — Saves the app shell, current scoreboard, and last 50 balls on your phone so you can still check the score when your connection vanishes.
- **Instant Wicket Alerts** — Turn on alerts once and get notified whenever a wicket falls.

---

## How It Works (No Jargon Version)

```mermaid
flowchart LR
    Fan["Fan on Phone or Laptop<br/>(Scoreboard, Chat, Voice Q&A)"]
    Gate["Front Door (Nginx)<br/>Balances traffic evenly"]
    Desk["Match Servers (api-1 & api-2)<br/>Two identical workers"]
    Radio["Live Broadcast Hub (Redis)<br/>Shares updates & prevents chaos"]
    Vault["Scorebook & Accounts (Supabase)<br/>Stores every ball & user role"]
    Analyst["AI Commentary Desk (Gemini)<br/>3-tier budget guard + backups"]

    Fan <-->|"Live updates & taps"| Gate
    Gate <--> Desk
    Desk <-->|"Instant alerts"| Radio
    Desk <-->|"Permanent record"| Vault
    Desk -.->|"Background commentary"| Analyst
```

Think of it like a live TV broadcast:
- **Nginx** is the usher at the stadium gate, spreading fans evenly across two identical match servers (**api-1** and **api-2**).
- **Redis** is the intercom connecting them. It also holds a single "microphone" lock so only *one* server runs the ball simulator at a time — no accidental double-bowled deliveries.
- **Supabase (PostgreSQL + Auth)** is the official scorebook. Every ball gets a permanent sequence number (`1, 2, 3...`), and every user's role (`fan` or `admin`) is checked from the database, never trusted from the browser.
- **Gemini AI** is the commentary booth — smart, grounded strictly in the real scorebook, and protected by a 3-tier rate limiter. If the AI is busy or hits its daily quota, built-in templates take over seamlessly so the match never stalls.

Want the deeper story (plus plain-English answers to tough technical questions)? Head over to [ARCHITECTURE.md](./ARCHITECTURE.md).

---

## Under the Hood

| Piece | What we used | Why it matters |
|---|---|---|
| Frontend | Next.js 15 (App Router), TypeScript, Tailwind CSS v4, Service Worker | Fast mobile-first PWA with offline caching, Web Speech API voice input, and wicket notifications |
| Backend | FastAPI (Python), Pydantic v2, async WebSockets | Clean, fast API with two stateless replicas (`api-1`, `api-2`) |
| Traffic & Real-Time | Nginx (`least_conn`), Redis Pub/Sub & distributed locks | Smooth horizontal scaling, rate limits, and zero-gap live delivery |
| Database & Auth | Supabase PostgreSQL (RLS on all 6 tables) + Supabase Auth | Verified JWTs, server-side RBAC, normalized schema |
| AI & Safety | 3-tier `LLMRateLimiter` (`gemini-3.1-flash-lite`, `gemini-3.5-flash-lite`, `gemini-helium`) | Atomic RPM/TPM/RPD tracking with deterministic fallbacks — never blocks or hallucinates |

---

## Running It Yourself

### Option 1: Full Stack with Docker (Best for Demos)

1. Copy the sample environment file and add your keys:
   ```bash
   cp .env.example .env
   ```
   Fill in `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_JWT_SECRET`, `DATABASE_URL`, `GEMINI_API_KEY`, `ADMIN_EMAIL`, and `ADMIN_PASSWORD`.

2. Run `supabase/migrations/001_init.sql` in your Supabase SQL Editor, then seed the demo match and admin account:
   ```bash
   python supabase/seed.py
   ```

3. Start everything (Redis, 2 API replicas, Nginx, and the Next.js frontend):
   ```bash
   docker compose up --build
   ```

   - **App, API & WebSocket Gateway (Nginx):** `http://localhost:8080`
   - **Health Check:** `http://localhost:8080/api/health`
   - **AI Quota Dashboard (Admin-only):** `http://localhost:8080/api/health/quota`
   - **Simulator Auto-Start:** Defaults to `false` in Docker Compose (`SIMULATOR_AUTO_START=false`) so no AI quota is spent with zero viewers. Sign in as admin to start the stream or fire instant balls.

### Option 2: Quick Local Run (No Docker or Cloud DB Needed)

If `DATABASE_URL` and `REDIS_URL` aren't set, the backend automatically switches to clean in-memory fallbacks so you can try everything right away:

```powershell
# Backend
python -m venv .venv
.\.venv\Scripts\pip install -r backend\requirements.txt
.\.venv\Scripts\uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload

# Frontend (in another terminal)
cd frontend
npm install
npm run dev
```

---

## Proof It Works

We didn't just assume it holds up — we tested it.

### Backend Tests & Contract Sync
```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_contract_sync.py tests/test_contract.py tests/test_phase1_reliability.py tests/test_phase2_safety_ai_rules.py tests/test_phase4_product.py -v
```
**38 passed, 0 failed** (run in memory/fallback mode with no real AI key). Covers contract drift between Python and TypeScript, health & security headers, admin-only AI quota (`401`/`403`/`200`), role-escalation protection, exact overs/run-rate math (wides/no-balls), match restart (`match_switch`), shared Redis pause state, locked emission & strike rotation, trusted proxy IP resolution, queue-overflow & Redis pub/sub resync, fail-closed moderation, selective AI commentary (4/6/W/over-end), Tier 1 → Tier 2 cascade, Ask rate limiting, zero-viewer AI guard, cross-match leaderboard without exposing `user_id`, and privacy-minimal metrics.

### Frontend Tests & Build
```powershell
cd frontend
npm test
npm run build
```
**4 passed, 0 failed** (`src/lib/socketState.test.ts` testing the real reconnect, dedup, and match-restart cursor reset code extracted from `useMatchSocket.ts`). Production Next.js 15 build exits 0.

### Multi-Server & Load Test (NOT VERIFIED in this environment)
Production `nginx/nginx.conf` caps WebSocket connections at **20 per IP**. For single-machine load testing with 50 clients, use the test-only config `nginx/nginx.loadtest.conf` (raises `ws_conn_limit` to `100` — do not use in production) and start the simulator explicitly via admin `/api/matches/demo/simulate`.
Live Docker Compose, local Supabase multi-server tests (`tests/test_multiserver_integration.py`), and the 50-client Nginx load test are **NOT VERIFIED** locally because the Docker daemon was not running during this run.

### Security Audit
See [SECURITY_AUDIT.md](./SECURITY_AUDIT.md) — **PASS (0 Critical, 0 High remaining)**. All 11 findings (2 High, 6 Medium, 3 Low) were fixed and re-checked.

---

## Where the Code Lives

```text
.
├── backend/         # FastAPI server, auth, Redis hub, AI service, ball simulator & quota limiter
├── frontend/        # Next.js 15 mobile-first PWA (scoreboard, chat, voice Q&A, offline cache)
├── nginx/           # Load balancer config, WebSocket upgrades, rate limits & security headers
├── shared/          # Locked REST & WebSocket contracts (Pydantic + 1:1 TypeScript mirror)
├── supabase/        # Database schema, row-level security policies & idempotent demo seeder
├── tests/           # Automated contract tests + 50-client WebSocket load & replay harness
├── ARCHITECTURE.md  # Visual guide to how everything fits together
└── SECURITY_AUDIT.md
```

---

## API Cheat Sheet

| Endpoint | What it does |
|---|---|
| `GET /api/health` | Simple liveness check (`{ "status": "ok" }`) |
| `GET /api/health/quota` | Live remaining RPM/TPM/RPD across all 3 AI tiers |
| `POST /api/auth/signup` | Creates a new account (always forced to `role: "fan"`) |
| `POST /api/auth/login` | Logs in and returns a Bearer JWT + user info |
| `GET /api/matches` | Lists available matches (always includes `id: "demo"`) |
| `GET /api/matches/:id/balls?since=<seq>` | Fetches every ball after sequence number `since` |
| `WS /ws?matchId=<id>&since=<seq>` | Live ball stream with automatic catch-up replay |
| `POST /api/matches/:id/predictions` | Submits an over prediction (`0-5`, `6-10`, or `11+`) |
| `GET /api/matches/:id/leaderboard` | Returns current prediction rankings |
| `POST /api/matches/:id/chat` | Posts a fan chat message (`429` if too fast, `422` if blocked) |
| `POST /api/matches/:id/ask` | Zero-hallucination AI match Q&A |
| `POST /api/matches/:id/simulate` | Admin-only manual ball trigger (`401`/`403` for everyone else) |

---

## Later (Proposal — Not Built Yet)

- **Match list:** Browse multiple live, upcoming, and completed matches from a dedicated selector screen backed by `GET /api/matches` with per-match URLs (`/matches/[id]`).
- **Real live-score data:** Add a provider adapter behind the existing `StoreProtocol` and `Ball` contract (e.g., CricAPI or licensed feed) so simulated and live matches share the same gap-free WebSocket pipeline and grounded Q&A.
- **Sharing:** Add lightweight share links for match moments (wickets, milestones, final result) and prediction leaderboard cards using the Web Share API with clean Open Graph metadata.
- **Push notifications:** Extend the existing service worker with VAPID Web Push subscriptions stored in Postgres so opted-in fans receive wicket and innings-end alerts even when the tab is closed.
