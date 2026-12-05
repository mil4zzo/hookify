-- Volta atrás da 200: devolve o SET (que não valia) e o comentário antigo.
BEGIN;
ALTER FUNCTION public.detect_pack_conflicts(uuid[], uuid) SET statement_timeout TO '20s';
COMMENT ON FUNCTION public.detect_pack_conflicts(uuid[], uuid) IS 'Pares de packs acessiveis ao ator que compartilham ao menos um (ad_id, dia) — qualquer dono, desde a 145. Le o pertencimento do mapa, sem pre-filtro por metadado do pack: janela e ad_ids do pack podem estar defasados do mapa e esconderiam conflito real (146). statement_timeout proprio de 25s porque o papel de servico do PostgREST so tem 8s.';
COMMIT;
