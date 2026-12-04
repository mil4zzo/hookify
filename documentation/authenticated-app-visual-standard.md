# Padrao Visual Base do App Autenticado

## Objetivo

Garantir que as paginas autenticadas compartilhem o mesmo shell, header, acoes,
tabs e receitas de corpo. A feature muda; a estrutura visual permanece
previsivel.

## Estrutura canonica

Toda pagina autenticada deve seguir esta ordem:

1. `PageContainer` como shell raiz.
2. `variant="standard"` ou `variant="analytics"` explicito.
3. `PageActions` para acoes do header.
4. Uma receita de corpo em `components/common/layout`.
5. O conteudo especifico da feature dentro da receita.

Exemplo:

```tsx
<PageContainer
  variant="analytics"
  title="Titulo"
  description="Descricao"
  actions={<PageActions>{actions}</PageActions>}
>
  <AnalyticsWorkspace>
    <TabbedWorkspace tabs={tabs} value={tab} onValueChange={setTab}>
      {content}
    </TabbedWorkspace>
  </AnalyticsWorkspace>
</PageContainer>
```

## Componentes obrigatorios

- `PageContainer`: shell de paginas internas.
- `PageSectionHeader`: renderizado por `PageContainer`.
- `PageActions`: area de acoes do header.
- `TabbedWorkspace`: receita preferida para tabs de pagina.
- `WorkspaceState`: empty e error de corpo.
- `StatePanel`: estados internos de widget, tabela, painel ou dialog.
- `InlineNotice`: avisos inline de warning, erro, info ou sucesso.
- `StateSkeleton`: skeleton generico de pagina, widget, tabela ou media.

## Variantes de pagina

### `standard`

Use para paginas lineares, formularios e documentacao: `packs`, `docs`,
`upload`, `planos`, onboarding e settings-like pages.

Receitas comuns:

- `PageBodyStack`: fluxo vertical padrao.
- `FormStepWorkspace`: paginas com steps, breadcrumb e acoes de navegacao.
- `FormPageSection`: secoes de formulario, onboarding e settings com titulo,
  descricao, acoes e footer opcionais.
- `WorkspaceState`: estados de empty/error.
- `StateSkeleton`: loading estrutural de pagina/corpo.
- `StatePanel`: vazio/erro/loading dentro de um painel existente.
- `InlineNotice`: avisos de formulario, upload e validacao.

### `analytics`

Use para tabelas grandes, dashboards e workspaces com scroll interno:
`manager`, `insights`, `gold`, `explorer`, `admin` e `meta-usage`.

Receitas comuns:

- `AnalyticsWorkspace`: wrapper flexivel com `min-h-0`.
- `TabbedWorkspace`: tabs e controles padronizados.
- `TableWorkspace`: filtros/toolbar mais uma area principal de tabela.
- `KanbanWorkspace`: kanban horizontal ou vertical.
- `DashboardGrid`: grids responsivos de cards/widgets.
- `WidgetPanel`: paineis de widget com header, acoes, densidade e scroll.
- `WorkspaceState`: estados empty/error centralizados.
- `StatePanel`: estados de widget/tabela/modal quando o corpo ja existe.
- `StateSkeleton`: skeletons genericos; preserve skeleton local apenas para
  media, charts ou linhas de tabela com formato real.

## Estados canonicos

Use a menor camada que descreve o contexto:

- Loading de pagina inteira ou corpo de workspace: `StateSkeleton`.
- Empty/error de pagina inteira ou corpo de workspace: `WorkspaceState`.
- Estado dentro de card, widget, tabela ou modal: `StatePanel`.
- Aviso inline que nao substitui o conteudo: `InlineNotice`.
- Loading estrutural generico: `StateSkeleton`.
- Loading de video/media/chart/tabela com forma especifica: skeleton local
  documentado pelo checker.

Exemplos:

```tsx
<StateSkeleton variant="page" rows={4} />
<WorkspaceState kind="error" message="Nao foi possivel carregar os dados." fill />
<StatePanel kind="empty" frame="dashed" message="Nenhum resultado com esses filtros." />
<InlineNotice tone="destructive">Falha ao validar os dados.</InlineNotice>
<StateSkeleton variant="widget" rows={3} />
```

### Estado vazio: um componente, a moldura pelo lugar

Todo estado vazio é `StatePanel` (ou `WorkspaceState`, que repassa para ele). Layout
empilhado e centralizado: ícone em cima, sobre um véu circular da cor do texto; título;
mensagem; ação. Não existe card elevado para estado — card elevado diz "aqui se age", e
estado vazio só informa. O que muda é a moldura, escolhida pelo lugar:

| Onde o estado aparece | Uso |
|---|---|
| No lugar de uma lista, grade ou coluna, no corpo da página | `frame="dashed"` — tracejado apagado, fundo transparente |
| Dentro de card, modal, painel, widget ou gráfico | `frame="none"` (padrão) — o recipiente já é a moldura |
| Linha de tabela ou lista densa | `layout="inline"` — uma linha, sem título nem ação |
| Erro, em qualquer lugar | nunca tracejado (o componente ignora `dashed` em erro); se não substitui o conteúdo, `InlineNotice` |
| Erro no lugar de conteúdo SEM fundo próprio (tabela do Manager, corpo do Boards) | `frame="tint"` — tinta destrutiva com borda, `max-w-lg`; com "Tentar de novo" (`default`). Em tabela larga, centralizar na largura VISÍVEL (`sticky left-0`), não na da tabela. Sem toast junto: o erro já está onde o olho está |
| Opção vazia em popover, select ou combobox | não usa o componente — "Nenhuma tag disponível" é uma linha da lista |

Botão da ação: `outline` (tonal) por padrão; `default` (principal) só quando a ação é o
próximo passo óbvio, como no vazio inicial ("Novo pack", "Criar primeiro grupo").
Coluna estreita (kanban) usa `density="compact"` e `showIcon={false}`.

**O tom do tracejado diz o papel da área.** Só dois elementos podem ser tracejados:

- **Estado vazio** — tracejado **apagado** (`.frame-placeholder`, véu de 16% da cor do
  texto). Lê como "nada aqui": recua, não chama o clique. Só o `StatePanel` aplica a classe.
- **Área que recebe arrasto** (upload, soltar em pasta) — tracejado com a **borda padrão**
  (`border-border`), que fica `primary` durante o arrasto. Pede uma ação, então o contorno
  precisa ser bem visível.

Uma área só é de soltar se de fato aceita o arrasto. Texto de estado vazio não promete
arrasto que a própria área não recebe (a pasta vazia do /packs diz "Crie ou mova packs
para cá" e oferece "Novo pack"; o mover acontece soltando na pasta, na árvore).

O checker barra `border-dashed` fora das zonas de upload (`ad-hoc-dashed-border`) e
`.frame-placeholder` fora do `StatePanel` (`placeholder-frame-outside-state`).

## Densidade

As receitas principais aceitam `density?: "compact" | "default" | "spacious"`
quando a densidade altera espacamento sem mudar a estrutura.

- `compact`: tabelas, filtros e paineis densos.
- `default`: paginas e widgets comuns.
- `spacious`: onboarding, upload, formularios longos e fluxos por etapa.

Prefira `density` antes de adicionar `gap-*`, `space-y-*`, `p-*` ou
`min-h-0` localmente. Use classes locais apenas quando o conteudo realmente
precisar de uma excecao.

## Sidebar

Sidebar de pagina e um recurso do `PageContainer`, nao um layout paralelo:

```tsx
<PageContainer
  variant="analytics"
  title="Explorer"
  fullWidth
  pageSidebar={sidebar}
  pageSidebarClassName="md:w-[360px]"
  contentClassName="min-w-0"
>
  <AnalyticsWorkspace>{workspace}</AnalyticsWorkspace>
</PageContainer>
```

Use `pageSidebar` quando o conteudo precisa de uma coluna lateral propria, como
Explorer. O header continua pertencendo ao `PageContainer`.

## Escape hatches

- `fullHeight`: compatibilidade legada; prefira `variant="analytics"`.
- `fullWidth`: apenas quando a pagina precisa sair do container padrao.
- `hideHeader`: uso restrito para estados internos que preservam o shell.
- `pageSidebar`: workspaces com coluna lateral propria.

## Primitivos preferidos

- `StandardCard` para cards e paineis autenticados.
- `AppDialog` para dialogs do app.
- `ToggleSwitch` para switches com label.
- `TabbedWorkspace` para tabs de pagina.

Direto `Card`, `Modal`, `Dialog` e `Switch` so devem aparecer em primitivas,
excecoes documentadas ou legado ainda nao migrado.

Regras rapidas:

- Card de app autenticado: `StandardCard`.
- Widget com titulo/acoes: `WidgetPanel`.
- Formulario/setting/onboarding: `FormPageSection`.
- Dialog: `AppDialog` com `title` acessivel.
- Switch com texto: `ToggleSwitch`.
- Switch cru: apenas em controles compactos de tabela/grafico.
- Filtro de lista em popover (multi ou single select, com busca/bulk/grupos):
  `FilterListPopover` — nunca reimplementar popover+lista+checkbox.
- Indicador de selecao em linha clicavel: `CheckSquare` (presentacional;
  para checkbox standalone com foco/teclado, `ui/checkbox`).
- Busca com lupa e botao de limpar: `SearchInputWithClear`.
- Chip de filtro com operador/valor embutidos: pecas de `manager/FilterChip`.
- **Qualquer area que rola: `ScrollRegion`** (ver abaixo).

### Rolagem: `ScrollRegion`

Toda area com rolagem sai de `components/common/ScrollRegion` — 40 arquivos do app
rolam conteudo, e antes dele o mesmo desenho era refeito a mao em cinco, dois com o
codigo **identico** (Kanban e Oportunidades), cada um com o seu `ResizeObserver`.

```tsx
<ScrollRegion scrollbar="gutter" onEdgesChange={({ atEnd }) => setNoFim(atEnd)}>
  {conteudo}
</ScrollRegion>
```

**Duas responsabilidades separadas, porque nao andam juntas:**

| Prop | Papel |
|---|---|
| `fade` (`sm` 2rem, `lg` 5rem, `false`) | veu de corte: "tem mais conteudo alem desta borda" |
| `scrollbar` (`auto`, `gutter`, `hidden`) | a barra: normal, com calha reservada dos dois lados, ou escondida |
| `axis` (`y`, `x`) | qual eixo rola |
| `onEdgesChange` | avisa `{atStart, atEnd, scrollable}` — para botao "ir para o fim", setas de navegar |

A classe antiga `.scroll-faded` dava as duas coisas de brinde: apagava SEMPRE o rodape
(mentindo quando a lista era curta) e escondia a barra sem ninguem pedir.

**O veu e MASCARA, nao camada colorida.** Mascara revela o que esta atras, entao a mesma
regiao funciona sobre pagina, cartao ou painel — com degrade colorido, cada tela teria de
acertar a cor da superficie de tras, e errar isso pinta uma faixa cinza sobre o cartao.
So aparece na borda que de fato corta conteudo: as distancias saem do React em
`--scroll-fade-start` / `--scroll-fade-end`, e valem 0 na borda onde a rolagem acabou.

**`scrollbar="gutter"`** reserva a calha dos DOIS lados. Sem isso, uma regiao que rola ao
lado de outra que nao rola fica com o conteudo meia barra (~7 px) fora do eixo — foi o
que desalinhou as mensagens do chat do campo de pergunta.

Escondendo a barra (`hidden`), o veu passa a ser a unica pista de que ha mais conteudo:
nunca esconda a barra sem veu. O checker barra veu e esconder-barra feitos a mao
(`ad-hoc-scroll-fade`); a excecao conhecida e rolagem que so existe a partir de um
breakpoint, que o primitivo nao cobre.

## Contrato de controles (sizing)

Controles interativos (Button, Input, SelectTrigger, Combobox,
FilterSelectButton) tem a altura definida DENTRO do componente, via variant
`size`. Call sites nunca definem altura.

### Regra binaria

- Altura de controle: SEMPRE via prop `size`, NUNCA via `className` com
  `h-*`/`w-*` de escala core (`h-8`, `h-9`, `h-10`...).
- Se o tamanho necessario nao existe, adicione uma variant em
  `components/ui/` — nao improvise classe no call site.
- `h-auto` e permitido quando o controle deve colapsar para a altura do
  conteudo (chips, links inline, botoes dentro de barras compactas).

### Vocabulario de tamanhos

| Variant | Token | Altura | Quando usar |
|---|---|---|---|
| `size="default"` | `h-control-default` | 40px | **Altura unica** de todo controle do app |
| `size="sm"` | `h-control-default` | 40px | Mesma altura, respiro horizontal menor (`px-3`). Nao encolhe mais |
| `size="xs"` (SelectTrigger) | `h-control-chip` | 24px | Chip seletor de uma palavra (conector E/OU do construtor). Nao e campo de formulario |
| `size="lg"` (Button) | `h-control-large` | 48px | CTAs de marketing/waitlist |
| `size="icon"` (Button) | `control-default` quadrado | 40x40 | Botao so-icone |

**Grupo de botoes na horizontal: `gap-3` (12px).** Vale para barra de acoes de pagina,
toolbar de tabela e topbar — a mesma distancia em todas, senao cada barra parece de um
app diferente. Dentro de UM botao, o espaco entre icone e texto e `gap-2`.

**Uma altura so (desde 2026-09-17).** O app tinha 40px e 32px, e a escolha entre
os dois era feita no olho, tela a tela: a mesma barra aparecia com alturas
diferentes em telas diferentes. Agora todo controle mede 40px; `size="sm"` so
reduz o respiro lateral. Duas excecoes deliberadas, porque nao sao controles de
formulario: o chip seletor de uma palavra (`h-control-chip`, 24px) e a aba
(`h-control-compact`, 32px), que somada ao padding do trilho fecha exatamente os
40px do resto da barra.

Barras de ferramentas (busca + filtros + acoes em lote) alinham tudo em
`h-control-default`; itens internos que devem colapsar usam `h-auto`.

**Item de menu (`DropdownMenuItem`): o espaco icone/texto e do componente.** O item
ja traz `gap-2`; o call site passa o icone na prop `icon` (sem `className="h-4 w-4"`,
sem `mr-2`) e a segunda linha na prop `description` (`text-xs text-muted-foreground`).
O icone fica preso a altura da primeira linha, entao em item de duas linhas ele
alinha com o titulo, nao com o meio do bloco. Antes disso cada menu improvisava o
seu (`mr-2`, `gap-2` no className, nada) e o menu de pasta saiu com o icone colado
no texto. Conteudo proprio (tres linhas, aviso) continua indo em `children`. Radio,
checkbox e submenu tambem trazem `gap-2`.

### Por que existe (twMerge)

O `cn()` usa `extendTailwindMerge` com os tokens custom registrados
(`lib/utils/cn.ts`). Isso significa que um `h-8` passado em `className`
HOJE SOBRESCREVE o token do componente — antes era silenciosamente morto.
Por isso a regra e nao passar altura em call site: o override funciona,
mas quebra a padronizacao. O checker aponta violacoes.

Ao adicionar token novo em `tailwind.config.ts` (`theme.extend.spacing`),
registre-o tambem em `SPACING_TOKENS` de `lib/utils/cn.ts`.

### Documento vivo

Ao tomar uma decisao de design que diverge deste contrato (nova variant,
nova excecao, novo padrao de barra), atualize esta secao no mesmo commit.

## Contrato de tokens (superficie, estado, tipografia, elevacao, z-index)

### Tipografia

- Escala: `text-2xs` (10px, caption/overline) e a escala core (`text-xs` 12px
  para cima). `text-2xs` e o UNICO degrau abaixo de `text-xs` — nao criar
  `text-[10px]`/`text-[11px]`/`text-3xs`.
- `text-[Npx]` arbitrario e violacao (regra `arbitrary-font-size`). Tamanhos
  display em `rem` (titulos hero) e relativos em `em` (superscript) sao
  permitidos.
- **Quando usar 10px.** So em: rotulo curto em maiusculas (`uppercase tracking-wide`),
  selo/pastilha, anotacao de dado em celula densa (unidade, data do sparkline,
  contagem, celula compacta do Manager) e metadado de uma linha ("Acesso desde...").
  **Frase e 12px** (`text-xs`): texto de ajuda, explicacao, aviso, lista vazia. Um
  `<p>` em 10px quase sempre esta errado.
- **Dois tons de texto, nao quatro.** `text-foreground` (principal) e
  `text-muted-foreground` (secundario). Apagado (desabilitado, dia fora do mes,
  travessao de vazio): `text-muted-foreground opacity-50` — alpha de verdade, vale
  sobre qualquer fundo. Os tokens de texto **nao tem escala `-N`** (desde a F4): a
  escala misturava com a pagina, e `text-foreground-80` era um terceiro tom sem papel.
- **Sobre superficie colorida** (gradiente do botao, toast de progresso, midia), a
  transparencia e real: `text-white/80`, `border-white/10`, `bg-white/30`. Um token
  `-N` ali misturaria com a pagina — contorno escuro no tema escuro, branco no claro.

### Raio

| Classe | Papel |
|---|---|
| `rounded-sm` (4px) | pastilha, selo, item de lista/menu, celula |
| `rounded-md` (8px) | controle (botao, campo, seletor), bloco dentro de cartao |
| `rounded-lg` (10px) | cartao, painel, modal, grupo |
| `rounded-full` | pilula, avatar, ponto de status, trilho |

`rounded` sem sufixo e o mesmo 4px com outro nome (regra `bare-rounded`);
`rounded-xl` para cima fica so em simulacao de plataforma (regra `large-radius`).

### Borda

Um token so: `border-border` (nivel 4 da escada). Nao ha borda "fraca" `-50`/`-60`: a
mistura com a pagina caia exatamente no nivel 2 e a linha sumia sobre qualquer grupo.
Borda de estado continua sendo tinta (`border-primary-30`, `border-warning-30`).

### Escada de superficies (contrato de elevacao)

Toda superficie estrutural sai de UM de cinco niveis, **igualmente espacados** em
luminosidade OKLab — a escala em que distancias iguais parecem iguais ao olho. Os
valores moram em `lib/design-system/themeDefinitions.ts` (`level-0` a `level-4`); os
componentes usam os tokens semanticos abaixo, nunca os niveis direto.

| Nivel | Token | Escuro | Claro | Papel |
|---|---|---|---|---|
| 0 | `bg-background` | 0,209 | 1,000 | pagina; regiao de LEITURA dentro de cartao/modal; trilho de abas e de controle segmentado |
| 1 | `bg-card` (`popover`, `muted`, `sidebar`) | 0,289 | 0,967 | cartao, modal, painel, barra, popover; faixa; hover de linha que esta no nivel 0 |
| 2 | `bg-surface-2` | 0,369 | 0,930 | grupo de ACAO dentro de cartao; opcao nao escolhida; chip |
| 3 | `bg-input` (`surface-3`) | 0,449 | 0,895 | campo, seletor, avatar neutro |
| 4 | `bg-border` | 0,529 | 0,780 | borda e divisor; bloco SEM texto (placeholder de midia, skeleton, ponto de status, trilho de progresso) |

Passo de 0,080 no escuro e 0,035 no claro (o claro tambem conta com borda e sombra).
Flutuante (popover, menu, tooltip) e nivel 1 + `shadow-elevation-overlay`, o unico
nivel que recebe essa sombra.

**A unica excecao e a barra de acoes em massa** (`BulkActionsBar`, `.bulk-slab` no
`globals.css`): ela INVERTE o tema — no claro e quase preta, no escuro quase branca.
A escada e relativa a pagina, e essa barra flutua sobre qualquer nivel; enquanto ela
era `bg-card` ficava exatamente da cor do fundo dos cartoes de pack e sumia dentro da
grade. Invertida, ela se separa de qualquer nivel que esteja atras. Duas consequencias
que valem para qualquer coisa desenhada DENTRO dela: (1) a tinta sai de `--background`
(`text-background`, `bg-background-10`), nunca dos tokens de texto da pagina; (2)
nenhuma acao tem cor em REPOUSO — a cor entra so no hover, preenchendo a fatia inteira
com o passo escuro (`primary-600`, `destructive-600`, `success-800`) e a luz do
`btn-lit` por cima. Tinta colorida em repouso seria medida contra a pagina, nao contra
a barra, e daria a cada tela uma barra de cara diferente. O menu que abre dela veste a
mesma pele, em vez do nivel 1: e o mesmo objeto, nao uma janela nova. A temperatura do cinza inteira mora em dois tokens,
`neutral-chroma` e `neutral-hue`.

**A regra — tres frases, nenhuma decisao caso a caso:**

1. **Onde se AGE, sobe um nivel.** Grupo de opcoes, lista de membros, ajustes com
   toggle, opcao nao escolhida: nivel do pai + 1. Campo dentro desse grupo: + 1 de novo.
2. **Onde se LE, desce um nivel.** Tabela, lista rolavel, previa, historico, resumo do
   que vai acontecer, trilho de abas — dentro de cartao ou modal: nivel do pai - 1.
3. **Vizinhos nunca no mesmo nivel.** Dois planos encostados no mesmo nivel achatam a
   interface; um deles esta no nivel errado, ou precisa de borda + espaco entre eles.

Com o passo igual, +1 e -1 sempre dao a mesma diferenca visivel. Foi a falta disso que
achatou telas durante a F3: a escada anterior tinha um degrau grande demais (pagina ->
cartao, 0,139) e dois curtos demais (cartao -> grupo 0,050; cartao -> faixa 0,035).

Linhas de tabela dentro de uma regiao de leitura levam `bg-background`; o hover delas
(`hover:bg-muted`, nivel 1) fica visivel sobre esse fundo. Um elemento que aparece em
contextos de nivel diferente (chip, badge) usa o nivel que funciona sobre todos eles —
`surface-2` aparece sobre 0 e sobre 1.

**Superficie estrutural em repouso NAO vem da escala alpha** (`bg-card-20`,
`bg-input-30`, `bg-muted-50`...). A escala gera
`color-mix(in oklab, var(--token) N%, var(--background))` — mistura com o fundo da
PAGINA, nao com a superficie que esta atras. Sobre um cartao, o resultado afunda no
escuro e eleva no claro: a hierarquia inverte de sinal ao trocar de tema. Regra
`structural-alpha-surface` no checker.

Continuam validos, e nao sao violacao:

- **Tinta semantica** sobre a pagina — `bg-primary-10`, `border-destructive-30`,
  `bg-success-10`. Ali a intencao e mesmo um veu da cor.
- **`bg-background-{n}`** — o mix e com a propria cor, entao e alpha de verdade
  (overlay de modal, veu sobre midia).
- **Variante de estado** — `hover:bg-*`, `data-[state=open]:bg-*`. Estado tem receita
  propria (ver abaixo).

**Aninhamento le mais forte, nunca mais fraco.** O nivel mais profundo (um subgrupo
dentro de um painel) carrega a informacao mais importante; precisa ser o elemento mais
definido da tela, com superficie propria e borda solida. Borda tracejada le como
placeholder ou area de drop — nao use para agrupar conteudo real.

**Coluna congelada: a divisoria e UM elemento sobre a tabela, nunca uma borda de
celula.** Medido no Chrome: com `border-collapse: collapse` a borda e a sombra de uma
celula `sticky` NAO sao pintadas (somem no primeiro scroll); e por celula as linhas de
preenchimento da virtualizacao deixam buracos. A divisoria e um `<div>` absoluto no
wrapper, ancorado na largura das colunas congeladas, com a sombra so quando ha coluna
escondida atras.

**Quem pinta o fundo da linha e a LINHA.** A celula congelada usa `bg-inherit`, entao
herda o fundo da linha, inclusive no hover. Dar um hover proprio a celula (`group-hover`)
dessincroniza: a identificacao acende numa linha e o resto do corpo em outra.

**`bg-border` como fundo so em bloco SEM texto.** Como fundo de texto, nao: sob
`muted-foreground` o contraste cai para ~2,4:1. Caixa com texto dentro de dialogo e
regiao de leitura (nivel 0).

**Desempate quando a area tem leitura E acao** (lista com caixa de selecao, por
exemplo): **tem rolagem ou volume de conteudo? desce. Cada linha e um pequeno
formulario, com controles proprios? sobe.** A lista da transcricao (dezenas de
anuncios, rolagem, a caixa e acao leve sobre a leitura) desce; a lista de membros
(poucas linhas, cada uma com seletor e remover) sobe. Pelo mesmo criterio, tabela de
variacoes e amostra de colunas descem; opcoes de escolha, toggles e pares em conflito
sobem.

**O que vai DENTRO sobe junto.** Uma pastilha ou selo que vive num grupo de nivel 2
vai para o nivel 3 (`bg-surface-3`) — em `surface-2` ele some. E uma faixa de
cabecalho nao ganha fundo proprio se carrega um campo: no nivel do campo (3) os dois
se fundem; separe a faixa so com filete. A escada tem teto: acima do campo so existe a
borda, que nao e fundo de texto.

**Lista de itens com acoes** (membros, conexoes, pares em conflito): um grupo so no
nivel +1, com contorno e as linhas divididas por filete (`divide-y divide-border`) —
nao uma caixa por item. Lista de pessoas leva identidade (iniciais + nome + detalhe),
senao le chapada.

**Nem tudo e cartao.** Borda, preenchimento, raio e sombra dizem "objeto separado".
Gaste por papel: uma linha cujas colunas ja sao controles com borda nao precisa de
caixa em volta — vira moldura dentro de moldura.

### Escala alpha (tinta semantica)

A escala `-N` existe em rampa regular: **10, 20, 30, 40, 50, 60, 70, 80, 90**. Nas
cores de tinta (`primary`, `destructive`, `success`, `warning`, `info`, `attention`,
`ring`, `chart-*`) ela gera **alpha real** — `oklch(from var(--token) l c h / N%)`, um
veu translucido sobre o que estiver atras. Por isso `bg-primary-10` tem o mesmo tom na
pagina, no cartao e dentro do modal. Ate 2026-09-17 era mistura com o fundo da pagina,
e dentro de modal a opcao escolhida e os avisos ficavam mais escuros que o modal.
Consequencia do alpha: sobre imagem ou video a midia aparece por baixo — para um selo
que precisa cobrir midia, use passo alto (`-80`/`-90`) ou `bg-black/60`.

`muted`, `input` e `accent` ainda tem a escala antiga (mistura com a pagina): os usos
com passo sao o backlog de `structural-alpha-surface` e nao devem crescer. Superficie
vem da escada (ver acima), nunca da escala.

Papeis de referencia (nao obrigatorios, mas o que a maior parte do app ja usa):

| Passo | Papel |
|---|---|
| `-10` | fundo suave (chip, badge, linha destacada) |
| `-20` | fundo com enfase, parada de gradiente |
| `-30` | borda de estado |
| `-50` | borda forte, inicio de gradiente |
| `-80` / `-90` | quase solido, hover de solido |

**Por que de 10 em 10.** Medido em OKLab: dois passos a 5 pontos de distancia valem
dE 1,2 a 3,8 — no limiar de percepcao. Eram variantes que o olho nao separa e que
cada tela escolhia no chute (a escala antiga tinha 5, 45, 75, 82, 88 e 95). A 10
pontos a diferenca e visivel (dE 3 a 7), entao cada passo que sobrou significa algo.

Duas armadilhas que **nao dao erro — o estilo simplesmente some**:

- **Passo fora da rampa** (`bg-primary-5`, `bg-primary-15`) nao gera classe. Regra
  `alpha-step-out-of-scale`. `card`, `popover`, `border` e todo `*-foreground` nao
  tem escala nenhuma.
- **Parada de gradiente conta como superficie.** `from-muted-50 to-muted-20` e a
  mesma mistura com a pagina, em degrade (regra `structural-alpha-surface`). Degrade
  neutro sai da escada: `from-border to-surface-2`.
- **Barra de opacidade em token do tema** (`bg-destructive/5`) nao gera CSS no
  Tailwind 3: a cor e `var(--x)`, sem `<alpha-value>`, e o compilador descarta a
  classe. Use o hifen (`bg-destructive-10`). A barra continua valendo para a paleta
  padrao do Tailwind (`bg-black/60`). Regra `semantic-color-slash-opacity`.

Uma terceira, do mesmo tipo: `var(--x)` indefinida **sem fallback** dentro de um
valor nao estraga so aquela parte — invalida a declaracao inteira. Um gradiente que
cita uma parada inexistente vira `background-image: none`.

### Estado (hover, foco, selecao)

**A fisica: clicavel tem relevo, acionado afunda.** Uma receita de luz e a sua
inversa, e as duas vivem em `globals.css`:

- `btn-lit` — **clicavel**: degrade vertical curto (claro no topo, um tom abaixo na
  base), fio claro na primeira linha de pixels e sombra fina de contato. Botao
  primario, de sucesso e destrutivo usam a mesma receita, trocando so a cor base.
- `btn-tonal` — **secundario**: a mesma luz sobre um veu da cor do TEXTO
  (`oklch(from var(--foreground) l c h / .10)`). Por ser transparencia, mantem o
  contraste em qualquer nivel da escada; um cinza fixo sumiria quando o fundo se
  aproxima. Terciario (`ghost`) nao tem luz nenhuma: so preenche no hover.
- `control-lit` (e a variant `picker` do Button) — **gatilho**: tudo que abre uma lista
  ou painel para escolher/filtrar. Borda como a do campo e a luz do degrade, **sem fio no
  topo e sem sombra**: o fio somado a borda lia como borda grossa, e sombra e do botao,
  que executa uma acao — o gatilho so guarda um valor. Vale para seletor, combobox, botao
  de filtro, seletor de colunas, de exibicao e de periodo. Campo de TEXTO fica de fora:
  nele se escreve, no gatilho se aciona.
- **Preenchimento solido de botao usa o passo escuro da cor, nao o tom do texto.**
  Medido no tema escuro: branco sobre `--success` da 2,03:1 e sobre `--destructive` da
  2,70:1 — o minimo para texto e 4,5:1. Os botoes usam `success-800` (6,27:1) e
  `destructive-600` (4,63:1); o azul primario, a referencia, tem 4,97:1. Os tokens
  `--success`/`--destructive` continuam claros porque o papel deles e texto, selo,
  sparkline e indicador, onde o brilho e o que da leitura.
- **Gatilho DENTRO de um campo**: `<SelectTrigger variant="ghost">` — sem borda, sem
  fundo e sem degradê, só texto e seta, com `hover:bg-accent`. É o caso do seletor de
  modelo dentro da caixa de pergunta do chat: o contorno do gatilho padrão faria moldura
  dentro de moldura. Não tente apagar o degradê por `className` — `control-lit` é CSS
  fora das utilidades do Tailwind e vence o call site; a variante existe por isso.
- `state-pressed` — **acionado**: a mesma cor com a luz invertida (a do topo vira
  sombra interna curta). Vale para aba ativa, item de menu da pagina atual, dia
  escolhido no calendario e opcao selecionada. **Nunca para hover**, que e
  antecipacao e nao acao.

- **Abas e controles segmentados**: trilho no nivel 1 (`bg-card` + `border-surface-2`),
  aba ativa em `state-pressed`. O trilho precisa de um plano proprio, senao o
  afundamento nao se le.

- **Hover de linha de tabela de dados**: `hover:bg-muted` — sutil, porque muda a cada
  linha que o mouse cruza. Linhas herdam o fundo do painel onde estao (sem `bg-*`
  proprio).
- **Hover de objeto clicavel, item de menu e lista de opcoes**: `hover:bg-accent`.
  Botao DENTRO de uma linha usa `accent`, para nao se confundir com o hover da linha.
  Nao invente mistura propria.
- **Foco: sempre desenhado POR DENTRO.** Campo, seletor e combobox: a propria borda
  em azul (`focus:border-primary`), 1px. Botao e controle sem borda: classe
  `focus-inset` (outline de 2px com deslocamento negativo). Anel externo
  (`focus:ring-2`, `ring-offset-N`) e proibido — ele e desenhado fora da caixa e
  qualquer container com rolagem corta os 4px. Regra `outer-focus-ring`.
- **Campo**: nivel 2 com borda no nivel 3; o hover leva a borda ao nivel 4. Num app
  escuro, campo no nivel 3 era o objeto mais claro da tela, acima do dado.
- **Item selecionado** (linha de lista ou tabela): `bg-primary-10` + `border-primary-30`.
- **Opcao escolhida** (cartao de escolha, estilo radio): `bg-primary-10` + `border-primary`
  solido. A nao escolhida e grupo elevado: `bg-surface-2` + contorno + `hover:bg-accent`.
  Sem fundo ela parece desabilitada; desabilitada de verdade e sem fundo + `opacity-50`.
- **Desabilitado**: `disabled:opacity-50` das primitivas; nao rebaixar cor a mao.

### Elevacao

- Unica escala: `shadow-elevation-flat` (none), `shadow-elevation-raised`
  (chrome sutil: cards, controles outline) e `shadow-elevation-overlay`
  (flutuantes: popover, dropdown, tooltip, dialog, enfase de hover/selecao).
- `shadow-sm/md/lg` crus sao violacao (regra `raw-shadow`); os overrides
  antigos foram removidos do tailwind.config.

### Z-index

- Camadas de app SEMPRE por token: `z-sticky` (40, topbar/sidebar/nav fixo),
  `z-overlay` (50, overlays de captura e fullscreen), `z-modal` (60),
  `z-dropdown` (70, popover/combobox/select), `z-toast` (80), `z-tooltip` (90).
- Stacking LOCAL (dentro de um card, tabela ou container proprio) pode usar
  `z-10`/`z-20` core — nao e camada de app.
- `z-[N]` arbitrario >= 60 e violacao (regra `arbitrary-z-index`). Excecao
  documentada: modal-sobre-modal (`z-[70]`/`z-[80]` no date-range-picker).

### Registro de tokens novos

Todo token novo em `tailwind.config.ts` precisa tambem do registro no
`extendTailwindMerge` de `lib/utils/cn.ts` (spacing em `SPACING_TOKENS`;
boxShadow/zIndex/fontSize em `classGroups`), senao overrides via `cn()`
quebram silenciosamente para ele.

### Tailwind 3.4, nao 4

O projeto roda Tailwind **3.4**. O registro atual do shadcn ja emite sintaxe da v4,
e colar um componente de la produz classes que **nao geram CSS** — sem erro:

| v4 (morta aqui) | v3.4 |
|---|---|
| `aria-invalid:` | `aria-[invalid=true]:` |
| `has-focus:` | `has-[:focus]:` |
| `**:[seletor]:` | `[&_seletor]:` |
| `rounded-xs`, `shadow-xs` | nao existem (use `rounded-sm`, `shadow-elevation-raised`) |
| `outline-hidden`, `bg-linear-to-*` | `outline-none`, `bg-gradient-to-*` |

Regra `tailwind-v4-syntax`. Na duvida sobre uma classe, compile:
`npx tailwindcss -c tailwind.config.ts -i in.css --content arquivo.html -o out.css`
e procure o seletor no `out.css`.

### Enforcement

- `npm run check:design-system` roda automaticamente no pre-commit (husky,
  `frontend/.husky/pre-commit`) junto com `tsc --noEmit`.
- Excecao intencional: comentario `// design-system-exception: rule-id - razao`
  na linha imediatamente acima da violacao. Allowlist de arquivo inteiro em
  `scripts/check-design-system.ts` e reservada para diretorios/superficies
  (icons, charts, waitlist), nao para excecoes pontuais.

## Checklist para novas paginas autenticadas

- [ ] Usa `PageContainer` como wrapper raiz.
- [ ] Define explicitamente `variant="standard"` ou `variant="analytics"`.
- [ ] Coloca acoes do header dentro de `PageActions`.
- [ ] Escolhe uma receita de corpo: `PageBodyStack`, `AnalyticsWorkspace`,
      `TabbedWorkspace`, `TableWorkspace`, `KanbanWorkspace`,
      `DashboardGrid`, `FormStepWorkspace` ou `WorkspaceState`.
- [ ] Usa um unico scroll principal em workspaces de analise.
- [ ] Usa tokens semanticos de cor e radius aprovado.
- [ ] Altura de controles via prop `size` (40px, uma so), nunca `h-*` em className.
- [ ] Foco desenhado por dentro: campo usa `focus:border-primary`, o resto usa
      `focus-inset`. Nenhum `focus:ring-*` nem `ring-offset-*`.
- [ ] Gatilho (abre lista para escolher/filtrar) usa `variant="picker"` ou
      `control-lit`; botao de acao usa `btn-lit`/`btn-tonal`; o que ja foi
      acionado usa `state-pressed`.
- [ ] Todo fundo estrutural sai dos cinco niveis (`background`/`card`/`surface-2`/
      `input`/`border`), nunca de `bg-<token>-<N>`.
- [ ] Escada de superficies: onde se age sobe um nivel, onde se le desce um, e
      nenhum plano vizinho fica no mesmo nivel sem borda.
- [ ] Hover de superficie usa `hover:bg-accent`; selecao usa
      `bg-primary-10` + `border-primary-30`.
- [ ] `text-2xs` so em rotulo, selo e dado denso — frase e `text-xs`.
- [ ] Grupo horizontal de botoes com `gap-3`.
- [ ] Item de menu com icone usa `icon=`/`description=` do `DropdownMenuItem`,
      nunca `mr-2` no icone nem `div flex-col` montado a mao.
- [ ] Sombras via `shadow-elevation-*`; camadas de app via `z-<token>`.
- [ ] Icon-only buttons tem `aria-label` ou `title`.
- [ ] Roda `npm run check:design-system` antes de fechar.
