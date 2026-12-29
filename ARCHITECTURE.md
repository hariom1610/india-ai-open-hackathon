# Krikbuzz Live Architecture

This document describes how Krikbuzz Live actually runs on branch `v2`, including what is verified locally and what has not yet been tested against Docker, Nginx, live Supabase, live Redis, or the live Gemini API.

---

## System Overview

```mermaid
flowchart LR
    Fan["Fan Client<br/>(Next.js 15 App + Offline Snapshot)"]
    Gate["Nginx Gateway<br/>(least_conn, ws_conn_limit 200)"]
    ServerA["FastAPI api-1"]
    ServerB["FastAPI api-2"]
    Intercom["Redis<br/>(Pub/Sub fan-out, locks, presence, quotas)"]
    Scorebook["Supabase Postgres + Auth<br/>(Migrations 001 to 003, RLS)"]
    Booth["Gemini AI (3 Tiers)<br/>(Deterministic fallbacks)"]

    Fan <-->|"REST & WS"| Gate
    Gate --> ServerA
    Gate --> ServerB
    ServerA <--> Intercom
    ServerB <--> Intercom
    ServerA <--> Scorebook
    ServerB <--> Scorebook
    ServerA -.->|"Post-over / innings end<br/>(only if viewers > 0)"| Booth
```

Key design choices:
- **Stateless API workers:** `api-1` and `api-2` share state through Redis and Postgres.
- **Distributed simulation locks:** `lock:simulator:demo` governs simulator leadership and `lock:simulator:emit:demo` guards every single ball emission. `emit_single_ball` never emits without holding the emit lock (manual `POST /api/matches/{id}/simulate` returns `409` on contention).
- **Scores first, AI second:** Each ball persists and broadcasts with a template commentary line immediately. AI commentary runs asynchronously once per over or innings end and pushes `commentary_update` events keyed by `seq`.

---

## Always-Live `demo` Model (T01, T03, T04, T08, T14)

```mermaid
flowchart LR
    G1["demo, game_no = 1<br/>seq 1..N<br/>Innings 1 and 2"]
    End{"All out, 20 ov,<br/>or target reached"}
    Settle["Score started overs<br/>Void unplayed overs (0 pts)"]
    Prune["Advance to game_no + 1<br/>Keep last 5 games only"]
    G2["demo, game_no = 2<br/>seq continues (N+1..)<br/>status = live"]

    G1 --> End --> Settle --> Prune --> G2
```

- **Permanent ID and monotonic `seq`:** Match ID stays `demo` forever. New games increment `game_no` on `public.matches` (`current_game_no`) while `last_seq` keeps incrementing across games. `match_switch` events and `-run-` match IDs were removed.
- **Database schema (`supabase/migrations/`):**
  - `001_init.sql`: base schema with RLS across all 6 tables.
  - `002_game_no.sql` (idempotent): adds `current_game_no` and `last_seq` to `matches`, adds `game_no` to `balls`, `predictions`, and `innings_summaries`, updates unique constraints to include `game_no`, and recovers `demo` if stuck in `status = 'completed'`.
  - `003_prediction_status.sql` (idempotent): adds `status` (`'pending'`, `'scored'`, `'void'`) and `void_reason` to `predictions`, backfills already-scored rows, and excludes voided rows from leaderboard aggregation index.
- **Atomic `seq` allocation:** `PostgresStore.append_ball` allocates `seq` inside a transaction with `UPDATE public.matches SET last_seq = GREATEST(...) + 1 ... RETURNING last_seq, current_game_no`. `MemoryStore` mirrors this behavior.
- **5-game retention:** `RETAINED_GAMES_COUNT = 5`. Advancing `demo` to a new game prunes balls, predictions, and innings summaries older than the last 5 games while never resetting `last_seq`.
- **Startup recovery:** On startup, `main.py` calls `recover_unscored_predictions("demo")` and `recover_completed_match("demo")`, settling started overs, voiding unplayed predictions (`points = 0`, `status = 'void'`), and returning a stuck `completed` match to `live` on the next `game_no`.
- **Simulator defaults:** `SIMULATOR_AUTO_START=true` and `SIMULATOR_INTERVAL_SECONDS=2.0` in both `backend/config.py` and `docker-compose.yml` (emitting ~30 balls/minute while running, with zero AI calls when zero viewers are connected).
- **Mid-over chase end & striker mark:** `MatchSimCursor` tracks `runs_in_innings` and `target` so innings 2 ends immediately when `runs >= target` (including on extras like wides/no-balls). `IncrementalScoreboard` / `compute_scoreboard` tracks crease state across odd runs, extra runs crossed, over ends, wickets, and incoming batters before they face a ball.
- **Open-over predictions only:** `POST /api/matches/{id}/predictions` accepts only `(scoreboard.open_prediction_innings, scoreboard.open_prediction_over)` and rejects non-open overs or completed scoreboards with `409`. The UI removes `+1`/`+2` future-over buttons. When an innings or game ends, started overs (1+ balls bowled) score normally and unplayed overs are voided with `0 pts`.

---

## Real-Time Fan-Out, Ball Cache & Reconnect (T02, T06, T10, T13)

### Single Redis Subscription Per Match Per Server

```mermaid
flowchart LR
    Redis["Redis Pub/Sub<br/>channel for demo"]
    Fanout["1 _MatchFanout pump<br/>on api-1"]
    Cache["CurrentGameBallCache<br/>(version-guarded)"]
    S1["Browser Socket 1<br/>heartbeat 20s / TTL 60s"]
    S2["Browser Socket 2<br/>heartbeat 20s / TTL 60s"]
    SN["Browser Socket N<br/>heartbeat 20s / TTL 60s"]

    Redis --> Fanout
    Fanout --> Cache
    Fanout --> S1
    Fanout --> S2
    Fanout --> SN
```

`RedisHub` maintains a single `_MatchFanout` per match channel per API worker (`self._redis_fanouts`). Multiple local WebSocket clients share that one Redis Pub/Sub connection and receive events via bounded in-memory queues. Redis unsubscribes only when the last local subscriber exits. On transient Redis disconnects/reconnects, the hub invalidates the local ball cache and sends `{"type": "_resync", "reason": "redis_reconnected"}` to all subscribers on that match.

### Current-Game Ball Cache & Incremental Replay
- `CurrentGameBallCache` (`backend/ball_cache.py`) holds only the current game per match (`game_no`, ordered `balls`, `last_seq`), guarded by a monotonic per-match `version` counter so stale cold DB loads cannot overwrite concurrent live balls or `commentary_update` events.
- `_load_current_game_balls` checks scalar `store.get_last_seq(match_id)` against the cached `last_seq` so direct out-of-band `store.append_ball` writes never serve stale rows. Cache hits avoid reloading ball history from Postgres.
- For `WS /ws?matchId=demo&since=<seq>`:
  - `since=0` replays the current game only (recording `pre_query_last_seq` before querying so an empty newly rolled game preserves the cursor).
  - `since>0` serves from cache when covered by the current game, or falls back to `store.get_balls_since(match_id, 0)` when `since` spans into an earlier retained game.
- Replay builds scoreboards incrementally using per-`game_no` `IncrementalScoreboard` instances (O(N) total instead of recomputing prefixes in O(N²)).

### Subscribe-Then-Query-Then-Drain Ordering

```mermaid
sequenceDiagram
    participant Phone as Client (lastSeq = 12)
    participant API as FastAPI Worker
    participant Hub as RedisHub Fan-Out
    participant Cache as Ball Cache / Postgres

    Phone->>API: Connect /ws?matchId=demo&since=12
    API->>Hub: 1. Subscribe & buffer live events in queue
    API->>Cache: 2. Load balls where seq > 12 (or current game if since=0)
    Cache-->>API: Returns balls 13, 14
    API-->>Phone: Send balls 13, 14 (incremental scoreboard, lastSentSeq = 14)
    API->>API: 3. Drain queue: skip seq <= 14, sanitize events, send seq > 14 (ball 15)
    API-->>Phone: Send replay_complete
    API-->>Phone: Continue live stream with dedup & sanitization
```

### Viewer Heartbeat, Connection Limits & Leaderboard Privacy
- **Viewer presence (T06):** Opening `/ws` registers the viewer in Redis (or memory) with `VIEWER_TTL_SECONDS=60`. A per-socket heartbeat task (`run_viewer_heartbeat`) refreshes every `VIEWER_HEARTBEAT_INTERVAL_SECONDS=20.0`. On disconnect, the task is cancelled and awaited before `remove_viewer` runs, preventing late refreshes from re-adding closed viewers.
- **Connection limits (T02):** Both `nginx/nginx.conf` (`limit_conn ws_conn_limit 200`) and `backend/config.py` (`ws_max_connections_per_ip=200`, configurable via `WS_MAX_CONNECTIONS_PER_IP`) allow 200 concurrent WebSockets per IP by default. `backend/main.py` reserves the IP slot before `await store.get_match(match_id)` to avoid race conditions.
- **Leaderboard privacy (T10):** `build_leaderboard_update_event` omits `user_id` and sets `is_self: false` on public WebSocket `leaderboard_update` events. `sanitize_ws_event` enforces this again on both drain and live sends. Signed-in clients refetch authenticated `GET /api/matches/{id}/leaderboard` on `leaderboard_update` so the server sets `is_self` for the `"You"` highlight; signed-out clients apply the WS event directly with zero extra HTTP requests.

---

## AI Routing, Commentary Batching & Grounding (T05, T07, T11, T12)

### 3-Tier Quota Controller

```mermaid
flowchart TD
    Req["AI Request"]
    T1["Tier 1: gemini-3.1-flash-lite<br/>13 RPM, 240k TPM, 450 RPD"]
    T2["Tier 2: gemini-3.5-flash-lite<br/>13 RPM, 250k TPM, 500 RPD"]
    T3["Tier 3: gemini-helium<br/>4 RPM, 250k TPM, 18 RPD"]
    FB1["Template commentary<br/>or deterministic answer/summary"]
    FB2["Fail-closed HTTP 503<br/>(chat moderation only)"]

    Req -- "Post-over batch (viewers > 0)" --> T1
    Req -- "Chat moderation" --> T1
    Req -- "Ask the Match" --> T2
    Req -- "Innings summary (viewers > 0)" --> T3
    T1 -- "Quota full / error" --> T2
    T3 -- "Quota full / error" --> T2
    T2 -- "Commentary / Ask / Summary" --> FB1
    T2 -- "Moderation unavailable" --> FB2
```

`LLMRateLimiter` tracks RPM, TPM, and RPD across three tiers (with daily RPD persisted in `public.ai_quota_daily` in Postgres):

| Tier | Model (Default) | RPM | TPM | RPD | Job | Fallback |
|---|---|---:|---:|---:|---|---|
| Tier 1 | `gemini-3.1-flash-lite` | 13 | 240,000 | 450 | Batched per-over commentary & chat moderation | Cascade to Tier 2 |
| Tier 2 | `gemini-3.5-flash-lite` | 13 | 250,000 | 500 | Ask the Match & Tier 1/3 overflow | Deterministic stats (Q&A/commentary); fail-closed (`503`) for moderation |
| Tier 3 | `gemini-helium` | 4 | 250,000 | 18 | Innings summaries (when viewers > 0) | Cascade to Tier 2, then deterministic summary |

*Model tier names are omitted from public Ask and summary responses and exposed only on admin-only `GET /api/health/quota`.*

### Batched AI Commentary (T07)
- Every ball persists and broadcasts synchronously with a template line from `format_ball_commentary(...)`.
- Only when `delivery.over_completed or innings_completed` fires does `BallSimulator` trigger `_generate_and_publish_over_commentary` for all deliveries in `(game_no, innings, over_num)`.
- Zero viewers (`hub.get_viewer_count(match_id) <= 0`) returns immediately with zero AI calls and zero `commentary_update` events.
- Prompts contain ball data only (`seq`, `over`, `is_legal`, `batter`, `bowler`, `runs`, `extras`, `extra_type`, `is_wicket`, `wicket_type`) and request a JSON list keyed by `seq`. `max_output_tokens = min(900, max(120, len(balls) * 48))`.
- The first non-`None` model response ends the tier loop so partial/invalid JSON does not trigger a second call on Tier 2; invalid or missing lines leave the template intact.

### Ask the Match Grounding (T05)
```mermaid
flowchart LR
    DB["Current-Game Balls"]
    Calc["backend/cricket.py<br/>(_build_innings_stats)"]
    Sheet["STATS_JSON<br/>innings 1 & 2, all_batters, all_bowlers"]
    Guard["Word-boundary routing,<br/>refuse predictions/opinions,<br/>prompt-injection filter"]
    AI["Gemini Tier 2<br/>(max_output_tokens=180)"]
    Check["Strict JSON +<br/>Decimal number check vs STATS_JSON"]
    Out["Grounded answer or refusal"]

    DB --> Calc --> Sheet --> AI
    Guard --> AI --> Check --> Out
```

- Word-boundary regexes prevent false matches (`"scorer"` does not match `"score"`; `"overall"`/`"overview"` do not match `"over"`).
- `innings_stats` covers both innings of the current game, with `all_batters` and `all_bowlers` (not capped at 5). Duplicate surnames (such as `S. Yadav` vs `K. Yadav`) are disambiguated.
- Predictions, opinions, and out-of-scope prompts (such as `"What will India score?"`) are refused with `grounded: false` and zero AI calls.
- Any AI response (including `grounded: false`) containing a number absent from `STATS_JSON` (compared with `Decimal` equality, ignoring booleans and `match_id`) falls back to `deterministic_ask_answer`.

### Auth Auto-Confirm (T09)
When `STORAGE_MODE`/`DATABASE_URL` uses Postgres, Supabase Auth is configured, `SUPABASE_SERVICE_ROLE_KEY` is valid, and `AUTO_CONFIRM_SIGNUPS=true` (server-only default), `AuthService.signup` creates the user pre-confirmed via `POST /auth/v1/admin/users` with `app_metadata: {"role": "fan"}`, persists/fetches the profile with `role="fan"`, and signs in via `/auth/v1/token?grant_type=password`. Duplicate email (`409`), weak password (`400`), rate limit (`429`), and network failures (`502`) return safe mapped messages. Setting `AUTO_CONFIRM_SIGNUPS=false` (or omitting the service role key) falls back to `/auth/v1/signup`.

---

## Verification Status (This Run)

| Area | Status | Details |
|---|---|---|
| Backend unit/API/WS suite | **PASS** | `143 passed, 1 skipped` (`.\.venv\Scripts\python.exe -m pytest -q`; `tests/test_multiserver_integration.py` skipped without live Redis/Postgres). |
| Frontend unit tests | **PASS** | `7 passed, 0 failed` (`src/lib/socketState.test.ts`). No JSX/DOM test runner configured. |
| Frontend production build | **PASS** | `npm --prefix frontend run build` exited `0` (verified in T10). |
| 60-client single-IP WS test (T02) | **PASS (local uvicorn only)** | Ran directly against local `uvicorn`, not Docker/Nginx. All 60 connected and received all 3 emitted balls in order. |
| 50-client / 10-reconnect WS test (T13) | **PASS (local uvicorn only)** | Ran directly against local `uvicorn`, not Docker/Nginx. All 50 received `seq` `1..30` with 0 gaps and 0 duplicates. |
| Real Gemini AI smoke test (T12) | **NOT VERIFIED** | Outbound `POST` to `generativelanguage.googleapis.com` returned `403 Forbidden` due to sandbox egress policy. Live acceptance of `gemini-3.1-flash-lite`, `gemini-3.5-flash-lite`, and `gemini-helium` is unverified. |
| Docker Compose, Nginx & live load test | **NOT VERIFIED** | Docker was unavailable in this sandbox. No Docker/Nginx or deployed-URL latency numbers are claimed; earlier unverified spread figures were removed. |
| T15 Web Push & install-time precache | **SKIPPED** | Bonus task skipped because T12 was `NOT VERIFIED`. |

---

## Scaling Limits & Next Bottlenecks

These are architectural limits to expect under much higher traffic (not benchmarked in this run):

1. **WebSocket fan-out per Python worker:** Even with single Redis subscriptions per match per server, serializing JSON per socket and holding thousands of open connections consumes Python worker CPU and OS file descriptors. Scale with additional stateless gateway workers and move from single-node Redis to Redis Cluster or NATS if needed.
2. **Leaderboard refetch burst on over end:** After T10, each signed-in client makes one authenticated `GET /api/matches/{id}/leaderboard` request per `leaderboard_update` (once per completed over). Signed-out clients make zero extra requests. Adding small client jitter or caching leaderboard rows in memory/Redis would dampen bursts at high signed-in counts.
3. **Reconnect storms across retained games:** `CurrentGameBallCache` handles in-game reconnects without reloading ball rows from Postgres, though `_load_current_game_balls` still issues one scalar `get_last_seq` check per lookup, and reconnects with `since` in an older retained game (`game_no < current_game_no`) fall back to `store.get_balls_since(match_id, 0)`. At large scale, add PgBouncer, read replicas, and a cross-game Redis buffer.
4. **Nginx worker connections:** `nginx/nginx.conf` sets `worker_connections 1024`. Raising `WS_MAX_CONNECTIONS_PER_IP` substantially above ~400 per worker also requires raising `worker_connections` because each proxied WebSocket consumes two descriptors.

---

## Related Docs

- [README.md](./README.md) for quick start, feature summary, API list, and unbuilt items.
- [SECURITY_AUDIT.md](./SECURITY_AUDIT.md) for Phase 3 findings, v2 hardening notes, and unrun security checks.
