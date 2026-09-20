# Pendências — regra de imagem (170/171/172) e Chat Analista

Estado em 2026-09-20. Escrito para sobreviver à troca de sessão: cada item diz o que
falta, onde mexer e como provar.

---

## 1. Subir a regra de imagem (já no `main`, commit `ae2f9df`)

**O que ela faz, resumido:** o app para de contar métrica de vídeo fantasma de anúncio de
imagem — nas linhas e médias do Manager (170), no sparkline e no modal (171) e na curva de
retenção (172). Mais o classificador de mídia, que passou a exigir plays **proporcionais**
às impressões quando há entrega suficiente.

**Ordem obrigatória em produção:**

1. `170_metrica_de_video_nao_se_aplica_a_imagem.sql` — ⚠️ os dois comandos de índice ficam
   **fora da transação** e são `CONCURRENTLY`. Se o runner envolver o arquivo num `BEGIN`,
   rode esse trecho por `psql` direto. Se o `CREATE` falhar no meio, sobra índice inválido:
   `DROP INDEX CONCURRENTLY ads_user_ad_status_mt_idx` e repita.
2. `171_serie_e_detalhe_seguem_a_regra_de_imagem.sql` (depende do índice da 170).
3. `172_curva_de_retencao_segue_a_regra_de_imagem.sql`.
4. **Só então** o deploy do backend — os padrões já apontam para as funções novas, e sem a
   migration elas não existem.
5. Regenerar `supabase/schema.sql` e `schema_map.md` (fluxo do CLAUDE.md). ⚠️ outra sessão
   estava com esses dois arquivos modificados em 20/09: combinar antes.

**Volta atrás sem deploy:** `ANALYTICS_MANAGER_COLUMNS_RPC=fetch_manager_rankings_v162`
(linhas), `ANALYTICS_ENTITY_RPC=fetch_entity_performance_v158` (modal),
`ANALYTICS_RETENTION_RPC=fetch_manager_rankings_retention_v2` (curva). A série volta por
SQL (`171_rollback.sql`). Os três avisam no log se o valor não estiver na lista.

**O que muda na tela:** anúncio de imagem passa a mostrar "não se aplica" onde mostrava
hook/retenção; rankings por hook mudam de ordem (é o objetivo); variação pode aparecer
como "formato desconhecido" onde aparecia "vídeo" (o rótulo agora é dela, não do nome).

---

## 2. Copy e headline dos criativos dinâmicos — ACHADO, falta decidir e implementar

**Medido em 20/09:** 46.084 anúncios sem `body`; **43.605 deles têm `asset_feed_spec`
gravado com apenas `videos` e `images`**. O motivo é nosso, não da Meta: o enriquecedor
pede o spec inteiro e **remonta um subconjunto à mão** em
[`ads_enricher.py:757-780`](../backend/app/services/ads_enricher.py#L757-L780).

**Leitura real na Meta (anúncio `120252065366680782`, 20/09)** devolveu no mesmo request:
`bodies` (3 textos), `titles` (2), `descriptions`, `call_to_action_types`, `link_urls`.
Ou seja: **o dado já chega e é descartado — não precisa de chamada nova.**

**O que falta decidir (produto):** criativo dinâmico tem N copies e N headlines. Guardar a
lista (e a tela/chat dizerem "3 variações de copy") ou eleger uma? Eleger pela que teve
mais entrega exige dado por combinação, que a Meta nem sempre dá.

**O que falta fazer (técnico):** manter `bodies`/`titles`/`descriptions` no spec enxuto,
decidir onde gravar (coluna nova em `ads` ou tabela própria), e um refresh para preencher o
histórico. Afeta a aba Criativos, o modal e a ferramenta de copy do chat (hoje o chat avisa
que a copy não existe para 72% do inventário).

---

## 3. Classificador de mídia — melhoria possível, ganho pequeno

O formato é gravado **por variação** (`ads.media_type`), e o dado mostra que ele é
propriedade do **criativo**: 0 de 2.283 nomes misturam vídeo e imagem. Um quarto degrau
("se uma irmã do mesmo nome tem `video_id` determinístico, adote") é semanticamente certo,
mas hoje corrigiria **2 anúncios** — as 1.812 variações `unknown` são, quase todas, nomes
sem nenhuma irmã classificada.

---

## 4. Chat Analista — o que falta para sair do laboratório

Pronto e provado no lab: sandbox por token, ferramentas, laço do agente com freios, rotas,
drawer, critério de validação, dicionário, diferenciais contra a tela (zero divergências) e
respostas reais do modelo.

Falta:

1. **Aplicar `149` e depois `150` em produção** (janela do idealizador). Nada do chat
   funciona fora do lab sem isso.
   - `149`: tira o "qualquer papel executa qualquer função em `public`" (buraco entre
     clientes). Testado contra as funções que o main criou depois dela: nenhuma RPC do app
     perde acesso (só `purge_pack_action_log`, que a 114 já revogava de propósito).
   - `150`: cria o sandbox (papel `chat_readonly`, schema `chat` com 4 views, escopo por
     token, RPCs do backend, tabelas de conversa com RLS).
2. **Senha do `chat_readonly`**, fora do git: gerar, aplicar com
   `alter role chat_readonly password '<senha>'` por psql e pôr a string em
   `CHAT_DATABASE_URL` no `.env` do servidor. **Nunca** a URL do `postgres`/service-role.
3. **Acabamento visual do drawer**: usa tokens que o main aposentou (`text-text`,
   `bg-secondary`, `rounded` sem sufixo, barra de opacidade em cor do tema). O
   `npm run check:design-system` reprova hoje — é o que impede commitar sem `--no-verify`.
4. **Nunca testado contra o Supabase real**: `SupabaseChatStore` (PostgREST) e a RLS na
   prática dependem da 149/150 em produção.
5. **Passo 7 do plano**: duas semanas de uso real com medição (custo por mensagem, taxa de
   cache, mensagens `partial`/`failed` e por quê, perguntas sem resposta). É ele que
   destrava as decisões de produto: custo por tier, ZDR, devolver cota em falha nossa.
6. **Limites conhecidos da v1**: o critério de validação só entende condições de
   **métrica** — se o critério salvo usar tag/status/pack/conta/nome/data/coluna de
   planilha, o chat usa o corte padrão (`impressions >= 1000`) e diz isso na resposta.
7. **Rotacionar a chave da Anthropic** (foi impressa no terminal em 14/09). Hoje o chat
   está configurado para OpenAI `gpt-5.6-terra`.

---

## 5. Resíduos conhecidos (pequenos, documentados)

- `POST /analytics/dashboard` soma `video_total_plays` lendo `ad_metrics` direto, sem a
  regra de imagem (achado da revisão de 20/09; não corrigido).
- Os caminhos de volta atrás (v161/v162, `base_v145`, entity v158, retention v2) seguem sem
  a trava **por definição** — é o que os torna rollback. O `config.py` diz isso.
- Leitores crus do /insights e /plano (G.O.L.D., oportunidades, plano) só importam nesse
  estado de rollback: com o servidor travando, eles recebem número limpo.
- "Não se aplica" tem três representações: `0` nas linhas, `NULL` na série e no chat.
  Deliberado (a resposta da tela não tem nulo nesses campos), mas assimétrico.
- Banco `hookify_lab_b` sobrou no laboratório, de uma cópia antiga: pode ser apagado.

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
```

O laboratório está com a cópia de produção de 19/09, com donos e ACLs (é o que permite
testar privilégio), e com 149, 150, 170, 171 e 172 aplicadas.
