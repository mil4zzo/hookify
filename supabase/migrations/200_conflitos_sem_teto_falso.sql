-- 200: tira o `statement_timeout` próprio de detect_pack_conflicts, que nunca valeu.
--
-- O SET da função roda dentro do comando sem rearmar o teto dele (mesma descoberta da
-- 199). Quem chama é o backend pelo papel de serviço, então o teto real sempre foi o
-- de 8 s do `authenticator` — nem os 25 s da 146 nem os 20 s da 159 chegaram a valer.
--
-- Por que não fazer os 20 s valerem: exigiria subir o teto do papel de serviço inteiro
-- (refresh incluso) ou liberar a função ao usuário logado, que passa o "quem pergunta"
-- por parâmetro (furo entre contas sem trava extra). E cabe nos 8 s: medido em
-- 2026-12-04, 1.043 chamadas desde 16/09, média 1,5 s, pior 5,4 s. Se crescer, o
-- caminho é a função ficar mais barata (grafo incremental), não esperar mais.
--
-- Sem mudança de comportamento. Volta atrás: 200_rollback.sql.
BEGIN;

ALTER FUNCTION public.detect_pack_conflicts(uuid[], uuid) RESET statement_timeout;

COMMENT ON FUNCTION public.detect_pack_conflicts(uuid[], uuid) IS 'Pares de packs acessiveis ao ator que compartilham ao menos um (ad_id, dia) — qualquer dono, desde a 145. Le o pertencimento do mapa, sem pre-filtro por metadado do pack: janela e ad_ids do pack podem estar defasados do mapa e esconderiam conflito real (146). Roda no teto de 8 s do papel de servico (200: SET statement_timeout na funcao nao muda o teto do comando).';

-- Prova: nenhuma função do schema public com teto próprio (só enganaria quem lê), e o
-- search_path da função continua lá.
DO $$
DECLARE
  r record;
BEGIN
  FOR r IN SELECT p.oid::regprocedure AS f, p.proconfig FROM pg_proc p
           WHERE p.pronamespace = 'public'::regnamespace
             AND array_to_string(p.proconfig, ',') LIKE '%statement_timeout%' LOOP
    RAISE EXCEPTION '200: % tem statement_timeout próprio, que não vale: %', r.f, r.proconfig;
  END LOOP;
  IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE oid = 'public.detect_pack_conflicts(uuid[], uuid)'::regprocedure
                 AND 'search_path=public' = ANY(proconfig)) THEN
    RAISE EXCEPTION '200: detect_pack_conflicts perdeu o search_path';
  END IF;
END;
$$;

COMMIT;
