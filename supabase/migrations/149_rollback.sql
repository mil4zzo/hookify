-- Rollback da 149: devolve o estado EXATO de antes — EXECUTE a PUBLIC apenas nas
-- 21 rotinas que o tinham (12 SECURITY DEFINER + 9 auxiliares; as outras 16 ja
-- eram fechadas por migrations anteriores e continuam fechadas) e o built-in de
-- PUBLIC nos default privileges globais do papel postgres. Lista conferida par a
-- par contra producao em 2026-09-08 (148 pares funcao x papel identicos ao lab).
-- So para emergencia (uma tela do app quebrando com 42501 depois do deploy);
-- nao e para ficar aplicado.
BEGIN;

DO $$
DECLARE f record;
BEGIN
  FOR f IN
    SELECT p.oid::regprocedure AS sig
    FROM pg_proc p
    WHERE p.pronamespace = 'public'::regnamespace
      AND p.proname IN (
        'ad_performance_rollup_rebuild', 'ad_performance_rollup_sync_ins',
        'ad_performance_rollup_sync_upd', 'fetch_entity_performance_v145',
        'fetch_manager_performance_base_v145', 'fetch_manager_performance_series_v145',
        'fetch_manager_rankings_core_v2', 'fetch_manager_rankings_retention_v2',
        'fetch_manager_rankings_series_v2', 'handle_new_user_subscription',
        'purge_pack_action_log', 'set_subscriptions_updated_at',
        -- auxiliares (nao SECURITY DEFINER) que tambem tinham PUBLIC
        'ad_performance_curve_point', 'ad_performance_derive_conversions',
        'ad_performance_derive_leads', 'ad_performance_derive_row',
        'ad_performance_parse_value', 'ad_performance_rollup_consistency_check',
        'check_plan_cache_mode_gaps', 'preserve_ads_meta_created_time',
        'set_updated_at')
  LOOP
    EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO PUBLIC', f.sig);
  END LOOP;
END $$;

ALTER DEFAULT PRIVILEGES FOR ROLE postgres GRANT EXECUTE ON ROUTINES TO PUBLIC;

COMMIT;
