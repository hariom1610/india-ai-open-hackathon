-- =============================================================================
-- Krikbuzz Live - Always-live demo with game_no & atomic seq (002_game_no.sql)
-- Idempotent migration: safe to run multiple times.
-- - Adds current_game_no and last_seq to public.matches
-- - Adds game_no to public.balls, public.predictions, public.innings_summaries
-- - Includes game_no in unique keys for balls, predictions, innings_summaries
-- - Recovers 'demo' if already stuck in status = 'completed'
-- =============================================================================

-- 1. Columns (idempotent)
ALTER TABLE public.matches
    ADD COLUMN IF NOT EXISTS current_game_no INT NOT NULL DEFAULT 1 CHECK (current_game_no >= 1),
    ADD COLUMN IF NOT EXISTS last_seq INT NOT NULL DEFAULT 0 CHECK (last_seq >= 0);

ALTER TABLE public.balls
    ADD COLUMN IF NOT EXISTS game_no INT NOT NULL DEFAULT 1 CHECK (game_no >= 1);

ALTER TABLE public.predictions
    ADD COLUMN IF NOT EXISTS game_no INT NOT NULL DEFAULT 1 CHECK (game_no >= 1);

ALTER TABLE public.innings_summaries
    ADD COLUMN IF NOT EXISTS game_no INT NOT NULL DEFAULT 1 CHECK (game_no >= 1);

-- 2. Replace unique constraints to include game_no (idempotent)
DO $$
DECLARE
    cname TEXT;
BEGIN
    -- public.balls: UNIQUE (match_id, seq) -> UNIQUE (match_id, game_no, seq)
    FOR cname IN
        SELECT con.conname
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
        WHERE nsp.nspname = 'public'
          AND rel.relname = 'balls'
          AND con.contype = 'u'
          AND (
              SELECT array_agg(att.attname::text ORDER BY u.ord)
              FROM unnest(con.conkey) WITH ORDINALITY AS u(attnum, ord)
              JOIN pg_attribute att ON att.attrelid = rel.oid AND att.attnum = u.attnum
          ) = ARRAY['match_id', 'seq']
    LOOP
        EXECUTE format('ALTER TABLE public.balls DROP CONSTRAINT %I', cname);
    END LOOP;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
        WHERE nsp.nspname = 'public'
          AND rel.relname = 'balls'
          AND con.contype = 'u'
          AND (
              SELECT array_agg(att.attname::text ORDER BY u.ord)
              FROM unnest(con.conkey) WITH ORDINALITY AS u(attnum, ord)
              JOIN pg_attribute att ON att.attrelid = rel.oid AND att.attnum = u.attnum
          ) = ARRAY['match_id', 'game_no', 'seq']
    ) THEN
        ALTER TABLE public.balls
            ADD CONSTRAINT balls_match_game_seq_key UNIQUE (match_id, game_no, seq);
    END IF;

    -- public.predictions: UNIQUE (match_id, user_id, innings, over_num)
    --   -> UNIQUE (match_id, game_no, user_id, innings, over_num)
    FOR cname IN
        SELECT con.conname
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
        WHERE nsp.nspname = 'public'
          AND rel.relname = 'predictions'
          AND con.contype = 'u'
          AND (
              SELECT array_agg(att.attname::text ORDER BY u.ord)
              FROM unnest(con.conkey) WITH ORDINALITY AS u(attnum, ord)
              JOIN pg_attribute att ON att.attrelid = rel.oid AND att.attnum = u.attnum
          ) = ARRAY['match_id', 'user_id', 'innings', 'over_num']
    LOOP
        EXECUTE format('ALTER TABLE public.predictions DROP CONSTRAINT %I', cname);
    END LOOP;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
        WHERE nsp.nspname = 'public'
          AND rel.relname = 'predictions'
          AND con.contype = 'u'
          AND (
              SELECT array_agg(att.attname::text ORDER BY u.ord)
              FROM unnest(con.conkey) WITH ORDINALITY AS u(attnum, ord)
              JOIN pg_attribute att ON att.attrelid = rel.oid AND att.attnum = u.attnum
          ) = ARRAY['match_id', 'game_no', 'user_id', 'innings', 'over_num']
    ) THEN
        ALTER TABLE public.predictions
            ADD CONSTRAINT predictions_match_game_user_innings_over_key
            UNIQUE (match_id, game_no, user_id, innings, over_num);
    END IF;

    -- public.innings_summaries: UNIQUE (match_id, innings)
    --   -> UNIQUE (match_id, game_no, innings)
    FOR cname IN
        SELECT con.conname
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
        WHERE nsp.nspname = 'public'
          AND rel.relname = 'innings_summaries'
          AND con.contype = 'u'
          AND (
              SELECT array_agg(att.attname::text ORDER BY u.ord)
              FROM unnest(con.conkey) WITH ORDINALITY AS u(attnum, ord)
              JOIN pg_attribute att ON att.attrelid = rel.oid AND att.attnum = u.attnum
          ) = ARRAY['match_id', 'innings']
    LOOP
        EXECUTE format('ALTER TABLE public.innings_summaries DROP CONSTRAINT %I', cname);
    END LOOP;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
        WHERE nsp.nspname = 'public'
          AND rel.relname = 'innings_summaries'
          AND con.contype = 'u'
          AND (
              SELECT array_agg(att.attname::text ORDER BY u.ord)
              FROM unnest(con.conkey) WITH ORDINALITY AS u(attnum, ord)
              JOIN pg_attribute att ON att.attrelid = rel.oid AND att.attnum = u.attnum
          ) = ARRAY['match_id', 'game_no', 'innings']
    ) THEN
        ALTER TABLE public.innings_summaries
            ADD CONSTRAINT innings_summaries_match_game_innings_key
            UNIQUE (match_id, game_no, innings);
    END IF;
END;
$$;

-- 3. Indexes for per-game queries and retention pruning (idempotent)
CREATE INDEX IF NOT EXISTS idx_balls_match_game_seq
    ON public.balls (match_id, game_no, seq);

CREATE INDEX IF NOT EXISTS idx_balls_match_game_innings_over
    ON public.balls (match_id, game_no, innings, over_num);

CREATE INDEX IF NOT EXISTS idx_predictions_match_game_innings_over
    ON public.predictions (match_id, game_no, innings, over_num);

CREATE INDEX IF NOT EXISTS idx_predictions_match_game_scored
    ON public.predictions (match_id, game_no, scored)
    WHERE scored = TRUE;

CREATE INDEX IF NOT EXISTS idx_innings_summaries_match_game_innings
    ON public.innings_summaries (match_id, game_no, innings);

-- 4. Ensure 'demo' match exists and sync last_seq / current_game_no from existing balls
INSERT INTO public.matches (id, team_a, team_b, status, current_innings, current_game_no, last_seq)
VALUES ('demo', 'India', 'Australia', 'live', 1, 1, 0)
ON CONFLICT (id) DO NOTHING;

UPDATE public.matches m
SET last_seq = GREATEST(
        m.last_seq,
        COALESCE((SELECT MAX(b.seq) FROM public.balls b WHERE b.match_id = m.id), 0)
    ),
    current_game_no = GREATEST(
        m.current_game_no,
        COALESCE((SELECT MAX(b.game_no) FROM public.balls b WHERE b.match_id = m.id), 1)
    );

-- 5. Recover 'demo' if stuck in status = 'completed'
-- Advance current_game_no when the completed game already has recorded balls,
-- so the demo immediately resumes live without resetting seq.
UPDATE public.matches m
SET current_game_no = CASE
        WHEN EXISTS (
            SELECT 1
            FROM public.balls b
            WHERE b.match_id = m.id AND b.game_no = m.current_game_no
        ) THEN m.current_game_no + 1
        ELSE m.current_game_no
    END,
    current_innings = 1,
    status = 'live'
WHERE m.id = 'demo'
  AND m.status = 'completed';
