# Krikbuzz Live

A production-grade, mobile-first real-time cricket match centre built with **FastAPI**, **Redis Pub/Sub**, **Supabase Auth & PostgreSQL**, **3-tier rate-limited Gemini/Gemma AI**, and **Next.js (App Router, TypeScript, Tailwind CSS) PWA**.

---

## Features

### Mandatory Match Centre (M1–M7 & G1–G2)
- **Horizontal Scaling (G1):** `docker-compose.yml` running `redis`, two stateless API replicas (`api-1`, `api-2`), `nginx` (`least_conn` load balancing `/api/*` and `/ws` with WebSocket upgrade headers), and the Next.js frontend.
- **Auth & Roles (M1):** Server-side Supabase JWT verification with mandatory `profiles` table role lookup (never trusting client claims). Signups always force `role = 'fan'`.
- **Ball Simulator & Exact Scoreboard (M2):** Redis distributed lock ensures only 1 API replica emits balls for `demo` (>= 1 ball every 2.5s, looping 20-over innings). Exact `runs`, `wickets`, legal-only `overs`, and `run_rate`.
- **Gap-Free Realtime Fan-Out & Replay (M3):** Subscribe → buffer → Postgres replay (`seq > since`) → drain → live dedup stream over `/ws?matchId=<id>&since=<seq>`.
- **Predictions & Leaderboard (M4):** Over-outcome predictions (`0-5`, `6-10`, `11+`), locked with HTTP `409` once an over starts, auto-scored on over completion (`10` exact, `3` adjacent, `0` opposite).
- **Fan Chat (M5):** Redis sliding-window rate limit (`5 msgs / 10s` → HTTP `429`), deterministic profanity pre-filter + Tier 1 LLM JSON moderation (HTTP `422`).
- **Grounded AI (M6 & G2):**
  - **Non-blocking Commentary (M6a):** Raw `ball` broadcasts immediately; commentary arrives asynchronously via `commentary_update`.
  - **Zero-Hallucination "Ask the Match" (M6b):** Deterministic Python/SQL stats snapshot passed exclusively to the LLM with delimiter isolation and explicit out-of-scope refusals.
  - **Innings Summaries (G2):** 3 grounded bullet highlights broadcast on innings end (`innings_summary`).
- **3-Tier Redis `LLMRateLimiter`:** Atomic RPM/TPM/RPD tracking across `gemini-3.1-flash-lite`, `gemini-3.5-flash-lite`, and `helium` with graceful deterministic fallbacks (never blocks or crashes).

### Live Bonus Features
1. **Offline-Ready PWA Scorecard:** `manifest.json`, icons, and `sw.js` cache the app shell plus the latest scoreboard and last 50 balls in `localStorage`/IndexedDB with an offline banner and automatic catch-up on reconnect.
2. **Voice "Ask the Match":** Web Speech API (`SpeechRecognition` / `webkitSpeechRecognition`) mic input + optional `window.speechSynthesis` read-aloud toggle.
3. **Wicket Notifications:** Opt-in `"Wicket Alerts"` using the browser `Notification` API + Service Worker notifications whenever `is_wicket: true`.

---

## Repository Structure

```text
.
├── supabase/
│   ├── migrations/001_init.sql   # Normalized schema, indexes, triggers & strict RLS
│   ├── seed.py                   # Idempotent demo match & admin user seeder
│   └── README.md
├── shared/
│   ├── contracts.py              # Locked Pydantic v2 REST & WebSocket contracts
│   └── contracts.ts              # 1:1 TypeScript mirror
├── backend/
│   ├── main.py                   # FastAPI app, REST endpoints & gap-free /ws hub
│   ├── auth.py                   # JWT verification + DB-backed RBAC
│   ├── store.py                  # Parameterized asyncpg Postgres + MemoryStore fallback
│   ├── redis_hub.py              # Redis Pub/Sub, distributed lock & sliding window
│   ├── cricket.py                # Exact scoreboard/stats engine & simulator cursor
│   ├── llm_limiter.py            # 3-tier atomic RPM/TPM/RPD Redis LLMRateLimiter
│   ├── ai_service.py             # Grounded Gemini/Gemma + prompt-injection defenses
│   ├── simulator.py              # Lock-guarded background Ball Simulator
│   └── config.py                 # Pydantic Settings aligned with .env.example
├── frontend/                     # Next.js 15 App Router, TypeScript, Tailwind CSS v4 PWA
├── nginx/nginx.conf              # Load balancer, WS upgrade, rate limits & CSP headers
├── tests/
│   ├── test_contract.py          # 12 automated contract, RBAC, AI & limiter tests
│   └── load_test_ws.py           # 50-client WS load & reconnect replay harness
├── docker-compose.yml            # redis, api-1, api-2, nginx, frontend
├── SECURITY_AUDIT.md             # Agent 4 audit report (PASS: 0 Critical, 0 High)
├── ARCHITECTURE.md               # System design & 3 judge walkthrough answers
└── .env.example
```

---

## Quick Start

### 1. Configure Environment
```bash
cp .env.example .env
# Populate SUPABASE_URL, SUPABASE_ANON_KEY, SUPABASE_SERVICE_ROLE_KEY,
# SUPABASE_JWT_SECRET, DATABASE_URL, GEMINI_API_KEY, ADMIN_EMAIL, ADMIN_PASSWORD.
```

Apply `supabase/migrations/001_init.sql` in your Supabase SQL Editor, then seed the `demo` match and `admin` user idempotently:
```bash
python supabase/seed.py
```

### 2. Run Full Stack with Docker Compose (Recommended for Demo)
```bash
docker compose up --build
```
- **Nginx API/WS Gateway:** `http://localhost:8080`
- **Frontend PWA:** `http://localhost:3000`
- **Health Check:** `http://localhost:8080/api/health`
- **LLM Quota Telemetry:** `http://localhost:8080/api/health/quota`

### 3. Run Locally (Without Docker / Cloud DB)
The backend supports a clean `MemoryStore` + in-memory Redis fallback when `DATABASE_URL` / `REDIS_URL` are not configured:
```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r backend\requirements.txt
.\.venv\Scripts\uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload
```
```powershell
cd frontend
npm install
npm run dev
```

---

## Verification Summary

### Automated Contract & Unit Suite
```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_contract.py -v
```
- **Result:** `12 passed, 0 failed` (covers health, 3-tier quota, RBAC `401`/`403`/`200`, signup role-escalation protection, exact overs/CRR with wides & no-balls, prediction `409` lock & `10`/`3`/`0` scoring, chat `429` & `422`, grounded Ask the Match & prompt-injection refusals, `LLMRateLimiter` RPM/TPM/RPD + deterministic fallbacks, and innings summary fallback).

### 50-Client WebSocket Load & Replay Test
```powershell
# Self-contained local uvicorn TCP mode:
.\.venv\Scripts\python.exe tests\load_test_ws.py

# Against Docker Compose / Nginx:
.\.venv\Scripts\python.exe tests\load_test_ws.py --url ws://localhost:8080/ws
```
- **Result (50 concurrent clients, 10 force-disconnected for 7.0s):**
  - Connected: `50/50` in `215.8ms`
  - Live fan-out spread (1st → 50th client): **avg `25.93ms`, max `58.48ms`** (SLA `< 1,000ms`)
  - Missed balls: **`0`** | Duplicate balls: **`0`** | Out-of-order `seq`: **`0`**

### Security Audit
See [SECURITY_AUDIT.md](./SECURITY_AUDIT.md) — **PASS (0 Critical, 0 High remaining)**. All 11 findings (2 High, 6 Medium, 3 Low) were patched and verified.

---

## API Contract Reference

| Method & Path | Purpose |
|---|---|
| `GET /api/health` | Liveness probe `{ "status": "ok" }` |
| `GET /api/health/quota` | Live RPM/TPM/RPD remaining across Tiers 1–3 |
| `POST /api/auth/signup` | Register fan account (always forces `role: "fan"`) |
| `POST /api/auth/login` | Authenticate & return Bearer JWT + user |
| `GET /api/matches` | List matches (always includes `id: "demo"`) |
| `GET /api/matches/:id/balls?since=<seq>` | Replay every ball with `seq > since` ASC |
| `WS /ws?matchId=<id>&since=<seq>` | Gap-free live stream + catch-up replay |
| `POST /api/matches/:id/predictions` | Predict upcoming over (`0-5`, `6-10`, `11+`) |
| `GET /api/matches/:id/leaderboard` | Match prediction leaderboard |
| `POST /api/matches/:id/chat` | Fan chat (`429` rate limit, `422` moderation block) |
| `POST /api/matches/:id/ask` | Zero-hallucination AI match Q&A |
| `POST /api/matches/:id/simulate` | Admin-only manual ball trigger (`401`/`403`) |
