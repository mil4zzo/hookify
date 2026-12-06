# Pendências — regra de imagem (170/171/172) e Chat Analista

Estado em 2026-09-20, **depois da subida**. Escrito para sobreviver à troca de sessão:
cada item diz o que falta, onde mexer e como provar.

---

## 1. Regra de imagem — ✅ EM PRODUÇÃO

**O que ela faz:** o app parou de contar métrica de vídeo fantasma de anúncio de imagem —
nas linhas e médias do Manager (170), no sparkline e no modal (171) e na curva de retenção
(172). Mais o classificador de mídia, que passou a exigir plays **proporcionais** às
impressões quando há entrega suficiente.

Aplicadas em produção em 20/09, nesta ordem, com deploy do backend em seguida
(commit `ae2f9df`). Conferido com dado real no pack "Wealth - Perpétuo":

- 202 linhas de imagem, **6 tinham play fantasma** → zeradas; 144 linhas de vídeo,
  **zero mudanças**. Um anúncio com 466 mil impressões mostrava hook de 23% inexistente.
- A curva: a v2 desenhava 22 pontos de retenção para um anúncio de **imagem**; a 172
  devolve `[]`.
- A série devolve `hook: null` para imagem — o "não se aplica".
- O backend em produção responde `v170` / `v171` / `v172` nos três botões de rollback.

**Volta atrás sem deploy:** `ANALYTICS_MANAGER_COLUMNS_RPC=fetch_manager_rankings_v162`
(linhas), `ANALYTICS_ENTITY_RPC=fetch_entity_performance_v158` (modal),
`ANALYTICS_RETENTION_RPC=fetch_manager_rankings_retention_v2` (curva). A série volta por
SQL (`171_rollback.sql`). Os três avisam no log se o valor não estiver na lista.

**✅ Schema regenerado** (`9808892` pela outra sessão; `18377c5` completou com a 173).

**⚠️ Incidente causado por este deploy:** o `main` já tinha código da etapa 2 do período
chamando as migrations 166/167, que não estavam em produção. O deploy de 20/09 conferiu
só a 170-172 e derrubou toda atualização de pack até a outra sessão aplicar as duas, à
00h40 de 21/09. Lição registrada em `parallel_worktrees_migration_numbers_and_history`.

---

## 2. Copy e headline do criativo dinâmico — ✅ RESOLVIDO (falta a recoleta)

Commit `0d31776`, em produção. O texto já chegava na mesma resposta da Meta
(`adcreatives{asset_feed_spec}`) e era descartado pelo spec enxuto do `merge_details`.
Agora `bodies`/`titles`/`descriptions` são guardados **como lista**, na forma da Meta —
eleger "a" copy de um anúncio que tem três inventaria informação.

Provado de ponta a ponta com o anúncio real `120252065366680782`: 3 copies e 2 headlines
preservadas; o `creative` passou de ~1.374 para 1.932 bytes (~40 MB sobre 530 MB).

**⚠️ A recoleta é preguiçosa.** No refresh, anúncio já gravado reusa o criativo do banco;
por isso existe o gatilho `_sem_copy_conhecida`, no mesmo formato do de
`video_owner_page_id`. **Cada pack só ganha a copy no seu próximo refresh** — e até lá
copy ausente não prova que o anúncio não tem texto. Vale medir depois de alguns refreshes:

```sql
select count(*) filter (where creative->'asset_feed_spec' ? 'bodies') as com_copy_dinamica
  from public.ads;   -- era 0 em 20/09
```

Falta decidir **como a tela mostra "3 variações de copy"** — hoje nenhuma tela lê
`creative.body` (a aba "Copy" do modal mostra a transcrição). Quem precisa é o chat.

---

## 3. Classificador de mídia — melhoria possível, ganho pequeno

O formato é gravado **por variação** (`ads.media_type`), e o dado mostra que ele é
propriedade do **criativo**: 0 de 2.283 nomes misturam vídeo e imagem. Um quarto degrau
("se uma irmã do mesmo nome tem `video_id` determinístico, adote") é semanticamente certo,
mas hoje corrigiria **2 anúncios**.

---

## 4. Chat Analista — o que falta para sair do laboratório

Pronto e provado no lab: sandbox por token, ferramentas, laço do agente com freios, rotas,
drawer, critério de validação, dicionário, diferenciais contra a tela (zero divergências) e
respostas reais do modelo.

**✅ `149` e `150` aplicadas em produção em 20/09.** A 149 foi ensaiada antes numa
transação revertida: os seis pares que perdem EXECUTE são exatamente os previstos, e as
funções novas da 170/171/172 não criaram nenhum par novo. Provado depois, em produção,
assumindo o papel: `chat_readonly` **não lê tabela de `public` e não executa a RPC do
Manager** — que era o furo. O schema `chat` tem as 4 views, o `sweep` está no pg_cron e
`authenticated` não enxerga o schema.

**Estado em 04/12:** senha do `chat_readonly` e `CHAT_DATABASE_URL` (pooler, porta 6543)
✅ no servidor — conectam (testado de dentro do container). Falta a CHAVE do modelo: a
`OPENAI_API_KEY` do servidor está vazia, e a conta da Anthropic recusa toda chamada com
"Identity verification is required" (claude-opus-5, opus-5-5 e sonnet-5-5 testados).
**Conferência automática chat × Manager (04/12):** `app/services/chat/parity.py` roda ao fim
de todo deploy — métricas comuns das views do chat × a função do Manager em uso, em produção,
2 packs próprios + 1 compartilhado, por variação e por nome. Primeira rodada: zero
divergências; sabotada (gasto ×1,0001 e MQL +1 no lado do chat): 13.764 divergências pegas.

Falta:

1. **Senha do `chat_readonly`**, fora do git. O papel nasceu **sem senha** (não
   autentica), então nada quebra enquanto isso não for feito:
   ```bash
   echo "alter role chat_readonly password :'pw';" | psql "$DB_URL" -v pw="$CHAT_DB_PASSWORD"
   ```
   ⚠️ Por **stdin**, não por `-c`: com `-c` o psql não substitui `:'pw'` e dá erro de
   sintaxe (testado em 21/09 — o cabeçalho da 150 traz a forma errada). A URL do chat
   pelo pooler usa o usuário `chat_readonly.<ref do projeto>`, porta 5432 (modo sessão);
   essa string vai em `CHAT_DATABASE_URL` no `.env` do servidor. **Nunca** a URL do
   `postgres`/service-role.
2. **Acabamento visual do drawer**: usa tokens que o main aposentou (`text-text`,
   `bg-secondary`, `rounded` sem sufixo, barra de opacidade em cor do tema). O
   `npm run check:design-system` reprova hoje. *(O idealizador vai resolver em outro chat.)*
3. **Nunca testado contra o Supabase real**: `SupabaseChatStore` (PostgREST) e a RLS na
   prática — agora é possível, com a 149/150 aplicadas.
4. **Passo 7 do plano**: duas semanas de uso real com medição (custo por mensagem, taxa de
   cache, mensagens `partial`/`failed` e por quê, perguntas sem resposta).
5. ✅ **Critério de validação com dimensões (23/09)**: tags, status, pack, conta,
   campanha/conjunto, nome, ID e data de criação entram no SQL do chat com a regra da
   tela. **"Ativo" igual ao da tela**: conta a variação que entregou no período E a que
   estava entregável nele sem entregar (inventário, `ads.ativo_de/ativo_ate`). A primeira
   versão só contava quem entregou e o teste não pegava porque comparava com a RPC
   anterior ao inventário (v145); contra a v155, eram 36 criativos ativos no chat contra
   42 na tela. Hoje: 563 critérios, zero divergências; cinco sabotagens pegas.
   Continuam fora: colunas da planilha (o critério inteiro volta ao corte padrão, dito na
   resposta). Custo com 10 packs × 3,5 meses: ~0,2 s só com métrica; ~1–1,3 s com
   qualquer número de condições de dimensão (uma varredura por nível do critério).
6. ✅ Chave da Anthropic rotacionada em 21/09.
7. **Packs por conversa: sem teto de produto desde 05/12** (era 5, depois 10; 200 é o teto
   técnico), ajustável por `CHAT_MAX_PACKS`. Medido no lab com 10 packs (105 mil linhas-dia,
   13 meses): pior consulta de métrica 1,7 s contra o teto de 10 s. Estouro de tempo fica no
   log como `pack_timeout` com o nº de packs (chat e MCP); se aparecer com frequência, voltar o teto.
8. **Feedback nas respostas (23/09)**: 👍/👎 + comentário embaixo de cada resposta
   terminada; o clique grava a nota e abre o comentário. Relatório:
   `psql "$DB_URL" -v dias=7 -f backend/scripts/chat_feedback.sql` (pergunta, resposta,
   nota, comentário, modelo, custo, erros das consultas).
9. **Antes do merge/deploy**:
   - aplicar em produção a **176** (`chat.tags` + `ativo_de/ativo_ate` em `chat.ads`) e a
     **177** (colunas de feedback em `chat_messages`) — **as duas ANTES do backend**: o
     backend novo lê `feedback_*` em toda mensagem e o critério consulta `tags`/`ativo_de`;
   - ✅ colisão de número resolvida em 23/09: a `174_chat_copy_em_lista` virou
     `178_chat_copy_em_lista` (o `main` tem a `174_subpastas`). Ordem real de aplicação em
     produção: 174(chat) → 175 → 176 → 177. Próxima migration de qualquer sessão: 179+.

---

## 5. Resíduos conhecidos

- ✅ `POST /analytics/dashboard` **apagada** (commit local no `main`, sobe no próximo
  deploy). O front parou de chamá-la em dez/2025; ela paginava `ad_metrics` inteiro.
- ✅ Banco `hookify_lab_b` (1,3 GB, cópia de 08/09) apagado do laboratório.
- Os caminhos de volta atrás (v161/v162, `base_v145`, entity v158, retention v2) seguem sem
  a trava **por definição** — é o que os torna rollback. O `config.py` diz isso.
- "Não se aplica" tem três representações: `0` nas linhas, `NULL` na série e no chat.
  Deliberado (a resposta da tela não tem nulo nesses campos), mas assimétrico.

---

## 6. Como reprovar tudo (laboratório)

```bash
export PATH="/c/Program Files/PostgreSQL/17/bin:$PATH"
export PGPASSWORD='lab_hookify_2026'; export PGHOST=127.0.0.1; export PGUSER=hookify_lab

psql -d hookify_lab -X -v ON_ERROR_STOP=1 -f supabase/tests/170_video_em_imagem.test.sql
psql -d hookify_lab -X -v ON_ERROR_STOP=1 -f supabase/tests/171_serie_em_imagem.test.sql
psql -d hookify_lab -X -v ON_ERROR_STOP=1 -f supabase/tests/172_curva_em_imagem.test.sql
PSQL="C:/Program Files/PostgreSQL/17/bin/psql.exe" py backend/scripts/diff_manager_v170.py --jobs 3
py backend/scripts/diff_series_v171.py --packs 8 --nomes 14
python supabase/tests/150_diferencial.py            # chat x tela
python supabase/tests/150_criterio_diferencial.py   # critério x avaliador da tela
cd backend && py -m pytest tests/ -q                # 930 testes
```

O laboratório está com a cópia de produção de 19/09, com donos e ACLs (é o que permite
testar privilégio), e com 149, 150, 170, 171 e 172 aplicadas.
