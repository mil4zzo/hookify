-- Diferencial da 196 em PRODUÇÃO, dentro de uma transação desfeita no fim (nada fica).
-- Da raiz do repo (a migration sem BEGIN/COMMIT, senão o COMMIT dela gravaria de verdade):
--   sed -e '/^BEGIN;$/d' -e '/^COMMIT;$/d' supabase/migrations/196_chat_manager_rankings.sql > /tmp/196_body.sql
--   psql "$DB" -X -v ON_ERROR_STOP=1 -v body=/tmp/196_body.sql -f backend/scripts/diff_v196.sql
\set actor '''c08d94e8-9afa-492b-a041-1d8b55055953'''
\set packs 'array[''354a529b-a254-4474-876d-454edc24ab08'',''a8522861-a801-47dc-9c78-2cd43d73468a'']::uuid[]'
begin;
\i :body
create temp table t_scope on commit drop as
  select (public.chat_open_scope(:actor::uuid, :packs, null, 300)->>'token')::uuid as token;

-- 1. Igual à chamada do Manager (como o usuário), linha a linha, nos 3 agrupamentos.
do $$
declare g text; a jsonb; b jsonb; tk uuid := (select token from t_scope);
begin
  foreach g in array array['ad_name','adset_id','campaign_id'] loop
    select jsonb_agg(x::jsonb) into a from public.chat_manager_rankings(tk, 'c08d94e8-9afa-492b-a041-1d8b55055953',
      '2026-11-28','2026-12-03', g, array['354a529b-a254-4474-876d-454edc24ab08','a8522861-a801-47dc-9c78-2cd43d73468a']::uuid[],
      p_lead_period_starts => array['2026-11-30','2026-12-05']::date[]) x;
    perform set_config('request.jwt.claims', '{"sub":"c08d94e8-9afa-492b-a041-1d8b55055953"}', true);
    select jsonb_agg(x::jsonb) into b from public.fetch_manager_rankings_v184('c08d94e8-9afa-492b-a041-1d8b55055953',
      '2026-11-28','2026-12-03', g, array['354a529b-a254-4474-876d-454edc24ab08','a8522861-a801-47dc-9c78-2cd43d73468a']::uuid[],
      p_include_leadscore => true, p_include_available_conversion_types => false, p_limit => 5000,
      p_lead_period_starts => array['2026-11-30','2026-12-05']::date[]) x;
    perform set_config('request.jwt.claims', '', true);
    raise notice '% igual=% bytes=%', g, a = b, length(a::text);
    if a is distinct from b then raise exception 'DIVERGE em %', g; end if;
  end loop;
end $$;

-- 2. Recusas.
do $$
declare tk uuid := (select token from t_scope); n int := 0;
begin
  begin perform public.chat_manager_rankings(gen_random_uuid(), 'c08d94e8-9afa-492b-a041-1d8b55055953','2026-11-28','2026-12-03','ad_name', array['354a529b-a254-4474-876d-454edc24ab08']::uuid[]);
  exception when insufficient_privilege then n := n + 1; end;
  begin perform public.chat_manager_rankings(tk, 'c08d94e8-9afa-492b-a041-1d8b55055953','2026-11-28','2026-12-03','ad_name', array['85904d45-3dea-481e-8ef5-abd381b97ddd']::uuid[]);
  exception when insufficient_privilege then n := n + 1; end;
  begin perform public.chat_manager_rankings(tk, 'c08d94e8-9afa-492b-a041-1d8b55055953','2026-01-01','2026-12-03','ad_name', array['354a529b-a254-4474-876d-454edc24ab08']::uuid[]);
  exception when invalid_parameter_value then n := n + 1; end;
  update chat.query_scopes set expires_at = now() - interval '1 second' where token = tk;
  begin perform public.chat_manager_rankings(tk, 'c08d94e8-9afa-492b-a041-1d8b55055953','2026-11-28','2026-12-03','ad_name', array['354a529b-a254-4474-876d-454edc24ab08']::uuid[]);
  exception when insufficient_privilege then n := n + 1; end;
  raise notice 'recusas=%/4', n;
  if n <> 4 then raise exception 'recusa faltando'; end if;
end $$;

-- 3. Quem executa.
select 'anon='||has_function_privilege('anon','public.chat_manager_rankings(uuid,uuid,date,date,text,uuid[],text,text,text,date[],integer)','execute')
     ||' authenticated='||has_function_privilege('authenticated','public.chat_manager_rankings(uuid,uuid,date,date,text,uuid[],text,text,text,date[],integer)','execute')
     ||' service_role='||has_function_privilege('service_role','public.chat_manager_rankings(uuid,uuid,date,date,text,uuid[],text,text,text,date[],integer)','execute');
rollback;
