-- =============================================================================
-- Krikbuzz Live - Initial Database Schema (001_init.sql)
-- Normalized PostgreSQL schema with strict Row Level Security (RLS),
-- hardened triggers, performance indexes, and idempotent demo match seed.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. Tables
-- -----------------------------------------------------------------------------

-- Profiles: mirrors auth.users with application role (always defaults to 'fan')
CREATE TABLE IF NOT EXISTS public.profiles (
    id UUID PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'fan' CHECK (role IN ('fan', 'admin')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Matches: match metadata and current state
CREATE TABLE IF NOT EXISTS public.matches (
    id TEXT PRIMARY KEY,
    team_a TEXT NOT NULL,
    team_b TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'live' CHECK (status IN ('upcoming', 'live', 'completed')),
    current_innings INT NOT NULL DEFAULT 1 CHECK (current_innings IN (1, 2)),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Balls: append-only ball-by-ball event stream with strictly ordered seq
CREATE TABLE IF NOT EXISTS public.balls (
    id BIGSERIAL PRIMARY KEY,
    match_id TEXT NOT NULL REFERENCES public.matches(id) ON DELETE CASCADE,
    seq INT NOT NULL CHECK (seq > 0),
    innings INT NOT NULL CHECK (innings IN (1, 2)),
    over_num INT NOT NULL CHECK (over_num >= 0),
    ball_in_over INT NOT NULL CHECK (ball_in_over >= 0),
    is_legal BOOLEAN NOT NULL DEFAULT TRUE,
    runs INT NOT NULL DEFAULT 0 CHECK (runs >= 0),
    extras INT NOT NULL DEFAULT 0 CHECK (extras >= 0),
    extra_type TEXT CHECK (extra_type IS NULL OR extra_type IN ('wide', 'noball', 'bye', 'legbye', 'penalty')),
    is_wicket BOOLEAN NOT NULL DEFAULT FALSE,
    wicket_type TEXT,
    batter TEXT NOT NULL,
    bowler TEXT NOT NULL,
    commentary TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (match_id, seq)
);

-- Predictions: per-over run-bucket predictions by authenticated fans
CREATE TABLE IF NOT EXISTS public.predictions (
    id BIGSERIAL PRIMARY KEY,
    match_id TEXT NOT NULL REFERENCES public.matches(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES public.profiles(id) ON DELETE CASCADE,
    innings INT NOT NULL CHECK (innings IN (1, 2)),
    over_num INT NOT NULL CHECK (over_num >= 0),
    bucket TEXT NOT NULL CHECK (bucket IN ('0-5', '6-10', '11+')),
    points INT,
    scored BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (match_id, user_id, innings, over_num)
);

-- Chat messages: moderated live match fan chat
CREATE TABLE IF NOT EXISTS public.chat_messages (
    id BIGSERIAL PRIMARY KEY,
    match_id TEXT NOT NULL REFERENCES public.matches(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES public.profiles(id) ON DELETE CASCADE,
    user_name TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Innings summaries: AI-generated structured highlights per innings
CREATE TABLE IF NOT EXISTS public.innings_summaries (
    id BIGSERIAL PRIMARY KEY,
    match_id TEXT NOT NULL REFERENCES public.matches(id) ON DELETE CASCADE,
    innings INT NOT NULL CHECK (innings IN (1, 2)),
    highlights JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (match_id, innings)
);

-- -----------------------------------------------------------------------------
-- 2. Performance Indexes (covering FKs and primary query paths)
-- -----------------------------------------------------------------------------

-- Balls: incremental replay (?since=<seq>) and over aggregations
CREATE INDEX IF NOT EXISTS idx_balls_match_seq
    ON public.balls (match_id, seq);

CREATE INDEX IF NOT EXISTS idx_balls_match_innings_over
    ON public.balls (match_id, innings, over_num);

-- Predictions: scoring lookup by over, leaderboard aggregation, user FK lookup
CREATE INDEX IF NOT EXISTS idx_predictions_match_innings_over
    ON public.predictions (match_id, innings, over_num);

CREATE INDEX IF NOT EXISTS idx_predictions_user_id
    ON public.predictions (user_id);

CREATE INDEX IF NOT EXISTS idx_predictions_match_scored
    ON public.predictions (match_id, scored)
    WHERE scored = TRUE;

-- Chat messages: recent messages pagination and user FK lookup
CREATE INDEX IF NOT EXISTS idx_chat_messages_match_created_at
    ON public.chat_messages (match_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_chat_messages_user_id
    ON public.chat_messages (user_id);

-- Innings summaries: match lookup
CREATE INDEX IF NOT EXISTS idx_innings_summaries_match_innings
    ON public.innings_summaries (match_id, innings);

-- -----------------------------------------------------------------------------
-- 3. Trigger Functions & Triggers (Auth sync + Privilege escalation guard)
-- -----------------------------------------------------------------------------

-- Automatically create a fan profile row on auth.users signup.
-- Always enforces role = 'fan', ignoring any client-supplied user metadata.
CREATE OR REPLACE FUNCTION public.handle_new_user()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    derived_name TEXT;
BEGIN
    derived_name := NULLIF(BTRIM(COALESCE(NEW.raw_user_meta_data->>'name', '')), '');
    IF derived_name IS NULL THEN
        derived_name := SPLIT_PART(COALESCE(NEW.email, 'fan'), '@', 1);
    END IF;

    INSERT INTO public.profiles (id, email, name, role)
    VALUES (
        NEW.id,
        LOWER(NEW.email),
        derived_name,
        'fan'
    )
    ON CONFLICT (id) DO NOTHING;

    RETURN NEW;
END;
$$;

-- Trigger functions should not be directly executable via the Data API
REVOKE EXECUTE ON FUNCTION public.handle_new_user() FROM PUBLIC, anon, authenticated;

DROP TRIGGER IF EXISTS on_auth_user_created ON auth.users;
CREATE TRIGGER on_auth_user_created
    AFTER INSERT ON auth.users
    FOR EACH ROW
    EXECUTE FUNCTION public.handle_new_user();

-- Defense-in-depth: block role changes from any non-service_role caller
CREATE OR REPLACE FUNCTION public.prevent_role_escalation()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = public
AS $$
BEGIN
    IF NEW.role IS DISTINCT FROM OLD.role
       AND current_user NOT IN ('service_role', 'postgres', 'supabase_admin')
       AND COALESCE(current_setting('request.jwt.claim.role', true), '') <> 'service_role' THEN
        RAISE EXCEPTION 'Only service_role may modify profiles.role'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END;
$$;

REVOKE EXECUTE ON FUNCTION public.prevent_role_escalation() FROM PUBLIC, anon, authenticated;

DROP TRIGGER IF EXISTS trg_profiles_prevent_role_escalation ON public.profiles;
CREATE TRIGGER trg_profiles_prevent_role_escalation
    BEFORE UPDATE ON public.profiles
    FOR EACH ROW
    EXECUTE FUNCTION public.prevent_role_escalation();

-- -----------------------------------------------------------------------------
-- 4. Table Grants for Supabase Data API
-- (RLS below enforces row-level authorization on every table.)
-- -----------------------------------------------------------------------------

GRANT USAGE ON SCHEMA public TO anon, authenticated, service_role;

GRANT SELECT ON public.matches, public.balls, public.innings_summaries, public.chat_messages TO anon, authenticated;
GRANT SELECT ON public.profiles, public.predictions TO authenticated;

GRANT INSERT ON public.predictions, public.chat_messages TO authenticated;

GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO authenticated, service_role;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO service_role;

-- -----------------------------------------------------------------------------
-- 5. Row Level Security (RLS)
-- -----------------------------------------------------------------------------

ALTER TABLE public.profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.matches ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.balls ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.predictions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.chat_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.innings_summaries ENABLE ROW LEVEL SECURITY;

-- Privacy-minimal daily visit counters (no PII)
CREATE TABLE IF NOT EXISTS public.daily_visits (
    visit_date DATE PRIMARY KEY,
    return_visits INTEGER NOT NULL DEFAULT 0,
    total_visits INTEGER NOT NULL DEFAULT 0
);
ALTER TABLE public.daily_visits ENABLE ROW LEVEL SECURITY;

-- Durable daily AI quota counters (survive Redis restarts)
CREATE TABLE IF NOT EXISTS public.ai_quota_daily (
    quota_date DATE NOT NULL,
    tier TEXT NOT NULL,
    rpd_used INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (quota_date, tier)
);
ALTER TABLE public.ai_quota_daily ENABLE ROW LEVEL SECURITY;

-- ---- profiles ----
-- Authenticated users may read only their own profile
DROP POLICY IF EXISTS "profiles_select_own" ON public.profiles;
CREATE POLICY "profiles_select_own"
    ON public.profiles
    FOR SELECT
    TO authenticated
    USING ((SELECT auth.uid()) = id);

-- Service role has full access (backend signup/admin management)
DROP POLICY IF EXISTS "profiles_service_role_all" ON public.profiles;
CREATE POLICY "profiles_service_role_all"
    ON public.profiles
    FOR ALL
    TO service_role
    USING (TRUE)
    WITH CHECK (TRUE);

-- ---- matches ----
-- Public read access for match centre
DROP POLICY IF EXISTS "matches_public_select" ON public.matches;
CREATE POLICY "matches_public_select"
    ON public.matches
    FOR SELECT
    TO anon, authenticated
    USING (TRUE);

-- Writes restricted strictly to service_role
DROP POLICY IF EXISTS "matches_service_role_all" ON public.matches;
CREATE POLICY "matches_service_role_all"
    ON public.matches
    FOR ALL
    TO service_role
    USING (TRUE)
    WITH CHECK (TRUE);

-- ---- balls ----
-- Public read access for live scoreboard & ball-by-ball replay
DROP POLICY IF EXISTS "balls_public_select" ON public.balls;
CREATE POLICY "balls_public_select"
    ON public.balls
    FOR SELECT
    TO anon, authenticated
    USING (TRUE);

-- Writes restricted strictly to service_role
DROP POLICY IF EXISTS "balls_service_role_all" ON public.balls;
CREATE POLICY "balls_service_role_all"
    ON public.balls
    FOR ALL
    TO service_role
    USING (TRUE)
    WITH CHECK (TRUE);

-- ---- predictions ----
-- Authenticated users can read only their own predictions
-- (Aggregate leaderboard is computed server-side via service_role)
DROP POLICY IF EXISTS "predictions_select_own" ON public.predictions;
CREATE POLICY "predictions_select_own"
    ON public.predictions
    FOR SELECT
    TO authenticated
    USING ((SELECT auth.uid()) = user_id);

-- Authenticated users can insert only their own predictions
DROP POLICY IF EXISTS "predictions_insert_own" ON public.predictions;
CREATE POLICY "predictions_insert_own"
    ON public.predictions
    FOR INSERT
    TO authenticated
    WITH CHECK ((SELECT auth.uid()) = user_id);

-- Updates/scoring and leaderboard aggregation restricted to service_role
DROP POLICY IF EXISTS "predictions_service_role_all" ON public.predictions;
CREATE POLICY "predictions_service_role_all"
    ON public.predictions
    FOR ALL
    TO service_role
    USING (TRUE)
    WITH CHECK (TRUE);

-- ---- chat_messages ----
-- Public read access for live match chat feed
DROP POLICY IF EXISTS "chat_messages_public_select" ON public.chat_messages;
CREATE POLICY "chat_messages_public_select"
    ON public.chat_messages
    FOR SELECT
    TO anon, authenticated
    USING (TRUE);

-- Authenticated users can insert only their own chat messages
DROP POLICY IF EXISTS "chat_messages_insert_own" ON public.chat_messages;
CREATE POLICY "chat_messages_insert_own"
    ON public.chat_messages
    FOR INSERT
    TO authenticated
    WITH CHECK ((SELECT auth.uid()) = user_id);

-- Moderation deletes and server-side management restricted to service_role
DROP POLICY IF EXISTS "chat_messages_service_role_all" ON public.chat_messages;
CREATE POLICY "chat_messages_service_role_all"
    ON public.chat_messages
    FOR ALL
    TO service_role
    USING (TRUE)
    WITH CHECK (TRUE);

-- ---- innings_summaries ----
-- Public read access for AI innings highlights
DROP POLICY IF EXISTS "innings_summaries_public_select" ON public.innings_summaries;
CREATE POLICY "innings_summaries_public_select"
    ON public.innings_summaries
    FOR SELECT
    TO anon, authenticated
    USING (TRUE);

-- Writes restricted strictly to service_role
DROP POLICY IF EXISTS "innings_summaries_service_role_all" ON public.innings_summaries;
CREATE POLICY "innings_summaries_service_role_all"
    ON public.innings_summaries
    FOR ALL
    TO service_role
    USING (TRUE)
    WITH CHECK (TRUE);

-- -----------------------------------------------------------------------------
-- 6. Idempotent Seed Data
-- -----------------------------------------------------------------------------

INSERT INTO public.matches (id, team_a, team_b, status, current_innings)
VALUES ('demo', 'India', 'Australia', 'live', 1)
ON CONFLICT (id) DO NOTHING;
