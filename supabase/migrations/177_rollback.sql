-- Rollback da 177. O backend volta junto (MESSAGE_FIELDS pede as colunas).
BEGIN;
DROP INDEX IF EXISTS public.chat_messages_feedback_idx;
ALTER TABLE public.chat_messages
  DROP COLUMN IF EXISTS feedback_rating,
  DROP COLUMN IF EXISTS feedback_text,
  DROP COLUMN IF EXISTS feedback_at;
COMMIT;
