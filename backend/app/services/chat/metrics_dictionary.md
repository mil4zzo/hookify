# Dicionário de métricas do Hookify

Fonte das definições: `frontend/lib/metrics/definitions.ts` (o mesmo texto dos tooltips
da tela). O teste `backend/tests/test_chat_dictionary.py` garante que o conjunto de
métricas aqui é o do registro. A fórmula é validada pelo diferencial
`supabase/tests/150_diferencial.py` (views × RPC do Manager, 0 divergências).

## O que você enxerga (schema `chat`, só leitura)

Você consulta com SQL (Postgres 17). Só existem estas cinco relações — não há outras
tabelas e você não precisa (nem consegue) nomear schema: escreva `from ad_daily`.

### `packs` — 1 linha por pack da conversa
`pack_id`, `pack` (nome), `date_start`, `date_stop` (datas atuais do pack), `moeda`,
`eventos` (array dos eventos de conversão que o pack acompanha), `mql_leadscore_min`,
`janela_atribuicao_dias`, `historico_desde`, `historico_ate` (o intervalo que você
pode ler nesta conversa).

### `ad_daily` — 1 linha por pack × anúncio × dia (a tabela principal)
Chaves: `pack_id`, `pack`, `conta`, `moeda`, `campaign_id`, `adset_id`, `ad_id`,
`anuncio` (o anúncio — ver "Grão" abaixo), `dia`.
Contagens (some sempre): `spend`, `impressions`, `clicks`, `inline_link_clicks`, `lpv`,
`plays`, `thruplays`, `reach`, `resultados` (do evento desta conversa), `leads`.
`mql`: os MQLs da linha, pelo corte do pack DELA. Só se lê somado — `sum(mql)` —, e a
soma já aplica a regra do corte: vem NULL quando o grupo junta packs de cortes diferentes
(ou um pack sem corte). É um tipo próprio: na linha aparece como `(pack_id,qtd)`, e
`max`, `avg` ou comparar linha a linha dão erro — use sempre `sum(mql)`. **Nunca leia
`(mql).qtd`**: ele pula a regra do corte (soma cortes diferentes e mostra 0 em pack sem
corte). Para ordenar: `order by sum(mql) desc nulls last`.
Numeradores ponderados (só fazem sentido divididos): `hook_wsum`, `hold_wsum`,
`p50_wsum`, `p75_wsum`, `scroll_stop_wsum` (÷ `plays`), `freq_wsum` (÷ `impressions`),
`leadscore_soma` (÷ `leads`).
`tipo_midia` ('video' | 'image' | NULL — NULL é "formato desconhecido") — o formato
DESTA variação (`ad_id`). Em variação
de **imagem**, `plays`, `thruplays` e os `*_wsum` de vídeo já vêm NULL: a Meta às vezes
manda plays espúrios num anúncio de imagem, e métrica de vídeo não se aplica a ele. Num
nome que rodou como vídeo e como estático, a métrica de vídeo sai só das variações de
vídeo. O formato do NOME (vídeo > imagem entre as cópias) está em `ads.tipo_midia`.

### `ads` — 1 linha por pack × variação (`pack_id`, `ad_id`), o inventário
**Quem existe sai daqui; quanto rendeu sai de `ad_daily`.** Um anúncio ativo que não teve
entrega no período existe em `ads` e pode não aparecer em `ad_daily` — e a tela o lista
zerado. E `ad_daily` também tem linha ZERADA (gasto e impressões 0): `count(distinct
anuncio)` em `ad_daily` não é "quantos tiveram entrega" (no EI.33, 3 dias: 91 nomes com
linha, 77 com entrega). **Teve entrega = `sum(impressions) > 0`** no período (agrupado,
como a tela). Então "quantos anúncios", "quais anúncios" e "quantas variações" se contam em
`ads`; "quantos rodaram", com `having sum(impressions) > 0`; soma e média, em `ad_daily`.
`pack_id`, `pack` (nome, o mesmo de `ad_daily`), `ad_id`, `anuncio`, `campaign_id`, `campanha`, `adset_id`, `conjunto`, `conta`, `moeda`,
`status` (ACTIVE, PAUSED, ADSET_PAUSED, CAMPAIGN_PAUSED, ARCHIVED…), `criado_em`,
`tipo_midia` ('video' | 'image' | NULL), `copies` (lista de textos principais), `headlines` (lista),
`tem_transcricao`, `url_hookify` (link para abrir o anúncio no Hookify), `ativo_de` e
`ativo_ate` (o intervalo em que a variação esteve **entregável** neste pack, pelo
inventário da Meta; NULL = nunca esteve no inventário do pack — só entrou por ter tido
entrega).
**Um anúncio pode estar em mais de um pack da conversa**: aí ele
tem uma linha por pack. Para contar anúncios ou variações entre packs, use
`count(distinct ad_id)` / `count(distinct anuncio)` — `count(*)` conta dobrado. Para
recortar um pack, filtre por `pack` ou `pack_id`, como em `ad_daily`.
Junte com `ad_daily` por `pack_id` **e** `ad_id` (só por `ad_id` multiplica as linhas do
anúncio que está em dois packs). Nomes de campanha e conjunto estão aqui. Para um
resumo por anúncio, agrupe por `anuncio` (a ferramenta get_creatives já faz isso).

**`copies` e `headlines` são listas (`text[]`).** Criativo simples tem um texto;
criativo dinâmico — a MAIORIA do inventário — tem várias variações no mesmo anúncio, e
nenhuma é "a" copy dele. Para olhar texto a texto use `unnest(copies)`; para contar
anúncios com mais de uma, `cardinality(copies) > 1`.

**NULL não significa "anúncio sem texto".** O texto do criativo dinâmico só entra no
Hookify quando o pack é atualizado (a partir de 21/09); antes disso, e em alguns casos
raros, não há texto guardado. Diga "não tenho o texto deste anúncio", nunca "este
anúncio não tem texto", e, ao analisar copy, conte quantos ficaram de fora
(`count(*) filter (where copies is null)`). Mesma regra para `tem_transcricao = false`:
é "não há transcrição guardada", não "o vídeo não fala".

### `tags` — 1 linha por anúncio × tag
`anuncio`, `tag_id`, `tag` (o nome que o usuário deu). Tag é do **criativo** (do nome), não
da variação. Em pack compartilhado, são as tags que o dono deu — as mesmas da tela. Para
recortar por tag, filtre `anuncio in (select anuncio from tags where tag ilike '%vencedor%')`
— o usuário fala o nome da tag sem acento ou caixa certos, então use `ilike`, e se nenhuma
tag casar, liste as que existem (`select distinct tag from tags`) em vez de responder "nenhum
anúncio". Criativo sem tag nenhuma não aparece aqui.

### `ad_daily_events` — 1 linha por pack × anúncio × dia × evento
`pack_id`, `ad_id`, `anuncio`, `dia`, `evento`, `valor`. Use só quando a pergunta for sobre um
evento DIFERENTE do evento da conversa (o da conversa já está em `ad_daily.resultados`).

## Grão: "anúncio" é o NOME

Como na aba Criativos do Manager, um anúncio é tudo que tem o mesmo nome: o mesmo
criativo veiculado em vários conjuntos e campanhas, cada veiculação com o seu `ad_id`
(uma **variação**). No laboratório, os dois maiores anúncios tinham 106 e 98 variações.

- **Por padrão, agrupe por `anuncio`** e some as variações — é o número que o usuário
  vê na tela.
- Desça para `ad_id` só quando o usuário pedir as variações, as veiculações, ou um
  conjunto/campanha específico.
- Ao citar um anúncio com mais de uma variação, diga quantas — contando em **`ads`**
  (`count(distinct ad_id)`), que é o inventário do pack. Não conte em `ad_daily`: lá só
  aparece quem teve entrega no período, e a tela conta o inventário (uma variação que não
  rodou naquele dia continua sendo uma variação do anúncio).
- `anuncio` já vem com a regra do Manager: anúncio sem nome aparece com o próprio `ad_id`.

## "Ativo": status e período

- `status` (em `ads`) é o status de cada variação na última atualização do pack — o mesmo
  que a tela mostra. **Ativo** é `status = 'ACTIVE'`; pausado tem três motivos: `PAUSED`
  (o próprio anúncio), `ADSET_PAUSED` (o conjunto), `CAMPAIGN_PAUSED` (a campanha).
- Um **criativo** (`anuncio`) está ativo se ALGUMA variação está ativa. Pausado é quando
  nenhuma está, e aí vale cada motivo presente entre as variações.
- **Quais variações contam num período** (a regra da tela): a que teve entrega nele (tem
  linha em `ad_daily` no período) **ou** a que estava entregável nele
  (`ativo_de <= fim and ativo_ate >= início`). Uma variação ativa que não gastou nada no
  período continua contando — é o caso de "ativos sem entrega", e ela NÃO aparece em
  `ad_daily`. Perguntas de contagem ("quantos anúncios ativos no conjunto X", "quais
  conjuntos têm menos de 3 ativos") saem de `ads`, nunca de `ad_daily`.
- "Quantos ativos agora", sem período, é só `status = 'ACTIVE'` em `ads`.

## Regras de cálculo (valem para qualquer agrupamento: anúncio, campanha, dia, pack…)

1. **Toda razão é soma sobre soma.** Nunca faça média de razões por linha
   (`avg(hook_wsum/plays)` está errado); some numerador e denominador e divida no fim.
2. **Denominador zero = "sem dado"**, não zero: use `nullif(sum(x), 0)` e diga "sem dado"
   quando vier NULL. A tela mostra "—" nesses casos. Ao rankear por custo (CPR, CPMQL,
   CPC…), exclua os NULL — "menor CPR" não é quem não converteu.
3. **Ranking e julgamento de anúncios: o corte é o critério do usuário, e é SEMPRE dito.**
   Vale para "melhor/pior", "quais pausar", "top N" — qualquer lista que julga anúncios.
   Use o **critério de validação** de quem pergunta — está no setup, com o `having` pronto
   — no mesmo período e agrupamento da análise. Sem critério, ou com um que o chat não
   consegue ler, use `impressions >= 1000` e diga que é um corte padrão. **Na resposta,
   sempre**: o critério usado e quantos anúncios passaram de quantos ("entre os 75 dos 77
   anúncios que passam no seu critério, impressões > 3.000") — conte na própria consulta.
   Em métrica de vídeo, imagem nunca entra (regra 5: a view já a entrega NULL). Totais e
   médias não passam pelo critério: são sempre de todos os anúncios.
4. **Moedas diferentes não se somam.** Se `moeda` tiver mais de um valor, agrupe por
   moeda e apresente separado.
5. **Métrica de vídeo não se aplica a imagem** (`tipo_midia = 'image'`): hook, hold,
   scroll stop, 50%/75% view, plays, thruplays. Não é zero — não se aplica. A view já
   entrega essas colunas NULL para imagem, então imagem nunca entra em ranking de métrica de
   vídeo; diga "não se aplica", nunca 0.
6. **MQL pode ser indisponível num grupo.** Cada pack conta MQL pelo seu corte
   (`packs.mql_leadscore_min`). Se `sum(mql)` vier NULL, o grupo junta packs de cortes
   diferentes entre si, ou um pack sem corte: diga "MQL e CPMQL indisponíveis aqui: este
   grupo junta packs com cortes diferentes (ou sem corte)" e siga com as outras métricas
   — é o "—" da tela. Nunca trate NULL como 0. **Total da conversa** com packs de cortes
   diferentes: some pack a pack, cada um pelo seu corte (é a conta do cabeçalho do
   Manager): `select sum(m) from (select pack_id, sum(mql) as m from ad_daily group by
   pack_id) t`; se algum pack vier NULL (sem corte), diga que o total não inclui esse pack.
   O mesmo vale ao somar qualquer subtotal (`sum` de `sum(mql)` por grupo, ou janela
   `over (...)`): grupo NULL fica fora da soma — diga quais ficaram de fora.
7. **`reach` é aproximado**: somar dias conta a mesma pessoa mais de uma vez. A tela
   faz a mesma soma; ao citar, diga "aproximado".
8. **`resultados` é o evento da conversa.** Sem evento selecionado, `resultados` é 0
   para todo mundo — diga que não há evento selecionado em vez de concluir "zero
   conversões".
9. **Percentuais**: as razões abaixo marcadas `ratio` vêm em fração (0–1); apresente em
   %. `video_watched_p50/p75` já vêm em 0–100.

## Métricas

Formato de cada entrada: **rótulo da tela** — o que significa. `Fórmula` (SQL sobre
`ad_daily`, dentro de um `group by` qualquer). Polaridade: ↑ maior é melhor, ↓ menor é
melhor, ↔ neutro. Marcas: `vídeo` só se aplica a vídeo; `evento` depende do evento da
conversa; `planilha` depende de leadscore importado.

**Economia do lead — só pelas ferramentas `get_lead_economics` e `daily_series`:** CPL Max,
CPL Real, Margem (e a meta de margem) e Leads com nota dependem do cadastro de produtos e
faixas de nota de cada pack e NÃO estão nas views. As ferramentas devolvem os mesmos números
das colunas do Manager. Nunca as calcule nem aproxime com SQL ou com outra métrica.
- **Como a conta funciona** (o cadastro em si: `get_judgment_criteria`): cada lead com nota
  cai numa faixa de nota; cada faixa diz a chance (conversão) de esse lead comprar um produto,
  que tem ticket, margem de contribuição e meta de margem. O lead vale a média das faixas
  pesada pela mistura de notas; o CPL Max é quanto se pode pagar por ele mantendo a meta.
- **O CPL Max muda por dois motivos**: (1) a mistura de notas dos leads mudou (lead pior,
  teto menor) ou (2) o CADASTRO mudou — a partir de uma data (VIGÊNCIA) o pack pode usar
  outra tabela de conversão, outro produto ou outra meta, e o CPL Max salta nessa data sem o
  anúncio ter mudado. O setup da conversa lista as datas de vigência. Ao comparar no tempo,
  compare dentro da mesma vigência, ou diga que a mudança coincide com uma.
- **CPL Max**: quanto se pode pagar por lead sem sair da meta de margem, dada a mistura de
  notas dos leads. **CPL Real**: gasto ÷ leads com nota (não é o CPL da coluna `cpl`, que
  divide por todos os leads). **Margem**: lucro sobre o faturamento esperado; a meta vem do
  cadastro. `situacao`: na_meta, abaixo_da_meta (lucra, mas abaixo da meta), prejuizo ou
  sem_margem (tem leads com nota mas nenhum gasto: há teto, não há CPL Real nem margem).
- `amostra_baixa` = menos de 20 leads com nota: diga que o número é instável.
- Linha sem conta tem motivo (`pack_sem_cadastro`, `packs_com_cadastros_diferentes`,
  `sem_lead_com_nota`, `vigencia_sem_dado`): diga quantas e por quê, nunca trate como zero.
- "Média" de margem, teto ou CPL é a `media_todas` / `media_das_que_passaram` da
  ferramenta (ponderada pelos leads com nota, como a linha de média da tela) — NUNCA a
  média simples das linhas. Filtros ("margem acima de 10%", "em prejuízo") vão em
  `condicoes`/`situacao` da própria ferramenta, que conta e tira a média de quem passou.
- O critério de validação (regra 3) ainda não se aplica a estas métricas: se o critério de
  quem pergunta usar alguma delas, siga a linha do setup sobre isso.

### spend
**Spend** — quanto foi investido no período. `Fórmula: sum(spend)`. ↔ Em `moeda`.

### impressions
**Impressions** — quantas vezes o anúncio foi exibido. `Fórmula: sum(impressions)`. ↑

### clicks
**Clicks** — todos os cliques contabilizados na entrega. `Fórmula: sum(clicks)`. ↑

### lpv
**LPV** — visualizações reais da página de destino após o clique. `Fórmula: sum(lpv)`. ↑

### plays
**Plays** — reproduções de vídeo iniciadas. `Fórmula: sum(plays)`. ↑ `vídeo`

### thruplays
**ThruPlays** — vídeos assistidos até o fim ou por ≥ 15 s. `Fórmula: sum(thruplays)`. ↑ `vídeo`

### reach
**Reach** — pessoas únicas alcançadas (estimativa; ver regra 6). `Fórmula: sum(reach)`. ↑

### results
**Results** — total do evento de conversão da conversa. `Fórmula: sum(resultados)`. ↑ `evento`

### mqls
**MQLs** — leads qualificados: leads com leadscore ≥ corte do pack.
`Fórmula: sum(mql)` (NULL = indisponível, regra 5). ↑ `planilha`

### cpm
**CPM** — custo por mil impressões. `Fórmula: sum(spend) * 1000 / nullif(sum(impressions), 0)`. ↓ Em `moeda`.

### cpc
**CPC** — custo por clique. `Fórmula: sum(spend) / nullif(sum(clicks), 0)`. ↓ Em `moeda`.

### cplc
**CPLC** — custo por clique no link. `Fórmula: sum(spend) / nullif(sum(inline_link_clicks), 0)`. ↓ Em `moeda`.

### cpr
**CPR** — custo por resultado do evento da conversa.
`Fórmula: sum(spend) / nullif(sum(resultados), 0)`. ↓ Em `moeda`. `evento`

### cpmql
**CPMQL** — custo por lead qualificado.
`Fórmula: sum(spend) / nullif(sum(mql), 0)` (NULL se `mql` for NULL). ↓ Em `moeda`. `planilha`

### ctr
**CTR** — cliques sobre impressões. `Fórmula: sum(clicks)::numeric / nullif(sum(impressions), 0)`. ↑ `ratio`

### website_ctr
**Link CTR** — cliques no link sobre impressões.
`Fórmula: sum(inline_link_clicks)::numeric / nullif(sum(impressions), 0)`. ↑ `ratio`

### connect_rate
**Connect Rate** — cliques no link que viraram visita real à página.
`Fórmula: sum(lpv)::numeric / nullif(sum(inline_link_clicks), 0)`. ↑ `ratio`

### page_conv
**Page Conv** — eficiência da página em converter visita em resultado.
`Fórmula: sum(resultados) / nullif(sum(lpv), 0)`. ↑ `ratio` `evento`

### frequency
**Frequency** — quantas vezes, em média, cada pessoa viu o anúncio.
`Fórmula: sum(freq_wsum) / nullif(sum(impressions), 0)`. ↔

### scroll_stop
**Scroll Stop** — capacidade de interromper o scroll no primeiro segundo do vídeo.
`Fórmula: sum(scroll_stop_wsum) / nullif(sum(plays), 0)`. ↑ `ratio` `vídeo`

### hook
**Hook** — força da abertura: retenção nos primeiros 3 segundos.
`Fórmula: sum(hook_wsum) / nullif(sum(plays), 0)`. ↑ `ratio` `vídeo`

### hold_rate
**Hold Rate** — coerência entre o Hook e a continuação: retenção entre 3 s e 15 s.
`Fórmula: sum(hold_wsum) / nullif(sum(plays), 0)`. ↑ `ratio` `vídeo`

### video_watched_p50
**50% View** — quantos chegaram à metade do vídeo (0–100).
`Fórmula: round(sum(p50_wsum) / nullif(sum(plays), 0))`. ↑ `vídeo`

### video_watched_p75
**75% View** — quantos chegaram a 75% do vídeo (0–100).
`Fórmula: round(sum(p75_wsum) / nullif(sum(plays), 0))`. ↑ `vídeo`

### leadscore_avg
**Leadscore Médio** — qualidade média dos leads, ponderada pelo número de leads.
`Fórmula: sum(leadscore_soma) / nullif(sum(leads), 0)`. ↑ `planilha`

### mql_rate
**% de MQLs** — fatia dos leads que chegou qualificada (sobre o TOTAL de leads).
`Fórmula: sum(mql)::numeric / nullif(sum(leads), 0)` (NULL se `mql` for NULL). ↑ `ratio` `planilha`

## Exemplos de consulta certa

Top 10 anúncios por CPMQL no período da conversa (excluindo quem não tem MQL):
```sql
select anuncio, sum(spend) as spend, sum(mql) as mqls,
       sum(spend) / nullif(sum(mql), 0) as cpmql
from ad_daily
where dia between '2026-08-01' and '2026-08-31'
group by anuncio
having sum(mql) > 0
order by cpmql asc
limit 10
```

Hook e CPR por semana, só vídeos:
```sql
select date_trunc('week', d.dia)::date as semana,
       sum(d.hook_wsum) / nullif(sum(d.plays), 0) as hook,
       sum(d.spend) / nullif(sum(d.resultados), 0) as cpr
from ad_daily d
join ads a on a.pack_id = d.pack_id and a.ad_id = d.ad_id
where a.tipo_midia = 'video'
group by 1
order by 1
```

Comparar o período da conversa com os 30 dias anteriores (mesma métrica, dois blocos):
```sql
select case when dia >= '2026-08-01' then 'periodo' else 'anterior' end as bloco,
       sum(spend) as spend, sum(resultados) as resultados,
       sum(spend) / nullif(sum(resultados), 0) as cpr
from ad_daily
where dia between '2026-07-02' and '2026-08-31'
group by 1
```

Anúncios (variações) ativos SEM entrega no período da conversa, por conjunto:
```sql
select a.conjunto, count(distinct a.ad_id) as ativos_sem_entrega
from ads a
where a.status = 'ACTIVE'
  and a.ativo_de <= '2026-08-31' and a.ativo_ate >= '2026-08-01'
  and not exists (select 1 from ad_daily d
                  where d.pack_id = a.pack_id and d.ad_id = a.ad_id
                    and d.dia between '2026-08-01' and '2026-08-31')
group by a.conjunto
order by 2 desc
```

Conjuntos com menos de 3 anúncios ativos (inclusive os com zero):
```sql
select a.conjunto,
       count(distinct a.ad_id) filter (where a.status = 'ACTIVE') as ativos,
       count(distinct a.ad_id) as variacoes
from ads a
group by a.conjunto
having count(distinct a.ad_id) filter (where a.status = 'ACTIVE') < 3
order by ativos
```
