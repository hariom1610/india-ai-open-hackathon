-- =============================================================================
-- Krikbuzz Live - Prediction status & void tracking (003_prediction_status.sql)
-- Idempotent migration: safe to run multiple times.
-- - Adds status ('pending', 'scored', 'void') and void_reason to public.predictions
-- - Backfills status = 'scored' for previously scored rows
-- - Adds partial index for leaderboard aggregation excluding voided rows
-- =============================================================================

ALTER TABLE public.predictions
    ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'pending',
    ADD COLUMN IF NOT EXISTS void_reason TEXT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
        WHERE nsp.nspname = 'public'
          AND rel.relname = 'predictions'
          AND con.conname = 'predictions_status_check'
    ) THEN
        ALTER TABLE public.predictions
            ADD CONSTRAINT predictions_status_check
            CHECK (status IN ('pending', 'scored', 'void'));
    END IF;
END;
$$;

-- Backfill rows that were already scored before this migration ran.
UPDATE public.predictions
SET status = 'scored'
WHERE scored = TRUE
  AND status = 'pending';

CREATE INDEX IF NOT EXISTS idx_predictions_match_game_leaderboard
    ON public.predictions (match_id, game_no, status)
    WHERE scored = TRUE AND status <> 'void';
