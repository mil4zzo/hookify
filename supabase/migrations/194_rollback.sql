-- Volta atrás da 194: tira o gatilho. Os valores já normalizados ficam como estão (são o
-- mesmo número; não há o que desfazer).
BEGIN;
DROP TRIGGER IF EXISTS packs_mql_leadscore_min_trim_scale ON public.packs;
DROP FUNCTION IF EXISTS public.packs_mql_leadscore_min_trim_scale();
COMMIT;
