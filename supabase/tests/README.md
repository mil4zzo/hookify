# Testes SQL

Testes de mecanismos que vivem no banco (triggers, funções, RPCs). Cada arquivo roda
numa transação e termina em `ROLLBACK`: não deixa rastro. **Nunca rodar em produção** —
o alvo é um Postgres local com o schema (e, idealmente, os dados) restaurados do dump.

## Laboratório local

```bash
# 1. dump do remoto (schema + dados de public; ~90 MB)
pg_dump "$DB_URL" -Fc --schema=public --no-owner --no-acl \
  --exclude-table-data=public.meta_api_usage -f hookify.dump

# 2. banco local (Postgres 17) com os stubs que o schema do Supabase exige:
#    roles anon/authenticated/service_role, schema auth com auth.users e auth.uid()
createdb hookify_lab
psql -d hookify_lab -f supabase/tests/lab_prep.sql
pg_restore -d hookify_lab --no-owner --no-acl --section=pre-data --section=data hookify.dump
psql -d hookify_lab -c "insert into auth.users(id) select distinct user_id from public.packs on conflict do nothing"
pg_restore -d hookify_lab --no-owner --no-acl --section=post-data hookify.dump   # erros de "já existe" são normais

# 3. aplicar as migrations sob teste (o teste da 128 cobre a 129: mesma tabela, read model completo)
psql -d hookify_lab -v ON_ERROR_STOP=1 -f supabase/migrations/128_rollup_de_performance_conversoes_e_leads.sql
psql -d hookify_lab -v ON_ERROR_STOP=1 -f supabase/migrations/129_read_model_completo_ad_performance_daily.sql
```

## Rodar um teste

```bash
psql -d hookify_lab -X -v ON_ERROR_STOP=1 -f supabase/tests/128_rollup_de_performance.test.sql
# → "OK: N asserções" e código 0; ou para na primeira asserção com o esperado/obtido
```

## Sabotagem (obrigatória para teste novo)

Um teste que nunca falhou não provou nada. Desabilite o mecanismo e confirme que o
teste **falha**:

```bash
# injeta a sabotagem logo após o BEGIN e roda; o exit code TEM de ser diferente de 0
sed '0,/^BEGIN;/s//BEGIN;\nALTER TABLE public.ad_metrics DISABLE TRIGGER ad_metrics_rollup_sync_upd;/' \
  supabase/tests/128_rollup_de_performance.test.sql | psql -d hookify_lab -X -v ON_ERROR_STOP=1
# esperado: ERROR:  FALHOU: B conv após update de actions
```

Sabotagens já provadas para o 128 (2026-08-26): trigger de UPDATE desligado → falha em B;
trigger de INSERT desligado → falha em A; FK sem `ON UPDATE CASCADE` → falha em G.

## Diferenciais (rota/RPC antiga × nova, sobre os dados do laboratório)

Toda troca de cálculo passa por um diferencial contra a versão anterior antes do cutover.
Dois scripts, ambos recusam URL do Supabase:

| Script | O que compara | Como fala com o banco |
|---|---|---|
| `backend/scripts/diff_rankings_rollup.py` | RPC do Manager: v116 × v130 (`--series`, `--v132`) | `psql` (sem driver Python) |
| `backend/scripts/diff_entity_routes.py` | As 7 rotas de detalhe: código Python ANTIGO (carregado do git, `--old-ref`) × rotas novas sobre `fetch_entity_performance_v133` (migration 133) | `psycopg` — instale só no venv de laboratório: `pip install "psycopg[binary]"` (não está no requirements: produção fala PostgREST) |

O segundo executa as duas implementações no mesmo processo com um cliente Supabase
falso que traduz o query builder do PostgREST para SQL (ordem física por `ctid` sem
ORDER BY — a paginação por offset da rota antiga exige ordem estável entre páginas).
Aplique a migration 133 no lab antes de rodar:

```bash
psql -d hookify_lab -v ON_ERROR_STOP=1 -f supabase/migrations/133_detalhe_de_entidade_no_read_model.sql
LAB_URL=postgresql://postgres@127.0.0.1:5433/hookify_lab backend/venv/Scripts/python backend/scripts/diff_entity_routes.py
```

O cabeçalho de cada script lista o que é exato e o que é tolerado (e por quê). Critério
de saída: zero divergências não classificadas.

## Migration 140 (planilha flexível)

```bash
psql -d hookify_lab -X -v ON_ERROR_STOP=1 -f supabase/tests/140_planilha_flexivel.test.sql
# → "OK: 26 asserções" (~3 min: a C1 roda a checagem de consistência real do usuário inteiro)
```

Sabotagens provadas em 2026-09-03 (o teste TEM de falhar com cada uma):
- `ALTER TABLE public.ad_metrics DISABLE TRIGGER ad_metrics_rollup_sync_upd;` após o BEGIN → falha em A2;
- `ad_performance_rollup_consistency_check` com `NULL::jsonb` no lugar de `d.custom_hist` no CTE `stored` → falha em C1
  (a função da 128 nem roda: `EXCEPT` com número de colunas diferente da `derive_row` nova);
- `fetch_manager_performance_base_v140` com `max(v.value::bigint)` em vez de `sum(...)` no `custom_by_group` → falha em D1.

## Numeracao de migration

O proximo numero e o maior de TODOS os branches, nao so do atual (`CLAUDE.md`, secao
Database). O pre-commit roda `supabase/check_migration_numbers.sh` e recusa numero ja
usado; para checar a mao: `sh supabase/check_migration_numbers.sh`.

## Migrations 149 e 150 (privilegios e sandbox do Chat Analista)

**Depois de aplicar a 149 no lab, feche também o default do papel do lab** — a 149
revoga o default global `FOR ROLE postgres`, mas aqui as migrations rodam como
`hookify_lab`, então toda função criada depois nasceria executável por PUBLIC e a prova
da 150 aborta ("chat_readonly executa funcao alem de scope/urlencode"):

```bash
psql -d hookify_lab -c "REVOKE EXECUTE ON ALL ROUTINES IN SCHEMA public FROM PUBLIC" \
  -c "ALTER DEFAULT PRIVILEGES FOR ROLE hookify_lab REVOKE EXECUTE ON ROUTINES FROM PUBLIC"
```

Testes da 150 além do sandbox: `150_lease.test.sql` (claim/release, como `hookify_lab`)
e `150_rls.test.sql` (leitura só do próprio usuário, como `authenticated` + claims).

Testes de **privilegio** so valem num lab restaurado **com owners e ACLs** — o roteiro
acima usa `--no-owner --no-acl`, o que deixa tudo da `hookify_lab` sem GRANT nenhum.
Para estes dois, restaure assim (roles `postgres` e `supabase_admin` precisam existir):

```bash
pg_dump "$DB_URL" -Fc --schema=public --exclude-table-data=public.meta_api_usage -f hookify.dump
psql -d postgres -c "drop database if exists hookify_lab" -c "create database hookify_lab"
psql -d hookify_lab -f supabase/tests/lab_prep.sql
psql -d hookify_lab -c "alter schema public owner to pg_database_owner" \
  -c "grant usage on schema public to anon, authenticated, service_role, postgres"
pg_restore -d hookify_lab --section=pre-data --section=data hookify.dump     # COM owners e ACLs
psql -d hookify_lab -c "insert into auth.users(id) select distinct user_id from public.packs on conflict do nothing"
pg_restore -d hookify_lab --section=post-data hookify.dump
# FKs para auth.users falham para usuarios sem pack: insira os ids de subscriptions,
# pack_shares (owner_id, grantee_id), google_accounts, facebook_connections em
# auth.users e recrie as 6 constraints (schema.sql, "REFERENCES auth.users").
```

Paridade com producao: compare `has_function_privilege` par a par (148 pares em
2026-09-08), nao o md5 de `proacl` — a ordem das entradas muda com re-grant.

```bash
# 149 — aplicar como postgres (e como o psql de producao roda), depois o teste
(echo "SET ROLE postgres;"; cat supabase/migrations/147_execute_de_funcoes_deixa_de_ser_public.sql) | psql -d hookify_lab -X -v ON_ERROR_STOP=1
psql -d hookify_lab -X -v ON_ERROR_STOP=1 -f supabase/tests/147_execute_nao_e_public.test.sql   # OK: 14 assercoes
# sabotagens: rodar ANTES da 149 (falha A0); aplicar 147_rollback.sql (falha A0)

# 150 — aplicar, dar senha de lab ao papel, abrir um escopo e testar COMO chat_readonly
(echo "SET ROLE postgres;"; cat supabase/migrations/148_chat_schema.sql) | psql -d hookify_lab -X -v ON_ERROR_STOP=1
psql -d hookify_lab -c "alter role chat_readonly password 'lab_chat'"
TOKEN=$(psql -d hookify_lab -At -c "select public.chat_open_scope('[{\"pack_id\":\"<pack>\",\"owner_id\":\"<dono>\"}]', <conv_key_id>, <mql_cut>, '<ini>', '<fim>', 900)")
PGPASSWORD=lab_chat psql -U chat_readonly -d hookify_lab -X -v ON_ERROR_STOP=1 -v token="$TOKEN" -f supabase/tests/148_sandbox.test.sql   # OK: 25 checagens
python supabase/tests/148_diferencial.py    # OK — zero divergencias (pack proprio + compartilhado)
# sabotagens do sandbox: rodar como hookify_lab (S1); grant select on ad_metrics (S1); grant service_role (S5)
# sabotagem do diferencial: chat.scope() devolvendo conv_key_id+1 -> centenas de divergencias
```

