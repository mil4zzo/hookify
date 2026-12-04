-- Volta atras da 197: tira o parametro do evento. Depois deste arquivo, reaplique a 196
-- (psql -v ON_ERROR_STOP=1 -f supabase/migrations/196_chat_manager_rankings.sql).
-- A conferencia chat x Manager do deploy passa a acusar `results` divergente (sem evento).
DROP FUNCTION IF EXISTS public.chat_manager_rankings(uuid, uuid, date, date, text, uuid[], text, text, text, date[], integer, text);
