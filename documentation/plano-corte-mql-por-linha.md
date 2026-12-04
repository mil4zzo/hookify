# Plano: corte de MQL por linha no Manager

Data: 2026-12-03. Estado: **CONCLUÍDA em 2026-12-03** (migrations 193 e 194 aplicadas; deploy de 31232ef).

Pendência registrada na D27 da economia do lead (ver `plano-economia-do-lead.md`): a economia
já se resolve por linha; o corte de MQL ainda segue a regra da tela.

## 1. O problema

O corte de MQL ("lead com nota ≥ X é MQL") mora no pack. Com vários packs selecionados e
cortes **diferentes** (pack A corta em 40, pack B em 60), a regra de hoje é a da tela:

- a seleção é permitida;
- **MQLs, CPMQL e % MQL somem da tela inteira** (todas as linhas viram "—"), inclusive as
  dos anúncios que só existem no pack A, e o Topbar avisa "os packs têm cortes diferentes";
- o sparkline dessas métricas também some (o banco resolve um corte só para a seleção).

Não aparece número errado, e nada é bloqueado: o dado é apagado. Perde-se a tela inteira
por uma diferença que só afeta as linhas que de fato juntam os dois packs.

## 2. Depois

Cada linha usa o corte **dos packs de onde vêm os leads dela** (`pack_ids`), a mesma regra da
economia do lead (D27):

| Linha | Corte |
|---|---|
| Anúncio só do pack A | 40 |
| Anúncio só do pack B | 60 |
| Linha que junta A e B (visão por nome, conjunto ou campanha) | sem corte → "—" |
| Packs que concordam (o caso de hoje) | o corte de sempre — **nada muda** |

- **Média do cabeçalho:** soma os MQLs de cada linha com o corte dela. O CPMQL médio divide só
  o gasto das linhas que têm corte (a linha sem corte não entra com gasto), e a % MQL só os
  leads delas. Com um corte só na tela, o número é exatamente o de hoje.
- **Sparkline:** o banco passa a contar o MQL de cada dia com o corte do pack de cada linha
  de dado. A linha sem corte não desenha o sparkline de MQL (o número dela é "—").
- **Modal e linhas expandidas:** o mesmo corte da linha.

## 3. Onde o corte é resolvido hoje

1. **Navegador** — `resolveJudgment.ts` (`resolveMql`): o escalar da tela, usado em todo cálculo
   de MQL (`calculations.ts`, `manager.ts`, `MetricCell`, modal, regras, link público, CSV).
2. **Banco** — `resolve_pack_mql_leadscore_min`: o escalar da seleção, usado na série do
   Manager (`fetch_manager_performance_series_v171`) e no detalhe/filhos
   (`fetch_entity_performance_v184`, que devolve o corte para o Python contar MQL por dia).
3. **Backend** — `_resolve_mql_leadscore_min` em `analytics.py`: sem chamador (código morto).

## 4. Desenho

**Navegador (F1).** Cada linha ganha `mql_leadscore_min`, o corte DELA, carimbado quando a
linha é montada (Manager e linhas expandidas). Toda conta de MQL lê
`rowMqlCut(linha, corteDaTela)`: o carimbo, se existe; senão o corte da tela. Por isso:

- tudo que recebe a linha (célula, média, filtro, regra, modal, link público, CSV) passa a
  usar o corte certo **sem precisar receber um mapa novo**;
- telas fora do Manager (Boards, Insights, G.O.L.D., Explorer, Plano) não carimbam e seguem
  exatamente como hoje.

Regra do carimbo (igual à do SQL): os cortes dos packs da linha; um só valor → ele (pode ser
"sem corte"); valores diferentes → sem corte. Linha sem `pack_ids` → todos os packs da tela.

**Banco (F2).** Funções novas (versões das de hoje, geradas das definições VIVAS):

- série do Manager: MQL do dia = soma, linha de dado a linha de dado, das notas ≥ o corte do
  pack daquela linha. Com os packs concordando, é a conta de hoje (diferencial byte a byte);
- detalhe/filhos: cada grupo devolve o seu `mql_leadscore_min` (o corte dos packs do grupo); o
  Python conta o MQL por dia com o do grupo.

## 5. Fora do escopo

Boards, Insights, G.O.L.D., Explorer, Plano e diagnóstico continuam com a regra da tela (estão
para mudar ou são legado). O Topbar troca o aviso de divergência por "cada anúncio usa o corte
do seu pack".

## 6. Fases

### F1 — Navegador — FEITA

- [x] `resolveRowMqlCut` e `rowMqlCut` (`mqlMetrics.ts`); `useMqlCutByPack` (`useMqlLeadscore.ts`).
- [x] Carimbo `mql_leadscore_min` nas linhas do Manager (`app/manager/page.tsx`) e nas filhas
  (`ManagerChildrenTable`). `calculations.ts` (MQLs, CPMQL, % MQL), `MetricCell` e o modal leem
  o corte da linha.
- [x] Média: CPMQL e % MQL só com o gasto e os leads das linhas com corte. **Mudança além do
  escopo, de propósito:** sem corte nenhum, a % MQL média saía 0% (número fabricado); agora "—".
- [x] Sparkline de MQL escondido na linha sem corte; aviso "configure o corte" do cabeçalho só
  quando NENHUM pack tem corte; texto do Topbar explica a regra nova.
- [x] Testes: regra por linha, contas, média, diferencial (um corte só = números de antes, 200
  casos), célula. **7 sabotagens, 7 pegas.**

### F2 — Banco e backend — FEITA (migration não aplicada)

- [x] Migration `193_corte_mql_por_linha.sql` (+ rollback), gerada das definições VIVAS:
  - `fetch_manager_performance_series_v193`: MQL do dia pelo corte do pack de cada linha de
    dado. O invólucro `fetch_manager_rankings_series_v2` passa a chamá-la: **a série vira quando
    a migration é aplicada** (o rollback a devolve à v171).
  - `fetch_entity_performance_v193`: `totals.mql_leadscore_min` por grupo. O backend passa a
    usá-la por padrão (`ANALYTICS_ENTITY_RPC`); `group_mql_leadscore_min` (Python) usa o corte
    do grupo e, sem a chave (volta atrás para a v184), o da seleção.
- [x] Diferencial em produção, sem deixar nada (`backend/scripts/diff_v193.sql`, transação desfeita):
  - packs que concordam: série v193 = v171, texto idêntico (143 grupos, 30 dias);
  - packs que discordam (80 × 1): a v171 não afirma MQL nenhum; a v193 é, dia a dia, a soma de
    cada pack sozinho com o seu corte — 0 divergências em 4.290 dias-grupo (3.020 MQLs);
  - detalhe: v193 sem a chave nova = v184; a chave é o corte dos packs de cada grupo;
  - **grupo misto real:** em produção nenhum anúncio com lead junta packs de cortes
    diferentes. Dentro da transação, um pack passou a cortar em 50: o grupo que junta os dois
    ficou sem corte, cada anúncio com o seu (50 e 80), e a série somou cada pack com o seu
    corte (0 divergências).
  - Sabotado: corte fixo na série → 163 e 5 divergências; grupo misto com corte → 50 no lugar
    de null.
- [x] Backend: 1 teste novo (corte do grupo vale sobre o da seleção; sem a chave, o de antes) e o
  teste de configuração com a volta atrás para a v184. 1.344 testes passam.
- [ ] Aplicar a 193 junto com o deploy (a série vira na hora; o detalhe espera o backend novo).

### F3 — Revisão e documentação

- [x] **Revisão (2026-12-03):** o corte do grupo comparava o TEXTO do número; em produção há
  packs gravados com `80` e com `80.0`, e um grupo com os dois ficaria sem corte (sparkline e
  modal sem MQL ao lado de uma célula com número). Corrigido: `distinct` no número, como a
  função da seleção. Caso 5 do diferencial prova (50 e 50.0 → 50); sabotado com o texto → null.
- [x] A filha que juntava packs de cortes diferentes mostrava MQLs **0**: `buildManagerComputedRow`
  gravava `?? 0`, e o 0 voltava como "dado do backend". Agora null atravessa e MQLs, CPMQL e
  % MQL mostram "—" (teste + 2 sabotagens).
- [x] **Raiz do `80` × `80.0` (migration 194):** a coluna é `numeric` sem escala e guarda as casas
  com que o número chega (o backend manda float, `80.0`; gravações antigas mandaram `80`). Um
  gatilho grava sempre a forma mais curta, e o backfill acertou 30 packs (só as casas mudaram;
  `updated_at` intacto, nenhum cache jogado fora). Testado numa transação desfeita antes.
- [x] `como-funciona-o-app.md`, `decisoes-tecnicas.md` e a memória da pendência.

## 7. Regra única (migration 195, 2026-12-03)

A regra do corte estava escrita em três lugares no banco, e a série fazia diferente: na linha
que junta packs de cortes diferentes ela mandava um número (cada pack com o seu corte) que a
tela escondia ("—"). Um consumidor novo da série — gráfico, export, o chat — mostraria esse
número. Agora:

- `public.mql_cut_of_packs(uuid[])` é a regra; `resolve_pack_mql_leadscore_min` (seleção),
  o detalhe (`fetch_entity_performance_v195`) e a série (`fetch_manager_performance_series_v195`)
  a chamam. A série aplica a regra aos packs do grupo **na janela** (os dias que ela desenha):
  olhar o período inteiro custou +0,6 s na seleção com cortes diferentes (19 packs, 03/12) por
  um caso que não existe em produção — e a tela não desenha o sparkline da linha "—".
- O chat lê o MQL por `sum(mql)`, um agregado (`chat.sum`) que aplica a mesma regra ao conjunto
  de packs somado: grupo misto → NULL. O único desvio é ler `(mql).qtd` direto (campo de tipo
  composto não se esconde); o dicionário proíbe. Revisão de 04/12.
- O navegador segue com `resolveRowMqlCut` (TS, 200 casos) até a tela passar a ler o corte do
  servidor, junto com a economia do lead.

Prova: `supabase/tests/195_corte_mql_regra_unica.test.sql` (26 checagens; 5 sabotagens, 5
pegas) e `backend/scripts/diff_v195.sql` em produção (transação desfeita): série e detalhe
idênticos à v193 em 189 grupos reais; grupo misto forçado → nulo; tempo da série 26 → 26 ms
(packs que concordam) e 359 → 398 ms (19 packs, cortes 1 e 80).
