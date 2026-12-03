# Como Funciona o Hookify

## Visão Geral

O **Hookify** é uma plataforma de análise de anúncios do Facebook que permite importar, organizar e analisar performance de campanhas publicitárias. O sistema trabalha com o conceito de **Packs de Anúncios**, que são coleções de anúncios agrupados por critérios específicos (período, conta, filtros).

## Principais Funcionalidades

### 1. **ADs Loader** - Gerenciamento de Packs

Página principal para criar e gerenciar packs de anúncios.

### 2. **Dashboard** - Visão Geral

Visualização de métricas agregadas e estatísticas gerais.

### 3. **Rankings** - Performance Comparativa

Rankings de anúncios por diferentes métricas (Hook, CTR, CPR, etc.).

### 4. **Insights** - Análises Detalhadas

Análises aprofundadas e insights sobre os anúncios.

---

## Como Funciona a Importação de Anúncios

### Processo de Criação de um Pack

1. **Configuração Inicial**

   - **Nome do Pack**: Identificação descritiva (ex: "Black Friday Campaign")
   - **Conta de Anúncios**: Seleção da conta do Facebook conectada
   - **Período**: Data de início e data de fim para buscar anúncios
   - **Filtros Opcionais**: Filtros por nome de campanha, adset ou anúncio
   - **Auto-refresh**: Opção para manter o pack atualizado automaticamente (apenas se data final = hoje)

2. **Processo de Importação (Job Assíncrono)**

   - O sistema cria um **job assíncrono** que busca anúncios da API do Facebook
   - O job processa os dados em lotes, coletando:
     - Informações básicas (IDs, nomes, status)
     - Métricas de performance (impressões, cliques, gastos, etc.)
     - Dados de criativos (vídeos, thumbnails)
     - Informações de campanha e adset
   - Durante o processamento, o frontend faz **polling** a cada 2 segundos para verificar o progresso
   - O job pode levar de alguns segundos a vários minutos, dependendo do volume de dados

3. **Armazenamento**

   - Os anúncios são salvos na tabela `ads` do Supabase
   - As métricas diárias são armazenadas na tabela `ad_metrics` (uma linha por anúncio por dia)
   - O pack é criado na tabela `packs` com metadados e estatísticas agregadas
   - Os dados também são armazenados em cache local (IndexedDB) para acesso rápido

4. **Resultado**
   - Pack criado com estatísticas agregadas (total de anúncios, campanhas, adsets, investimento total)
   - Anúncios disponíveis para análise nas outras páginas do sistema

### Atualização de Packs (Refresh)

- **Manual**: O usuário pode atualizar um pack a qualquer momento, buscando novos dados desde a última atualização até hoje
- **Janela de atribuição (recuo)**: ao atualizar "desde a última atualização", o app não pede só os dias novos — ele recua pela **janela de atribuição** do pack (7 dias nas contas atuais, lida dos conjuntos de anúncios a cada carga). Motivo: a Meta só conta uma conversão se o clique que a originou estiver dentro do período consultado; sem o recuo, conversões que acontecem dias depois do clique (pré-matrícula, venda) nunca entrariam. Os dias do recuo são gravados por cima, então o número converge conforme as conversões tardias chegam. O card do pack mostra a janela em "Atribuição".
- **Pack fechado não anda (2026-09-17)**: com "manter atualizado" **desligado**, o período do pack é decisão do usuário. A atualização busca no máximo até a data final do pack — tanto "dados mais recentes" quanto "todo o período". Antes, qualquer atualização reabria o pack até hoje em silêncio. Com o toggle **ligado**, o fim acompanha o presente. A regra vive em `backend/app/services/pack_window.py` e é espelhada em `frontend/lib/utils/refreshWindow.ts` (o diálogo mostra a data que vai ser pedida de fato).
- **Só uma atualização por pack (2026-09-17, migration 166)**: marcar o pack como "atualizando" é um compare-and-set no banco (`pack_acquire_refresh_lock`): se o pack já está atualizando com prazo vigente — por outro membro, outra aba ou uma edição de período — a segunda tentativa recebe 409 e, quando há um job ativo, o app se reanexa a ele em vez de abrir um segundo relatório na Meta. A fila que o usuário vê ("um pack espera o outro") é do navegador e só serializa o que ele mesmo dispara; a trava do banco é o que vale entre pessoas. Prazo de 15 min; job que morre sem escrever o status final libera sozinho (varredura da 141).
- **Automático**: Packs com `auto_refresh` ativado são atualizados automaticamente quando a data final é "hoje"
- O processo de refresh segue o mesmo fluxo de importação, mas apenas para o período novo

### Editar o período de um pack (2026-09-18/19)

Menu do card → **Editar período** (só o dono: o período define o que o pack *é*, como o nome). Por que não "apagar e recriar": recriar perde compartilhamentos, a integração com a planilha (e quebra em silêncio as regras de Boards que usam colunas vinculadas), o leadscore importado, o julgamento e o histórico. Plano completo em `documentation/plano-edicao-periodo-pack.md`.

- **Como funciona**: é uma atualização com período escolhido (`refresh_type = "window_edit"` na rota de refresh — mesma trava, mesmo job, mesma cadeia com a planilha). O backend calcula a **fatia** a buscar (`services/pack_window.plan_window_edit`, espelhado em `lib/utils/packWindow.ts` para o diálogo mostrar a mesma data) e, **só no fim do job, com a coleta completa**, troca as datas do pack. Falhou a busca (Gatekeeper, teto de páginas): nada muda, e o usuário vê que nada foi alterado.
- **A regra da borda**: a Meta só atribui uma conversão ao dia se o clique estiver dentro da janela pedida (medido em 07/09). Então todo dia gravado pela primeira vez leva 7 dias de história na consulta (a janela de atribuição do pack), menos o início do pack. Com pack 01/07 → 31/08: começar em 01/06 busca `01/06 → 07/07` (os 7 primeiros dias antigos estavam sem os cliques de junho e são regravados); terminar em 15/09 busca `25/08 → 15/09` (o primeiro dia novo, 01/09, precisa de 25/08 em cena).
- **Ao concluir**: `last_refreshed_at` nunca retrocede (uma fatia para trás termina no passado); terminar antes de hoje desliga o "manter atualizado"; `updated_at` anda (gira o grafo de conflito e os caches do Manager); a ação entra no histórico como `pack.date_range`. Se o período novo passa a cruzar outro pack com os mesmos anúncios, o bloqueio de seleção conjunta acusa na próxima leitura do grafo.
- **Reduzir** (começar depois / terminar antes) apaga dado, então o diálogo avisa antes: "**9 dias saem** deste pack, somando **R$ 3.240**". O número vem do banco e conta o que EXISTE fora do período novo — não o que a janela declarada diz (há linhas fora dela; 847 no mapa em produção). O botão fica vermelho e diz "Alterar e apagar".
  - **Encurtar só o fim** não pede nada à Meta: é banco puro, resolvido na hora (medido: ~1,7 s no maior pack).
  - **Começar depois** busca a "cabeça" de 7 dias do novo início. Só ali a ausência na resposta significa "saiu do pack": aqueles dias contavam conversões de cliques que agora estão fora. Fora da cabeça, apaga-se por PERÍODO, nunca por ausência — um filtro de campanha que deixou de casar devolveria vazio e levaria o pack inteiro.
  - **O que mais é limpo junto:** intervalos do inventário recortados (sem isso o Manager mostra anúncios "ativos sem entrega" em dias que saíram — medido: 146 linhas onde restavam 143), anúncios que ficaram sem nenhum dia saem do pack (e a miniatura só é apagada se nenhum outro pack a usa), e os tipos de conversão são recalculados do que sobrou (o dropdown do Manager não pode oferecer um evento que não responde mais).
  - **A ordem é a proteção:** apagar primeiro, trocar as datas por último. Se algo falhar no meio, o pack continua declarando o período antigo, que é o estado do qual "atualizar todo o período" repõe o que faltar.
  - **Para desfazer:** amplie o período e atualize — o dado volta da Meta.

---

## Como Funciona o Enriquecimento via Planilhas (Google Sheets)

### Objetivo

Enriquecer os dados dos anúncios com informações de **leadscore** e **CPR máximo** que vêm de sistemas externos (CRM, planilhas de leads, etc.).

### Processo de Configuração

1. **Conectar Planilha do Google**

   - O usuário seleciona um pack e escolhe "Enriquecer leadscore (Google Sheets)"
   - O sistema solicita permissão para acessar Google Sheets (OAuth)
   - O usuário seleciona:
     - **Planilha**: Arquivo do Google Sheets
     - **Aba**: Worksheet específica dentro da planilha
     - **Coluna de Ad ID**: Coluna que contém o ID do anúncio
     - **Coluna de Data**: Coluna que contém a data do lead
     - **Formato de Data**: DD/MM/YYYY ou MM/DD/YYYY
     - **Coluna de Leadscore** (opcional): Valores de leadscore por lead
     - **Coluna de CPR Max** (opcional): Valor máximo de CPR aceitável
     - **Colunas adicionais** (opcional, migration 140): outras colunas da mesma linha do lead,
       cada uma com um tipo de mão única — **número** (idade, renda: vira média no Manager e
       mín/máx/mediana no modal), **categoria** (pergunta fechada com até 20 respostas: vira a
       resposta majoritária no Manager e a distribuição no modal) ou **leadscore** (um segundo
       leadscore com corte de MQL próprio: rende média, MQLs, % MQL e CPMQL como o primeiro).
       O app guarda só o histograma `{valor: quantidade}` por anúncio-dia, nunca o valor por
       lead; texto livre não é aceito. Ver `documentation/plano-planilha-flexivel.md`.

2. **Salvamento da Configuração**
   - A configuração é salva na tabela `ad_sheet_integrations`
   - O pack é vinculado à integração através do campo `sheet_integration_id`

### Configurar planilha em massa

Na Biblioteca, com vários packs marcados: **Mais → Configurar planilha**. É o mesmo diálogo, que
grava a mesma planilha, aba, colunas e corte de MQL em todos os packs: cria o vínculo onde o
pack não tem e substitui onde tem. Cada pack continua dono do próprio vínculo, e pack que
entra depois não herda nada. Junto com **Desconectar planilha**, completa o trio em massa.

- **Só packs seus.** O vínculo e a conta Google vivem no espaço do dono, então pack
  compartilhado com você fica de fora, com aviso.
- **Prévia antes de salvar.** O diálogo diz quantos packs serão conectados, quantos terão a
  configuração substituída e quantos apontam hoje para outro arquivo. A configuração inicial
  vem do primeiro pack selecionado que já tem planilha.
- **Confirmação quando algo é sobrescrito.** Antes de gravar, se algum pack perderia o que
  tem (troca de arquivo ou de aba, colunas base diferentes, coluna adicional que some, corte
  de MQL diferente), abre um resumo "Aplicar igual aos N packs?" com cada caso e os packs
  afetados. Se nada é sobrescrito (packs sem planilha, ou já com esta mesma configuração),
  grava direto. Ver "Critérios de julgamento em massa" para a regra.
- **Uma chamada para salvar e um job para sincronizar.** O job sincroniza os packs um depois
  do outro e **lê o arquivo uma vez só**. Antes eram N leituras simultâneas do arquivo inteiro.
- **Resumo por desfecho:** atualizados, sem linhas correspondentes e falhas. "Sem linhas
  correspondentes" é o caso típico de pack de lançamento antigo: a planilha é um arquivo
  único, renomeado a cada lançamento e com o conteúdo trocado.
- Rotas: `POST /integrations/google/ad-sheet-integrations/bulk` e `.../bulk-sync-job`. O
  acompanhamento usa o `GET /sync-jobs/{id}` de sempre, com o resultado por pack em
  `details.bulk_results`.

### Ações em massa pelo menu da pasta

O menu `⋯` de uma pasta (no card e na árvore da Biblioteca) traz as mesmas ações da barra
de seleção: **Atualizar todos**, **Critérios de julgamento**, **Configurar planilha**,
**Desconectar planilha** e **Deletar os packs**. Todas valem para os packs da pasta **e de
todas as subpastas, recursivamente** — aplicar na pasta mãe é aplicar em tudo que está
debaixo dela. O menu mostra o número de packs atingidos no topo do grupo, as regras de
papel são as da barra (planilha só nos seus packs; critérios com dono e editor), e
desconectar e deletar pedem confirmação dizendo "esta pasta e todas as subpastas".
Deletar os packs não apaga as pastas; desfazer a pasta continua sendo a outra ação.

### Compartilhar a pasta inteira (como no Google Drive)

No `⋯` da pasta → **Compartilhar pasta**. A pessoa convidada (por e-mail exato, como no pack)
passa a ver **a mesma pasta que você**: as subpastas e todos os packs, os de hoje e os que
entrarem depois, no papel que você escolher.

- **Editor mexe na pasta como você.** Renomeia, cria e desfaz subpastas, move packs e pastas
  dentro dela, cria packs lá dentro e, nos packs da pasta (inclusive os seus), **renomeia,
  muda o período e exclui** — decisão de produto; fica registrado no histórico quem fez. Só
  não convida outras pessoas, não move nem desfaz a própria pasta que você compartilhou, e não
  leva nada seu para fora dela. Editor por convite **direto** num pack (fora de pasta) continua
  só calibrando. **Leitura** só consulta.
- **Dentro da pasta, tudo segue a pasta.** Se a pessoa já tinha recebido um pack direto e
  esse pack está (ou entra) na pasta compartilhada com ela, o convite direto vira "via pasta",
  com o papel da pasta. Tirar a pessoa da pasta tira de **todos** os packs dela de uma vez —
  nada fica esquecido num pack. O convite direto continua servindo para quem não está na
  pasta e para packs fora de pastas.
- **Entrou na pasta, ganhou; saiu, perdeu.** Mover um pack para dentro de uma pasta
  compartilhada abre um aviso antes ("Ana passa a ver este pack"; "Ana já via 1 destes packs
  por convite direto: passa a valer pela pasta"). Tirar de lá avisa o contrário.
- **Pack criado pelo editor dentro da pasta continua DELE** (é a conexão Meta e a conta de
  anúncio dele). Você e quem tem a pasta passam a vê-lo **enquanto ele estiver na pasta**: se
  ele sair (ou for tirado), ou se a pasta for levada para fora do que ele vê, o pack volta para
  a Biblioteca dele e vocês deixam de vê-lo. Motivo: o pack só atualiza com o token Meta de quem
  o criou — deixá-lo lá seguiria puxando a conta de anúncio de quem já saiu. Transferir o pack
  para outro membro não existe: os dados moram na conta de quem o criou, e a conta de anúncio
  pode nem estar no Meta de quem receberia. Por isso o banco também recusa mover um pack desses
  para uma pasta que quem o criou não vê, e o aviso antes de mover/desfazer uma pasta diz
  quantos packs voltam para quem os criou.
- **Subpasta aperta ou afrouxa.** Se a mesma pessoa está na pasta de cima e numa subpasta,
  vale a mais próxima do pack (ex.: Editor em cima, Leitura na subpasta).
- **O que fica de fora.** Pack que outra pessoa compartilhou com você não é repassado pela
  sua pasta: ninguém compartilha o que não é seu. O diálogo diz quantos ficam de fora.
- **Do lado de quem recebe**, a pasta aparece na Biblioteca depois das pastas dele, com o
  selo de compartilhada e "de {dono}". No `⋯` dela há **Sair da pasta** (sai da pasta
  inteira; de um pack só dela não dá, o acesso voltaria pela pasta).
- No **Compartilhar pack**, o acesso por pasta aparece como "Editor · via pasta «Cliente A»",
  sem botão de revogar: tirar é pela pasta. O histórico do pack registra "via pasta
  compartilhada".

### Critérios de julgamento do pack (o diálogo)

Menu do pack → **Critérios de julgamento**. Três abas: **Leadscore** (corte de MQL), **CPR
alvo** e **Economia do lead**. Um ponto na aba marca alteração ainda não salva; o botão salva
as três de uma vez, e um erro de validação leva para a aba dele. O CPR alvo é uma lista de
linhas "evento + meta", como as condições dos filtros: só aparecem os eventos com meta (ou
uma linha em branco), e **+ Meta** acrescenta outra. Remover a linha tira a meta do evento.

### Critérios de julgamento em massa

Na Biblioteca, com vários packs marcados: **Mais → Critérios de julgamento**. É o mesmo
diálogo da configuração do pack (corte de MQL, CPR alvo por evento e economia do lead), para
N packs de uma vez — o caso típico é cadastrar a economia do lead uma vez para todos os packs
do mesmo lançamento, em vez de repetir produtos e faixas pack a pack.

- **Só muda o que você alterar.** O diálogo abre pré-preenchido onde todos os packs concordam
  e vazio onde discordam (com a frase "os packs discordam" e, no corte, os valores de hoje).
  Campo igual ao que abriu fica como está em cada pack; alterado e com valor, define em todos;
  um valor comum apagado **limpa em todos**. Num campo que abriu vazio por divergência,
  digitar e apagar volta a "não mexe" — limpar um critério que os packs não compartilham se
  faz pack a pack.
- **CPR alvo é por evento.** O seletor traz a união dos eventos dos packs; só os eventos que
  você mexer mudam, e os outros ficam como estão em cada pack (os packs não têm os mesmos
  eventos — mandar o mapa inteiro apagaria a meta dos eventos que só alguns têm). Evento com
  metas diferentes entre os packs não aparece como linha: é avisado, e para definir igual em
  todos basta adicioná-lo.
- **Economia do lead:** com o mesmo cadastro em todos, abre para editar; com cadastros
  diferentes (ou só alguns com cadastro), oferece "Configurar para todos" e "Remover de
  todos". Packs em contas de moedas diferentes recebem um aviso: o ticket é um número só.
- **Dono e editor.** O critério é do pack, não do espaço do dono — por isso, ao contrário da
  planilha, pack compartilhado em que você é editor entra. Pack só de leitura fica de fora,
  com aviso. Packs sem planilha também recebem o critério; ele passa a valer quando a
  planilha for conectada.
- **Confirmação quando algo é sobrescrito.** A configuração em massa não adapta nada por
  pack: o mesmo valor vai para todos. Quando isso substitui ou apaga algo que algum pack tinha
  (corte diferente, meta diferente, cadastro de economia com outros produtos ou nomes), abre um
  resumo antes de gravar, com cada mudança e os packs afetados. O que é só informativo (meta
  de um evento que o pack não tem, critério de leadscore em pack sem planilha) aparece junto,
  mas sozinho não abre o resumo: pack que não tinha nada não tem o que perder, e um resumo a
  cada save viraria clique automático. Lógica em `frontend/lib/utils/bulkApplyReview.ts`.
- Rota: `POST /analytics/packs/bulk-judgment`, uma chamada para todos os packs; resultado por
  pack (`updated`, `skipped` por papel, `failed`), e uma linha no histórico por dono.

### Coluna vinculada = arquivo + nome do cabeçalho

Duas regras valem desde 2026-10-14:

- **No Manager, Boards e regras, a coluna é identificada pelo arquivo e pelo cabeçalho,
  não pelo pack.** Sete packs ligados à mesma "IDADE" do mesmo arquivo são **uma** coluna, com
  os valores dos sete somados. Antes eram sete colunas, cada uma preenchida só para os
  anúncios do seu pack.
  - O cabeçalho é comparado sem diferença de caixa, acento e espaço ("IDADE" = "Idade";
    "IDADE EXATA" é outra coluna).
  - Arquivo diferente nunca junta: "IDADE" de outro arquivo pode ser outra coisa.
  - Tipo diferente nunca junta.
  - Nenhum dado é reescrito: contagens somam exato. O corte de MQL continua por pack;
    quando os cortes divergem, cada pack conta os MQLs com o próprio corte.
  - Regras, preferências e Boards salvos antes, com a chave do vínculo de um pack
    (`custom:<id>:faceta`), continuam valendo para a coluna do grupo.
  - Código: `lib/metrics/customColumns.ts` (`sheetColumnGroupId`).
- **O sync acha a coluna vinculada pelo nome do cabeçalho**, não pela posição gravada.
  - Antes, reordenar a planilha fazia "IDADE" ler a coluna vizinha sem erro nenhum.
  - A posição só desempata cabeçalhos repetidos.
  - Cabeçalho que sumiu deixa a coluna fora daquele sync, com o motivo no relatório. Ela
    nunca é lida na posição antiga.
  - Pela mesma razão, a edição aceita a mudança de posição quando o cabeçalho é o mesmo.
  - Código: `sheet_column_mappings.resolve_column_index`.

### Processo de Sincronização (Importação)

1. **Leitura da Planilha**

   - O sistema lê todas as linhas da planilha configurada
   - Cada linha representa um lead/conversão

2. **Agregação de Dados**

   - Os dados são agregados por par **(ad_id, data)**:
     - **Leadscore**: Valores são coletados em um array (preserva valores individuais)
     - **CPR Max**: Usa o maior valor encontrado para o par (ad_id, data)

3. **Geração de IDs de Métricas**

   - Para cada par (ad_id, data), gera um ID no formato: `"{data}-{ad_id}"`
   - Este ID é a chave primária da tabela `ad_metrics`

4. **Verificação de Existência**

   - O sistema verifica quais IDs existem na tabela `ad_metrics`
   - Apenas registros existentes são atualizados (não cria novos)
   - Se a integração estiver vinculada a um pack específico, filtra apenas métricas daquele pack

5. **Atualização em Lote**

   - Os dados são agrupados por valores similares (leadscore_values, cpr_max)
   - Atualizações são feitas em lotes usando uma função RPC do Supabase (`batch_update_ad_metrics_enrichment`)
   - Isso é muito mais eficiente que updates individuais (10-50x mais rápido)

6. **Resultado**
   - Os campos `leadscore_values` (array) e `cpr_max` são atualizados em `ad_metrics`
   - Estatísticas são calculadas (média de leadscore, contagem de leads, etc.)
   - O status da integração é atualizado com data/hora da última sincronização

### Sincronização Manual

- O usuário pode sincronizar a planilha manualmente a qualquer momento
- O processo é o mesmo descrito acima
- O sistema mostra progresso e estatísticas finais (linhas processadas, atualizadas, puladas)

---

## Estrutura de Dados

### Tabela `packs`

- Armazena metadados dos packs (nome, período, filtros, stats agregadas)
- Vinculado a `ad_sheet_integrations` via `sheet_integration_id`
- Critérios de julgamento do pack: `mql_leadscore_min`, `target_cpr` e `lead_economics`
  (economia do lead — produtos e faixas de nota; ver "CPL Max e Margem")

### Tabela `ads`

- Armazena informações básicas dos anúncios (um registro por anúncio único)
- Campos: ad_id, nomes, IDs de campanha/adset, criativos, thumbnails

### Tabela `ad_metrics`

- Armazena métricas diárias (um registro por anúncio por dia)
- Chave primária: `"{date}-{ad_id}"`
- Campos: métricas do Facebook (impressões, cliques, gastos, etc.)
- Campos de enriquecimento: `leadscore_values` (array), `cpr_max`, `mql_count`, etc.

### Tabela `ad_sheet_integrations`

- Armazena configurações de integração com Google Sheets
- Campos: spreadsheet_id, worksheet_title, mapeamento de colunas, formato de data

---

## Fluxo de Dados Completo

```
1. Usuário cria pack
   ↓
2. Job assíncrono busca anúncios do Facebook
   ↓
3. Dados são salvos em ads e ad_metrics
   ↓
4. Pack é criado com stats agregadas
   ↓
5. (Opcional) Usuário conecta planilha do Google
   ↓
6. (Opcional) Sincronização enriquece ad_metrics com leadscore/CPR
   ↓
7. Dados enriquecidos são usados em Rankings, Insights e Dashboard
```

---

## Opções e Configurações

### Packs

- **Renomear**: Alterar nome do pack
- **Atualizar**: Buscar novos dados desde última atualização
- **Auto-refresh**: Atualização automática (apenas se data final = hoje)
- **Remover**: Deletar pack e todos os dados relacionados
- **Visualizar Tabela**: Ver todos os anúncios em formato tabular
- **Exportar CSV/JSON**: Exportar dados brutos

### Integrações de Planilha

- **Conectar**: Configurar nova integração
- **Sincronizar**: Atualizar dados da planilha manualmente
- **Status**: Visualizar última sincronização e status

### Filtros de Busca (ao CRIAR o pack)

Estes decidem **quais anúncios entram no pack** e são enviados ao Meta na importação.
Não confundir com os filtros de análise, que são outra coisa — ver abaixo.

- **Campo**: Nome de campanha, adset ou anúncio
- **Operador**: CONTAIN, EQUAL, NOT_EQUAL, NOT_CONTAIN, STARTS_WITH, ENDS_WITH
- **Valor**: Texto a ser buscado

---

## Filtros de Análise (Manager, Boards e Critério de Validação)

As três telas usam **o mesmo construtor de regra**. Aprender numa vale para as outras: o
operador, a escala e o significado são idênticos; o que muda é só quais campos cada tela
oferece.

### O que dá para escrever

- **E / OU no topo**, e **subgrupos** com lógica própria. `hook > 30% E (gasto > 1000 OU
  resultados > 50)` é exprimível.
- **Texto**: contém, não contém, começa com, termina com, é igual, é diferente, **casa com a
  expressão** (regex) e **está vazio / tem valor**.
- **Métrica**: `> < >= <= = !=`, mais **"está vazio (não se aplica)"** e **"tem valor"**.
- **Dimensões**: tags, status, "criado em", pack, conta, campanha, conjunto.

### Porcentagem é a escala que você digita

`2` é 2%. `0,5` é 0,5%. Vale nas três telas e no filtro das linhas-filhas — antes cada uma
tinha uma convenção diferente e `hook > 0,5%` não funcionava em lugar nenhum.

### Status: os quatro rótulos, e o que cada aba lê

As opções são as mesmas do Gerenciador do Meta — **Ativo**, **Pausado**, **Pausado
(Conjunto)**, **Pausado (Campanha)** — em caixas de marcar (marcar mais de uma é "ou").
As duas últimas respondem a pergunta que "pausado" sozinho não responde: *está parado
porque eu parei, ou porque o pai está parado?*

O que cada aba considera:

| aba | o que é lido |
|---|---|
| **Anúncios** | o status do próprio anúncio, exato |
| **Conjuntos** | o estado do **conjunto**, como veio do Meta |
| **Campanhas** | o estado da **campanha**, como veio do Meta |
| **Criativos** | a única que agrega — ver abaixo |

Um conjunto pausado tem todos os seus anúncios em "Pausado (Conjunto)". Se a aba de
Conjuntos lesse os anúncios, ele apareceria como *Pausado (Conjunto)* — resposta certa
para o anúncio e errada para o conjunto, que está simplesmente **Pausado**. Por isso
cada aba lê o que lhe corresponde.

**Na aba Criativos**, a linha soma dezenas de anúncios:

- **Ativo** = tem pelo menos um anúncio ativo. E só isso — com algum no ar, nenhum
  motivo de pausa se aplica.
- Se **nenhum** está ativo, o criativo aparece em **cada motivo presente** entre seus
  anúncios. Um criativo parado com 30 anúncios pausados pelo conjunto e 1 pausado por
  você aparece tanto em *Pausado (Conjunto)* quanto em *Pausado*.

Por que "cada motivo presente" e não "todos pelo mesmo motivo": medido sobre 400
criativos reais, **motivo misturado é a regra** — só 88 tinham todos os anúncios parados
pela mesma razão, porque um criativo roda em várias campanhas e cada anúncio para por um
motivo. Com a regra estrita, as duas opções específicas ficariam quase vazias.

### Anúncios ativos: contagem, com corte

Campo numérico separado do status: *"criativos com mais de 3 anúncios ativos"*. O status
responde "tem algum"; este responde "quantos". Disponível nas abas **Criativos** e
**Conjuntos** — na de Anúncios seria sempre 0 ou 1, e na de Campanhas o número não vem
do servidor.

### Zero e "sem dado" são coisas diferentes

Uma métrica que é **divisão** fica *sem dado* quando o divisor é zero: hook de um anúncio de
imagem (não houve vídeo), CPR de um anúncio sem conversão, CTR de um anúncio sem impressão.
Linha sem dado **não entra em `< x` nem em `>= x`** — não há número para afirmar ou negar.
Para pedir essas linhas de propósito, use **"está vazio"**.

Antes, o zero que o servidor fabricava nesses casos era indistinguível de um zero real: era
por isso que "hook < 5%" trazia todo anúncio estático e "CPR mais barato" começava por quem
não converteu.

Métrica de **contagem** (gasto, impressões, plays, resultados) nunca fica sem dado — zero é
zero de verdade.

### Campanha e conjunto: "ALGUMA", não "a principal"

Uma linha da aba Criativos não é um anúncio — é o mesmo criativo somando dezenas de anúncios,
que podem estar espalhados por várias campanhas (22% deles estão). Filtrar por campanha
pergunta **"alguma campanha deste criativo é X"**. Antes comparava só com a campanha do
anúncio de maior entrega, e escondia o resto em silêncio.

O negativo funciona ao contrário, como se espera: **"nenhuma campanha contém X"** só é
verdade se nenhuma contiver.

### Onde cada campo aparece, e por quê

| Campo | Manager | Linhas-filhas | Boards | Critério |
|---|:-:|:-:|:-:|:-:|
| Métricas, nome do criativo, status, criado em | ✓ | ✓ | ✓ | ✓ |
| Anúncios ativos (contagem) | Criativos e Conjuntos | — | — | — |
| Tags | Criativos e Anúncios | — | ✓ | ✓ |
| Pack, Conta | ✓ | ✓ | ✓ | ✓ |
| Campanha / Conjunto (escolher da lista) | ✓ | — | ✓ | — |
| Nome da campanha / do conjunto (texto) | ✓ | ✓ | ✓ | ✓ |
| Métricas de MQL | só com planilha | só com planilha | só com planilha | — |

As ausências são deliberadas, e todas pela mesma razão: **um campo só é oferecido onde a tela
consegue responder a pergunta.**

- **Tags nas abas Conjunto e Campanha:** a tag é do criativo; a do representante descreveria o
  grupo errado. O servidor devolve lista vazia ali de propósito, então o filtro zeraria a
  tabela sempre.
- **Escolher campanha da lista nas linhas-filhas e no Critério:** uma lista precisa vir de
  algum lugar — as opções saem das linhas na tela. A linha-filha é um anúncio só e traz o
  *nome* do pai, não o id; e o Critério vive nas Configurações, onde não há período nem pack
  selecionado. Nos dois, a pergunta se faz por **nome**, que é texto e não precisa de lista.

### O funil no cabeçalho da coluna

Ele **mostra** onde aquela coluna está sendo filtrada — abre o construtor e rola até a
condição. Não cria condição nova: numa regra com "ou" e subgrupos não existe resposta óbvia
para onde ela entraria, e o mesmo clique faria coisas opostas conforme o lugar.

Numa regra que usa "ou" cruzando colunas, o funil acende nas duas. É honesto: as duas
participam da decisão.

### Onde cada filtro é guardado

- **Manager**: na sessão do navegador, por aba. É recorte de trabalho, não preferência — fecha
  o navegador, some.
- **Boards**: no banco, junto do grupo.
- **Critério de validação**: no banco, em `user_preferences`. É ele que decide quais anúncios
  são elegíveis a julgamento no G.O.L.D., no plano de ação e nas oportunidades — quem não
  atende fica "em fase de teste".

---

## Métricas e Análises Disponíveis

### Métricas Básicas

- **Gasto**: Investimento total
- **Impressões**
- **Cliques**
- **CTR**: Taxa de cliques
- **CPM**: Custo por mil impressões
- **CPC**: Custo por clique

### Métricas de Vídeo

- **Hook**: Taxa de retenção inicial (primeiros 3 segundos)
- **Hold Rate**: retenção geral
- **Plays**: Reproduções
- **ThruPlays**: Reproduções completas

### Métricas de Conversão

- **CPR**: Custo por resultado/conversão
- **Conv. da página**: Taxa de conversão na página
- **Connect Rate**: Taxa de conexão (cliques no link → landing page)

### Métricas Enriquecidas (via Planilha)

- **Leadscore**: Pontuação de qualidade do lead (array de valores)
- **CPR Max**: Valor máximo de CPR aceitável
- **MQL Count**: Contagem de Marketing Qualified Leads
- **CPMQL**: Custo por MQL

**Corte de MQL com vários packs na tela (2026-12-03).** O corte ("lead com nota ≥ X é MQL")
é do pack. No **Manager**, cada linha usa o corte dos packs de onde vêm os leads dela: com o
pack A cortando em 80 e o B em 60, os anúncios do A contam MQL com 80 e os do B com 60. Só a
linha que junta packs com cortes diferentes (visão por nome, conjunto ou campanha) fica sem
MQL ("—"), e ela fica fora do CPMQL e da % MQL da média do cabeçalho (gasto e leads dela não
entram). O sparkline conta cada dia pelo corte do pack de cada anúncio; as linhas
expandidas e o modal seguem a mesma regra. Nas outras telas (Boards, Insights, G.O.L.D.,
Explorer, Plano), cortes diferentes ainda deixam MQL e CPMQL indisponíveis — o aviso no topo
explica a diferença. Plano: `documentation/plano-corte-mql-por-linha.md`.

### CPL Max e Margem (economia do lead)

Respondem "quanto eu posso pagar por um lead deste anúncio?" a partir de **quem** o
anúncio traz: um anúncio que traz leads de nota alta pode pagar mais caro por lead que
um que traz leads frios. Exigem planilha integrada (é dela que vem a nota de cada lead).

**Onde se cadastra:** na configuração do pack (Packs → menu do pack → Critérios de
julgamento → "Configurar economia do lead"), ou para vários packs de uma vez (Biblioteca →
marcar os packs → Mais → Critérios de julgamento; ver "Critérios de julgamento em massa").
O cadastro é do pack e vale para todos que têm acesso a ele; dono e editor configuram,
leitor só vê o resultado.

- **O que você vende** — um ou mais produtos, cada um com nome, **ticket**, **"de cada
  venda, quanto sobra?"** (preço menos produto, imposto, comissão e taxas — tudo, menos o
  anúncio) e **margem de lucro desejada** (sobre o preço de venda).
- **Quem compra** — faixas de nota do lead ("abaixo de 60", "60 a menos de 80", "80 ou
  mais"), cada uma com o produto que essa faixa compra e a **conversão** (de cada 100
  leads da faixa, quantos viram venda). A nota exata do corte entra na faixa de cima.
  Ao lado de cada faixa, o **teto por lead** daquela faixa aparece enquanto se digita.
- **Importar faixas de um CSV** ("Importar CSV", ao lado de "Quem compra"; "Baixar modelo"
  traz um exemplo). Colunas: nota, conversão e, opcional, produto — com ou sem cabeçalho,
  separadas por `;`, tab ou vírgula. A nota pode ser o piso ("60"), um intervalo ("60 a
  79", "80+", "80 ou mais") ou a faixa de baixo ("abaixo de 60", vazio). A conversão é em
  porcentagem, como na tela ("4" ou "4%" = 4%). O arquivo **substitui as faixas** da tela;
  os produtos ficam, e produto que o arquivo nomeia e o cadastro não tem entra em branco
  para preencher. Nada é gravado até salvar, e "Desfazer" volta ao que estava. Avisos:
  conversões que parecem fração (nenhuma passa de 1%) e faixa mais baixa com piso acima de
  zero (a primeira faixa não tem piso, então passa a cobrir as notas abaixo dela).
  Conversão e margem desejada precisam estar na mesma régua: se a margem é depois do
  reembolso, a conversão também é.
- **Vigências** (taxas por semana de captação, opcional): a conversão de cada faixa é
  medida por turma — compradores ÷ leads que **entraram** naquela semana — e muda de uma
  turma para outra. Com "+ Nova vigência" (abaixo de "Quem compra"), o cadastro ganha abas:
  "Início" · "A partir de 13/10" · "A partir de 20/10"… Cada vigência guarda só a **data de
  início** e vale até a véspera da próxima; a primeira vale "desde sempre" e a última "daqui
  para frente". Por isso não existe buraco nem sobreposição: datas repetidas ou fora de
  ordem bloqueiam o salvamento, como os cortes de nota. A vigência nova começa com as faixas
  da anterior (o caso comum é trocar só as taxas) e com a data sugerida uma semana depois;
  as faixas, o teto ao vivo e a importação de CSV são da aba aberta. Remover uma vigência
  junta os dias dela com a anterior. Produtos e ajustes valem para todas.

  **Como entra na conta:** cada lead usa as faixas da vigência do **dia em que entrou** (a
  data da planilha). Uma linha com leads de duas semanas faz a conta de cada semana com as
  suas taxas e junta o resultado pesando pelos leads; o gasto continua o do período inteiro.
  Assim, qualquer período escolhido no Manager (uma semana, o mês) já sai certo, sem trocar
  nada no cadastro. Pack sem vigência funciona exatamente como antes.
- **Ajustes do cálculo** (opcional, fechado por padrão; abre sozinho quando há ajuste):
  - **"Este pack é quanto do seu investimento em tráfego?"** — campanhas que existem por
    causa destes leads mas estão fora do pack (aquecimento, remarketing, vendas) também
    custam. Padrão 100%.
  - **"Imposto sobre o anúncio"** — o que a plataforma cobra por fora do valor gasto (no
    Brasil, o Meta cobra cerca de 13,8%). Padrão 0%.
  - **"Quantos % das suas vendas têm leadscore?"** — quem comprou com outro e-mail ou não
    respondeu a pesquisa fica fora da conversão das faixas, mas a venda existe. Padrão 100%.

  Embaixo, a conferência: "Cada R$ 1 gasto neste pack custa R$ X no total" e "As faixas
  veem N% das vendas; o Hookify completa o resto". O teto continua na moeda do gasto do
  Meta, comparável direto com o CPL Real.

**A conta, por anúncio** (com a fatia de leads com nota em cada faixa):

- **CPL Max** = soma, faixa a faixa, de fatia × conversão × ticket × (quanto sobra −
  margem desejada), × o fator dos ajustes (fatia do pack ÷ (vendas com leadscore × (1 +
  imposto)); 1 sem ajuste). É o CPL que deixa o anúncio exatamente na margem desejada.
- **CPL Real** = gasto ÷ leads com nota da planilha. É ele que se compara com o CPL Max
  — **não** com o CPR, que divide o gasto pelos resultados que a Meta contou.
- **Leads com nota** = quantos leads da planilha casaram com o anúncio e têm nota: o divisor
  do CPL Real. Serve para conferir a conta e comparar com a sua planilha.
- **Margem** = (contribuição esperada por lead − CPL Real) ÷ faturamento esperado por
  lead. Sempre vale: **margem na meta ⇔ CPL no
  teto ou abaixo**.

**Onde aparece:**

- **Manager** — colunas opcionais "CPL Max", "CPL Real", "Leads com nota" e "Margem" (desligadas por padrão; só
  existem com planilha e cadastro). A Margem tem três cores: verde (na meta ou acima),
  amarelo (lucrando, abaixo da meta), vermelho (prejuízo). Menos de 20 leads com nota:
  número esmaecido com um triângulo de alerta. Célula sem número mostra o motivo: ícone
  quando falta cadastro no pack ou os packs do anúncio têm cadastros diferentes; "—"
  quando o período não tem lead com nota ou gasto. A média do cabeçalho é ponderada pelos
  leads com nota e avisa quando deixou anúncios de fora.
- **"N de M abaixo da meta de margem"** na barra de filtros — clicar filtra só esses
  (condição "Margem vs meta" nos Filtros, que também dá para montar à mão).
- **Modal do anúncio** — bloco "Economia do lead" na aba Geral, com "Ver a conta por
  faixa": a tabela mostra quanto cada faixa entra no teto, e a soma é o número da coluna.
  Com vigências, um bloco por vigência ("Início · 15 leads com nota"), e a soma continua
  sendo o CPL Max.
- **Vigências na célula** — o tooltip diz de onde vieram os leads ("Leads de 2 vigências:
  Início (12), A partir de 13/10 (8)"). Logo depois de mudar a data de uma vigência, a
  célula aparece como carregando ("Atualizando com as vigências novas…") até a consulta
  nova chegar. O ícone de alerta com "a falha é do Hookify" só aparece se os leads vierem
  sem a separação por data — não é problema do cadastro.
- **Link público de compartilhamento** — teto e margem vão como qualquer outra métrica;
  em destaque só se marcadas. O cadastro em si (ticket, margens) nunca vai.

**Vários packs na tela:** cada anúncio usa o cadastro dos packs de onde vêm os leads
dele. Só o anúncio que junta packs com cadastros **diferentes** fica sem número.

---

## Observações Importantes

1. **Performance**: O sistema é otimizado para processar grandes volumes de dados usando atualizações em lote e cache local

2. **Segurança**: Todos os dados são isolados por usuário (Row Level Security no Supabase)

3. **Autenticação**: Requer conexão com Facebook (OAuth) e Google (para planilhas)

4. **Cache**: Dados são armazenados localmente (IndexedDB) para acesso rápido, mas sempre sincronizados com o servidor

5. **Limitações**:
   - Auto-refresh só funciona se a data final do pack for "hoje"
   - A sincronização de planilhas só atualiza registros existentes (não cria novos)
   - O formato de data da planilha deve ser configurado corretamente (DD/MM/YYYY ou MM/DD/YYYY)
