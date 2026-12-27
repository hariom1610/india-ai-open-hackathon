# Krikbuzz Live — Supabase Database Setup

## Files
- `migrations/001_init.sql` — Normalized PostgreSQL schema, performance indexes, hardened auth triggers, strict RLS policies, and idempotent `demo` match seed.
- `seed.py` — Zero-dependency idempotent seed script that ensures the `demo` match (`India` vs `Australia`) and the admin user (`ADMIN_EMAIL` / `ADMIN_PASSWORD`) exist via Supabase Auth Admin API + `public.profiles`.

## 1. Apply the Migration

### Option A: Supabase Dashboard (SQL Editor)
1. Open your Supabase project → **SQL Editor**.
2. Paste the contents of `supabase/migrations/001_init.sql` and run it.

### Option B: Supabase CLI
```powershell
supabase db push
```
(Or run directly with `psql` using `DATABASE_URL`.)

```powershell
psql "$env:DATABASE_URL" -f supabase/migrations/001_init.sql
```

## 2. Configure Environment & Seed
Copy `.env.example` to `.env` at the repo root and fill in:
- `SUPABASE_URL`
- `SUPABASE_SERVICE_ROLE_KEY` (server-side only — never expose to the frontend)
- `ADMIN_EMAIL`
- `ADMIN_PASSWORD`

Run the idempotent seed script:
```powershell
python supabase/seed.py
```

## Security Notes
- Row Level Security (RLS) is enabled on all 6 tables (`profiles`, `matches`, `balls`, `predictions`, `chat_messages`, `innings_summaries`).
- `handle_new_user()` always assigns `role = 'fan'`, ignoring any client-supplied metadata.
- `prevent_role_escalation()` blocks any non-`service_role` update from modifying `profiles.role`.
- Public reads are allowed only on `matches`, `balls`, `innings_summaries`, and `chat_messages`.
- `profiles` and `predictions` reads are scoped to `(SELECT auth.uid())`.
- All writes to `matches`, `balls`, and `innings_summaries` require `service_role`.
