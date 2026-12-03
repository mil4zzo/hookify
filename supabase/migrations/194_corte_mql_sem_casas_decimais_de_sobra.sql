-- 194: o corte de MQL é gravado sempre na forma mais curta do número (80, nunca 80.0).
--
-- `packs.mql_leadscore_min` é `numeric` sem escala fixa: o Postgres guarda as casas com
-- que o número CHEGOU. O backend manda float (`80.0`) e gravações antigas mandaram
-- inteiro (`80`): os dois são o mesmo número — comparação numérica (`=`, `distinct`,
-- `>=`) os trata como iguais —, mas o TEXTO difere. Um `::text` numa comparação (o
-- primeiro rascunho da 193 fez isso) separava dois packs com o mesmo corte.
--
-- A raiz é a coluna aceitar o mesmo número com escalas diferentes. Um gatilho normaliza
-- TODA gravação (backend, funções de pasta, SQL à mão), e o backfill acerta as linhas
-- antigas. Medido antes (2026-12-03): 30 packs mudam (80.0→80, 1.0→1, 10.0→10); o valor
-- não muda, só as casas. `updated_at` não é tocado (não há gatilho que o mexa), então o
-- carimbo de frescor do Manager não muda e nenhum cache é jogado fora.
BEGIN;

CREATE OR REPLACE FUNCTION public.packs_mql_leadscore_min_trim_scale()
RETURNS trigger
LANGUAGE plpgsql
SET search_path TO 'public'
AS $$
begin
  new.mql_leadscore_min := trim_scale(new.mql_leadscore_min);
  return new;
end;
$$;

REVOKE ALL ON FUNCTION public.packs_mql_leadscore_min_trim_scale() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.packs_mql_leadscore_min_trim_scale() FROM anon;
REVOKE ALL ON FUNCTION public.packs_mql_leadscore_min_trim_scale() FROM authenticated;

CREATE TRIGGER packs_mql_leadscore_min_trim_scale
BEFORE INSERT OR UPDATE OF mql_leadscore_min ON public.packs
FOR EACH ROW EXECUTE FUNCTION public.packs_mql_leadscore_min_trim_scale();

UPDATE public.packs
SET mql_leadscore_min = trim_scale(mql_leadscore_min)
WHERE mql_leadscore_min::text IS DISTINCT FROM trim_scale(mql_leadscore_min)::text;

COMMENT ON FUNCTION public.packs_mql_leadscore_min_trim_scale() IS
  '194: grava o corte de MQL na forma mais curta (80, nunca 80.0) — o mesmo número nunca com dois textos.';

COMMIT;
