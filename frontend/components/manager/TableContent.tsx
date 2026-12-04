"use client";

import { useTranslations } from "next-intl";
import React, { useRef, useState, useEffect, useCallback, useMemo } from "react";
import { cn } from "@/lib/utils/cn";
import { flexRender } from "@tanstack/react-table";
import { useVirtualizer } from "@tanstack/react-virtual";
import { StatePanel } from "@/components/common/States";
import { Button } from "@/components/ui/button";
import { IconRefresh } from "@tabler/icons-react";
// design-system-exception: direct-skeleton-import - dense table rows keep row-shaped skeletons
import { Skeleton } from "@/components/ui/skeleton";
import { SparklineSkeleton } from "@/components/common/SparklineSkeleton";
import type { RankingsItem } from "@/lib/api/schemas";
import { MANAGER_ROW_HEIGHT, type SharedTableContentProps } from "@/components/manager/tableContentTypes";
import { orderSelectedFirst } from "@/lib/manager/selectionComparison";

export type TableContentVariant = "detailed" | "minimal";

export type TableContentProps = SharedTableContentProps & {
  /** Densidade visual: "detailed" (cards espaçados, thumbnail grande) | "minimal" (grade densa). */
  variant?: TableContentVariant;
};

/**
 * Estilos por variante — única diferença real entre as antigas TableContent e
 * MinimalTableContent. Toda a lógica (virtualização, resize, memo, estados) é compartilhada.
 */
const VARIANT_STYLES = {
  detailed: {
    estimateSize: MANAGER_ROW_HEIGHT.detailed,
    overscan: 5,
    container: "flex-1 min-h-0 overflow-auto overscroll-contain",
    table: "w-full text-sm border-separate border-spacing-y-4",
    thead: "sticky top-0 z-10 bg-background",
    headerRow: "text-foreground",
    th: (headerAlign: string) => `text-base font-normal py-4 px-4 ${headerAlign} relative`,
    thWidthStyle: false,
    sortGap: "gap-1",
    resizeHandle: "w-1.5",
    skeletonRow: "bg-background",
    row: (isResizing: boolean) => `bg-background transition-colors ${isResizing ? "cursor-col-resize" : "hover:bg-muted cursor-pointer"}`,
    cell: (cellAlign: string, isFirst: boolean, isLast: boolean, padless = false) => `${padless ? "relative p-0" : "p-4"} ${cellAlign} border-y border-border ${isFirst ? "rounded-l-md border-l" : ""} ${isLast ? "rounded-r-md border-r" : ""}`,
    emptyTd: "p-4",
    // `border-spacing-y-4`: o espaco entre linhas nao entra na altura medida da linha.
    rowGap: 16,
    // O esqueleto copia a CAIXA de cada celula real (AdNameCell, MetricCell...), nao so
    // um risco: e isso que faz a linha falsa ter a mesma altura da verdadeira.
    skeletonThumb: "w-14 h-14", // ThumbnailImage size="md"
    skeletonNameLine: "h-5", // text-sm
    skeletonValue: "h-4 w-16", // text-base leading-none
    skeletonStackGap: "gap-3",
    skeletonSparklineMinimal: false,
  },
  minimal: {
    estimateSize: MANAGER_ROW_HEIGHT.minimal,
    overscan: 10, // Linhas menores — mais overscan
    container: "flex-1 min-h-0 overflow-auto overscroll-contain",
    table: "w-full text-xs border-collapse",
    // Filete do cabecalho como SOMBRA, nao borda: em tabela com bordas colapsadas a
    // borda de um `thead` fixo desaparece assim que a tabela rola.
    thead: "sticky top-0 z-20 bg-card shadow-[0_1px_0_0_var(--border)]",
    headerRow: "",
    // Rotulo de cabecalho: maiusculas pequenas. A grade vertical inteira saiu — restam o
    // filete fraco entre linhas e UMA divisoria, depois da identificacao congelada.
    th: (headerAlign: string) => `text-2xs font-medium uppercase tracking-wide text-muted-foreground py-2 px-2 ${headerAlign} relative first:rounded-tl-lg last:rounded-tr-lg`,
    thWidthStyle: true,
    sortGap: "gap-0.5",
    resizeHandle: "w-1",
    skeletonRow: "border-b border-surface-3",
    // A linha e dona do fundo (inclusive no hover) e a celula congelada herda com
    // `bg-inherit`: os dois nunca saem de sincronia, e nao ha classe de hover duplicada.
    row: (isResizing: boolean) => `bg-background transition-colors ${isResizing ? "cursor-col-resize" : "hover:bg-muted cursor-pointer"}`,
    cell: (cellAlign: string, _isFirst: boolean, _isLast: boolean, padless = false) => `${padless ? "relative p-0" : "py-1.5 px-2"} ${cellAlign} border-b border-surface-3`,
    emptyTd: "p-2",
    rowGap: 0,
    skeletonThumb: "w-10 h-10", // ThumbnailImage size="sm"
    skeletonNameLine: "h-4", // text-xs
    skeletonValue: "h-3 w-12", // text-xs leading-none
    skeletonStackGap: "gap-1",
    skeletonSparklineMinimal: true,
  },
} as const;

// Função de comparação customizada otimizada para React.memo
function areTableContentPropsEqual(prev: TableContentProps, next: TableContentProps): boolean {
  // 1. Comparações primitivas (rápidas)
  if (prev.variant !== next.variant || prev.isLoadingEffective !== next.isLoadingEffective || prev.isError !== next.isError || prev.onRetry !== next.onRetry || prev.groupByAdNameEffective !== next.groupByAdNameEffective || prev.currentTab !== next.currentTab || prev.dateStart !== next.dateStart || prev.dateStop !== next.dateStop || prev.actionType !== next.actionType || prev.cellMode !== next.cellMode || prev.colorMetricValue !== next.colorMetricValue) {
    return false;
  }

  const prevPackIdsKey = [...(prev.selectedPackIds || [])].sort().join("|");
  const nextPackIdsKey = [...(next.selectedPackIds || [])].sort().join("|");
  if (prevPackIdsKey !== nextPackIdsKey) {
    return false;
  }

  // 2. Comparação de funções (devem ser estáveis via useCallback)
  if (prev.getRowKey !== next.getRowKey || prev.onOpenDrill !== next.onOpenDrill || prev.setSelectedAd !== next.setSelectedAd || prev.setSelectedAdset !== next.setSelectedAdset || prev.formatCurrency !== next.formatCurrency || prev.formatPct !== next.formatPct || prev.setRules !== next.setRules || prev.onVisibleRowKeysChange !== next.onVisibleRowKeysChange) {
    return false;
  }

  // 2.1 Comparação de activeColumns, columnOrder, hasSheetIntegration, mqlLeadscoreMin e a economia do lead
  const activeColumnsEqual = prev.activeColumns.size === next.activeColumns.size && Array.from(prev.activeColumns).every((col) => next.activeColumns.has(col));
  const columnOrderEqual = prev.columnOrder.length === next.columnOrder.length && prev.columnOrder.every((col, i) => next.columnOrder[i] === col);

  if (!activeColumnsEqual || !columnOrderEqual || prev.hasSheetIntegration !== next.hasSheetIntegration || prev.mqlLeadscoreMin !== next.mqlLeadscoreMin || prev.leadEconomicsByPack !== next.leadEconomicsByPack) {
    return false;
  }

  // 3. Comparação de dados via referência direta ao array
  // NOTA: table.options.data não funciona para detectar mudanças porque table é uma
  // instância mutável estável do TanStack — prev.table === next.table sempre, então
  // prev.table.options.data === next.table.options.data é sempre true.
  // Usamos dataRef (referência direta ao array de dados) para detectar mudanças reais.
  if (prev.dataRef !== next.dataRef) {
    return false;
  }

  if (prev.dataLength !== next.dataLength) {
    return false;
  }

  // Os filtros NÃO podem ser lidos de `table.getState()` aqui — ver a nota em (4) abaixo.
  // Cada filtro chega como prop própria: `rules` (regras) e `globalFilter` (busca).

  // Comparar sorting (referência primeiro, stringify só se necessário)
  if (prev.sorting !== next.sorting && JSON.stringify(prev.sorting) !== JSON.stringify(next.sorting)) {
    return false;
  }

  // Comparar rowSelection por referência: setRowSelection gera objeto novo a cada toggle.
  // Sem isso, marcar/desmarcar um checkbox não re-renderiza a célula (getIsSelected fica defasado)
  // até um render não relacionado — o "lag" percebido no checkbox.
  if (prev.rowSelection !== next.rowSelection) {
    return false;
  }

  if (prev.pinSelectionToTop !== next.pinSelectionToTop) {
    return false;
  }

  // IMPORTANTE: Não comparar columnSizing aqui porque:
  // 1. columnSizing não afeta quais rows são mostradas, só o tamanho das colunas
  // 2. Durante resize, columnSizing muda frequentemente mas os dados não mudam
  // 3. O TanStack Table já atualiza o DOM diretamente via CSS (width das colunas)
  // 4. Comparar columnSizing aqui causaria re-renders desnecessários durante resize

  // 4. A busca. REGRA GERAL DESTE COMPARATOR: nunca derive um sinal de `prev.table`/
  // `next.table` — é a MESMA instância mutável do TanStack (useReactTable devolve sempre
  // o mesmo objeto), então `prev.table.getState()` e `next.table.getState()` leem o mesmo
  // objeto e qualquer comparação entre eles é `x !== x`, sempre falsa. Todo estado que
  // muda o que aparece precisa de prop-espelho vinda do state do React. Já custou 3 bugs:
  // colorMetricValue, rowSelection e esta busca — que atualizava a contagem
  // ("Exibindo X de Y") e deixava todas as linhas na tela.
  // (Nas DEPS de um useMemo a leitura via getState() é legítima: lá o React guarda o valor
  //  do render anterior, então a comparação é entre momentos diferentes — ver `rows` abaixo.)
  if (prev.globalFilter !== next.globalFilter) {
    return false;
  }

  // 5. A regra de filtro. Referência primeiro: `setRules` só cria árvore nova
  // quando algo mudou de verdade (ver managerRules), então o caso comum sai daqui
  // sem serializar nada. O stringify é o desempate de uma árvore reconstruída
  // com o mesmo conteúdo — bem menor que o array por coluna de antes.
  if (prev.rules !== next.rules && JSON.stringify(prev.rules) !== JSON.stringify(next.rules)) {
    return false;
  }

  // Todas as props relevantes são iguais - não re-renderizar
  return true;
}

/** Colunas que ficam congeladas na variante compacta: a identificacao do anuncio.
 *  `status` fica ENTRE selecao e nome nas abas que o tem (todas menos por-anuncio):
 *  fora da lista, a divisoria caia 80px antes do fim do nome e, ao rolar, o nome
 *  congelava por cima do status, que passava por baixo como uma "segunda coluna". */
const PINNED_COLUMN_IDS = new Set(["select", "status", "ad_name"]);

/** Colunas de dimensao (uma linha de texto) — o resto com largura e metrica (MetricCell). */
const SKELETON_TEXT_COLUMN_IDS = new Set(["tags", "pack", "account", "created_date"]);

export const TableContent = React.memo(function TableContent({ table, isLoadingEffective, isError, onRetry, currentTab, setSelectedAd, sorting, rowSelection, pinSelectionToTop = false, onVisibleRowKeysChange, onOpenDrill, globalFilter, groupByAdNameEffective, cellMode = "trend", variant = "detailed" }: TableContentProps) {
  const t = useTranslations("manager");
  const tableContainerRef = useRef<HTMLDivElement | null>(null);
  const resizeObserverRef = useRef<ResizeObserver | null>(null);
  const styles = VARIANT_STYLES[variant];

  // IDENTIFICACAO CONGELADA (so na variante compacta): as metricas passam POR TRAS do
  // nome, entao nunca se perde de qual anuncio a linha fala. A divisoria explica o corte
  // com a tabela parada; a sombra so aparece quando ha coluna escondida atras.
  const [isScrolledX, setIsScrolledX] = useState(false);
  const [containerHeight, setContainerHeight] = useState(0);
  // Largura VISIVEL do container: o estado vazio/erro e centralizado nela, nao na largura
  // da tabela (19 colunas passam da tela e o aviso ia parar fora de vista, a direita).
  const [containerWidth, setContainerWidth] = useState(0);
  // Ref de callback (e nao efeito com deps): o container so existe depois do primeiro
  // render util, e assim a medicao comeca no instante em que ele entra no DOM.
  const setTableContainer = useCallback((element: HTMLDivElement | null) => {
    tableContainerRef.current = element;
    setContainerHeight(element?.clientHeight ?? 0);
    setContainerWidth(element?.clientWidth ?? 0);
    resizeObserverRef.current?.disconnect();
    if (!element || typeof ResizeObserver === "undefined") return;
    resizeObserverRef.current = new ResizeObserver((entries) => {
      const height = entries[0]?.contentRect.height ?? 0;
      const width = entries[0]?.contentRect.width ?? 0;
      setContainerHeight((previous) => (Math.abs(previous - height) < 1 ? previous : height));
      setContainerWidth((previous) => (Math.abs(previous - width) < 1 ? previous : width));
    });
    resizeObserverRef.current.observe(element);
  }, []);
  useEffect(() => () => resizeObserverRef.current?.disconnect(), []);
  // No proprio evento, e nao por listener em efeito: o container so existe depois do
  // skeleton, e um efeito com deps [variant] nunca via a versao final. `setState` com
  // funcao evita re-render a cada frame de rolagem.
  const handleContainerScroll = useCallback((event: React.UIEvent<HTMLDivElement>) => {
    const scrolled = event.currentTarget.scrollLeft > 2;
    setIsScrolledX((previous) => (previous === scrolled ? previous : scrolled));
  }, []);

  const { pinnedOffsets, pinnedWidth } = useMemo(() => {
    if (variant !== "minimal") return { pinnedOffsets: null, pinnedWidth: 0 };
    const offsets = new Map<string, { left: number }>();
    let left = 0;
    for (const column of table.getVisibleLeafColumns()) {
      if (!PINNED_COLUMN_IDS.has(column.id)) continue;
      offsets.set(column.id, { left });
      left += column.getSize();
    }
    return { pinnedOffsets: offsets, pinnedWidth: left };
  }, [variant, table.getState().columnSizing, table.getState().columnVisibility]);

  const pinnedCellProps = (columnId: string, isHeader: boolean) => {
    const pin = pinnedOffsets?.get(columnId);
    if (!pin) return {};
    return {
      className: cn("sticky z-10", isHeader ? "bg-card" : "bg-inherit"),
      style: { left: pin.left },
    };
  };

  // OTIMIZAÇÃO CRÍTICA: Memoizar rows para evitar processar 873 linhas durante resize
  // rows só deve ser recalculado quando dados, filtros ou sorting mudarem
  // NÃO recalcular quando apenas columnSizing mudar (durante resize)
  // `rowSelection` entra nas deps só por causa do pin: sem ele marcar um checkbox não
  // reordenaria. Quando o pin está desligado (caso comum), `orderSelectedFirst` nem roda.
  // eslint-disable-next-line react-hooks/exhaustive-deps -- columnFilters/sorting comparados por referência, suficiente pois vêm de state controlado
  const rows = useMemo(() => {
    const base = table.getRowModel().rows;
    if (!pinSelectionToTop) return base;
    return orderSelectedFirst(base, (row) => row.getIsSelected()) as typeof base;
  }, [table.options.data, table.getState().columnFilters, globalFilter, sorting, rowSelection, pinSelectionToTop]);

  // Ligar o pin com a tabela rolada colocaria a seleção no topo FORA da vista — o usuário
  // pediu justamente para vê-las juntas. Só ao LIGAR: rolar a cada linha marcada depois
  // disso arrancaria a tabela debaixo do cursor enquanto ele continua selecionando.
  useEffect(() => {
    if (!pinSelectionToTop) return;
    tableContainerRef.current?.scrollTo({ top: 0, behavior: "smooth" });
  }, [pinSelectionToTop]);

  // Estado para controlar se está redimensionando uma coluna
  const [isResizing, setIsResizing] = useState(false);
  // Estado para armazenar a posição do mouse durante o resize (linha visual)
  const [resizePosition, setResizePosition] = useState<number | null>(null);

  // Adicionar listeners globais para detectar quando o resize termina
  useEffect(() => {
    if (!isResizing) return;

    const handleMouseMove = (e: MouseEvent) => {
      setResizePosition(e.clientX);
    };

    const handleMouseUp = (e: MouseEvent) => {
      // O TanStack Table com columnResizeMode: "onEnd" processa o mouseup internamente
      // Precisamos garantir que o estado seja atualizado após o próximo frame
      // para que o TanStack Table tenha tempo de processar o evento
      requestAnimationFrame(() => {
        setIsResizing(false);
        setResizePosition(null);
      });
    };

    const handleMouseLeave = () => {
      setIsResizing(false);
      setResizePosition(null);
    };

    // Adicionar listeners no documento para capturar mesmo se o mouse sair do elemento
    // Usar capture: false para não interferir com o handler do TanStack Table
    document.addEventListener("mousemove", handleMouseMove, { passive: true });
    document.addEventListener("mouseup", handleMouseUp, { capture: false });
    document.addEventListener("mouseleave", handleMouseLeave);

    return () => {
      document.removeEventListener("mousemove", handleMouseMove);
      document.removeEventListener("mouseup", handleMouseUp);
      document.removeEventListener("mouseleave", handleMouseLeave);
    };
  }, [isResizing]);

  // Estimativa de altura de linha por variante (real é medida via measureElement)
  const estimateSize = useCallback(() => styles.estimateSize, [styles.estimateSize]);

  // Handler de click nas linhas memoizado para evitar recriação
  const handleRowClick = useCallback(
    (e: React.MouseEvent<HTMLTableRowElement>, row: any) => {
      // Prevenir click durante o resize
      if (isResizing) {
        e.preventDefault();
        e.stopPropagation();
        return;
      }
      const original = row.original as RankingsItem;
      // Abas drillable (por-campanha e por-conjunto): abrir modal de drill
      if (currentTab === "por-campanha" || currentTab === "por-conjunto") {
        onOpenDrill?.(original);
        return;
      }
      setSelectedAd(original);
    },
    [isResizing, currentTab, onOpenDrill, setSelectedAd],
  );

  // ESQUELETO PREENCHE A ALTURA VISIVEL. A conta usa a altura medida do container E a da
  // propria linha de esqueleto: pela estimativa fixa (40px) a linha real saia menor que
  // isso e sobrava um vazio embaixo do carregamento.
  const [skeletonRowHeight, setSkeletonRowHeight] = useState(0);
  const measureSkeletonRow = useCallback((element: HTMLTableRowElement | null) => {
    if (!element) return;
    const height = element.getBoundingClientRect().height;
    setSkeletonRowHeight((previous) => (height <= 0 || Math.abs(previous - height) < 1 ? previous : height));
  }, []);
  const skeletonRowPitch = (skeletonRowHeight || styles.estimateSize) + styles.rowGap;
  const skeletonRowCount = Math.max(6, Math.ceil((containerHeight || 640) / skeletonRowPitch) + 1);

  const rowVirtualizer = useVirtualizer({
    count: isLoadingEffective ? skeletonRowCount : rows.length,
    getScrollElement: () => tableContainerRef.current,
    estimateSize,
    overscan: styles.overscan,
  });

  const virtualRows = rowVirtualizer.getVirtualItems();
  const totalSize = rowVirtualizer.getTotalSize();

  const getSeriesGroupKey = useCallback(
    (row: any): string => {
      const original = row?.original as RankingsItem | undefined;
      if (!original) return "";
      if ((original as any).group_key) return String((original as any).group_key);
      if (currentTab === "individual") return String(original.ad_id || "");
      if (currentTab === "por-conjunto") return String((original as any).adset_id || "");
      if (currentTab === "por-campanha") return String((original as any).campaign_id || "");
      return String(original.ad_name || original.ad_id || "");
    },
    [currentTab],
  );

  useEffect(() => {
    if (!onVisibleRowKeysChange) return;
    if (isLoadingEffective) {
      return;
    }
    const keys = virtualRows
      .map((virtualRow) => rows[virtualRow.index])
      .filter(Boolean)
      .map((row) => getSeriesGroupKey(row))
      .filter(Boolean);
    if (keys.length === 0) return;
    onVisibleRowKeysChange(Array.from(new Set(keys)));
  }, [virtualRows, rows, getSeriesGroupKey, onVisibleRowKeysChange, isLoadingEffective]);

  // Celulas do esqueleto: mesmas caixas das celulas reais, para a linha ter a mesma altura.
  const skeletonShowThumbnail = currentTab !== "por-conjunto" && currentTab !== "por-campanha";
  // Mesma condicao do AdNameCell: a segunda linha vira o botao de drill (py-1 → 24px).
  const skeletonCanDrill = !!onOpenDrill && (groupByAdNameEffective || currentTab === "por-conjunto" || currentTab === "por-campanha");
  const skeletonNameCell = (
    <div className="flex w-full items-center gap-3">
      {skeletonShowThumbnail && <Skeleton className={cn(styles.skeletonThumb, "flex-shrink-0 rounded-sm")} />}
      <div className="min-w-0 flex-1">
        <div className={cn("flex items-center", styles.skeletonNameLine)}>
          <Skeleton className="h-3 w-3/4" />
        </div>
        {skeletonCanDrill ? (
          <div className="mt-1 flex h-6 items-center px-2">
            <Skeleton className="h-3 w-20" />
          </div>
        ) : (
          <div className="flex h-4 items-center">
            <Skeleton className="h-3 w-1/2" />
          </div>
        )}
      </div>
    </div>
  );
  // BudgetCell: valor (text-sm) + "Diário" (text-xs leading-none) dentro de py-0.5.
  const skeletonBudgetCell = (
    <div className="flex flex-col items-center py-0.5">
      <div className="flex h-5 items-center">
        <Skeleton className="h-3 w-16" />
      </div>
      <div className="flex h-3 items-center">
        <Skeleton className="h-2 w-10" />
      </div>
    </div>
  );
  // MetricCell: o que fica acima do numero depende do modo (tendencia / variacao / valor).
  const skeletonMetricCell = (
    <div className={cn("flex flex-col items-center", styles.skeletonStackGap)}>
      {cellMode === "trend" && <SparklineSkeleton minimal={styles.skeletonSparklineMinimal} />}
      {cellMode === "delta" && <Skeleton className="h-4 w-10 rounded-sm" />}
      <Skeleton className={styles.skeletonValue} />
    </div>
  );

  // Calculate padding for virtualization
  const paddingTop = virtualRows.length > 0 ? virtualRows[0]?.start || 0 : 0;
  const paddingBottom = virtualRows.length > 0 ? totalSize - (virtualRows[virtualRows.length - 1]?.end || 0) : 0;

  return (
    <div className={cn("w-full h-full flex-1 flex flex-col relative min-h-0", variant === "minimal" && "overflow-hidden rounded-lg border border-border")}>
      {/* Overlay invisível durante resize para capturar eventos globalmente */}
      {isResizing && (
        <div
          className="fixed inset-0 z-overlay cursor-col-resize"
          style={{ pointerEvents: "auto" }}
          onMouseUp={(e) => {
            // O TanStack Table com columnResizeMode: "onEnd" processa o mouseup internamente
            // Precisamos garantir que o estado seja atualizado após o próximo frame
            // para que o TanStack Table tenha tempo de processar o evento
            requestAnimationFrame(() => {
              setIsResizing(false);
              setResizePosition(null);
            });
          }}
        />
      )}
      {/* Linha vertical que acompanha o mouse durante resize */}
      {isResizing && resizePosition !== null && <div className="fixed top-0 bottom-0 w-[2px] bg-primary z-overlay pointer-events-none" style={{ left: `${resizePosition}px` }} />}
      {/* DIVISORIA DA IDENTIFICACAO: um elemento so, ancorado na largura das colunas
          congeladas. Por celula ela falhava — com `border-collapse` o Chrome nao pinta
          borda nem sombra em celula `sticky`, e as linhas de preenchimento da
          virtualizacao deixavam buracos. Assim a linha e continua e custa um nó. */}
      {variant === "minimal" && pinnedWidth > 0 && (
        <div aria-hidden className="pointer-events-none absolute inset-y-0 z-sticky flex" style={{ left: pinnedWidth }}>
          <div className="w-px bg-border" />
          {/* A profundidade e uma FAIXA de degrade, nao box-shadow: numa linha de 1px o
              recuo negativo da sombra a colapsa, e ela nunca chega a ser pintada. */}
          <div className={cn("w-3 bg-gradient-to-r from-black/25 to-transparent transition-opacity duration-150", isScrolledX ? "opacity-100" : "opacity-0")} />
        </div>
      )}
      <div ref={setTableContainer} className={styles.container} onScroll={variant === "minimal" ? handleContainerScroll : undefined}>
        <table className={styles.table} style={{ tableLayout: "fixed" }}>
          <colgroup>
            {table.getVisibleLeafColumns().map((column) => (
              <col key={column.id} style={{ width: column.getSize() }} />
            ))}
          </colgroup>
          <thead className={styles.thead}>
            {table.getHeaderGroups().map((hg) => (
              <tr key={hg.id} className={styles.headerRow}>
                {hg.headers.map((header) => {
                  const headerAlign = header.column.id === "ad_name" ? "text-left" : "text-center";
                  const justify = header.column.id === "ad_name" ? "justify-start" : "justify-center";
                  return (
                    <th
                      key={header.id}
                      {...pinnedCellProps(header.column.id, true)}
                      className={cn(styles.th(headerAlign), pinnedCellProps(header.column.id, true).className)}
                      style={{ ...(styles.thWidthStyle ? { width: header.getSize() } : {}), ...pinnedCellProps(header.column.id, true).style }}
                    >
                      {header.isPlaceholder ? null : (
                        <div
                          className={`flex items-center ${justify} ${styles.sortGap} ${header.column.getCanSort() && !isResizing ? "cursor-pointer select-none hover:text-primary" : ""} ${header.column.getIsSorted() ? "text-primary" : ""}`}
                          onClick={(e) => {
                            if (isResizing) {
                              e.preventDefault();
                              e.stopPropagation();
                              return;
                            }
                            header.column.getToggleSortingHandler()?.(e);
                          }}
                          style={{ pointerEvents: isResizing ? "none" : "auto" }}
                        >
                          {flexRender(header.column.columnDef.header, header.getContext())}
                        </div>
                      )}
                      {header.column.getCanResize() && (
                        <div
                          onMouseDown={(e) => {
                            e.stopPropagation();
                            setIsResizing(true);
                            // Chamar o handler do TanStack Table para iniciar o resize
                            header.getResizeHandler()(e);
                          }}
                          onTouchStart={(e) => {
                            e.stopPropagation();
                            setIsResizing(true);
                            header.getResizeHandler()(e);
                          }}
                          className={`absolute right-0 top-0 h-full ${styles.resizeHandle} cursor-col-resize select-none touch-none hover:bg-border z-10`}
                          style={{ userSelect: "none", WebkitUserSelect: "none", pointerEvents: "auto" }}
                        />
                      )}
                    </th>
                  );
                })}
              </tr>
            ))}
          </thead>
          <tbody>
            {paddingTop > 0 && (
              <tr>
                <td style={{ height: `${paddingTop}px` }} />
              </tr>
            )}
            {isLoadingEffective ? (
              // Loading skeletons
              virtualRows.map((virtualRow) => (
                <tr
                  key={`skeleton-${virtualRow.index}`}
                  data-index={virtualRow.index}
                  ref={(element) => {
                    rowVirtualizer.measureElement(element);
                    if (virtualRow.index === 0) measureSkeletonRow(element);
                  }}
                  className={styles.skeletonRow}
                >
                  {table.getVisibleLeafColumns().map((column, colIndex) => {
                    const isFirstColumn = column.id === "ad_name";
                    const cellAlign = isFirstColumn ? "text-left" : "text-center";
                    const isFirst = colIndex === 0;
                    const isLast = colIndex === table.getVisibleLeafColumns().length - 1;
                    // Colunas auxiliares de filtro (adset_name/campaign_name/active_count) têm
                    // largura 0 e não renderizam conteúdo real. Sem este guard, o pill (w-16) delas
                    // transbordava o td de 0px (via mx-auto) e "vazava" para a coluna vizinha — o
                    // skeleton dobrado que aparecia logo antes da coluna Spend.
                    let content: React.ReactNode = null;
                    if (isFirstColumn) {
                      content = skeletonNameCell;
                    } else if (column.id === "select") {
                      content = <Skeleton className="mx-auto h-4 w-4 rounded-sm" />;
                    } else if (column.id === "status") {
                      // Switch: h-6 w-11
                      content = <Skeleton className="mx-auto h-6 w-11 rounded-full" />;
                    } else if (column.id === "budget") {
                      content = skeletonBudgetCell;
                    } else if (SKELETON_TEXT_COLUMN_IDS.has(column.id)) {
                      content = <Skeleton className={cn(styles.skeletonValue, "mx-auto")} />;
                    } else if (column.getSize() > 0) {
                      content = skeletonMetricCell;
                    }
                    return (
                      <td
                        key={column.id}
                        {...pinnedCellProps(column.id, false)}
                        className={cn(styles.cell(cellAlign, isFirst, isLast), pinnedCellProps(column.id, false).className)}
                        style={pinnedCellProps(column.id, false).style}
                      >
                        {content}
                      </td>
                    );
                  })}
                </tr>
              ))
            ) : rows.length === 0 ? (
              <tr>
                <td colSpan={table.getVisibleLeafColumns().length} className="p-0">
                  {/* sticky left-0 + largura visivel: o bloco fica parado na area que se ve
                      enquanto a tabela rola na horizontal por baixo dele. */}
                  <div className={cn("sticky left-0 flex justify-center", styles.emptyTd)} style={containerWidth > 0 ? { width: containerWidth } : undefined}>
                    {isError ? (
                      // Erro tem corpo proprio (tinta destrutiva): a tabela nao tem fundo e uma
                      // frase solta lia como algo abaixo dela, nao no lugar das linhas.
                      <StatePanel
                        kind="error"
                        title={t("loadErrorTitle")}
                        message={t("loadErrorHint")}
                        action={
                          onRetry && (
                            <Button type="button" onClick={() => onRetry()}>
                              <IconRefresh className="h-4 w-4" />
                              {t("retry")}
                            </Button>
                          )
                        }
                        frame="tint"
                        className="my-6"
                      />
                    ) : (
                      <StatePanel kind="empty" message={t("table.noResults")} density="compact" />
                    )}
                  </div>
                </td>
              </tr>
            ) : (
              // Virtualized rows
              virtualRows.map((virtualRow) => {
                const row = rows[virtualRow.index];

                return (
                  <tr key={row.id} data-index={virtualRow.index} ref={rowVirtualizer.measureElement} className={styles.row(isResizing)} onClick={(e) => handleRowClick(e, row)}>
                    {row.getVisibleCells().map((cell, cellIndex) => {
                      const cellAlign = cell.column.id === "ad_name" ? "text-left" : "text-center";
                      const isFirst = cellIndex === 0;
                      const isLast = cellIndex === row.getVisibleCells().length - 1;
                      // A célula de seleção entrega o padding para dentro: o conteúdo é um alvo
                      // `absolute inset-0` que ocupa a célula inteira (ver managerTableColumns).
                      const isSelectCell = cell.column.id === "select";
                      return (
                        <td
                          key={cell.id}
                          {...pinnedCellProps(cell.column.id, false)}
                          className={cn(styles.cell(cellAlign, isFirst, isLast, isSelectCell), pinnedCellProps(cell.column.id, false).className)}
                          style={pinnedCellProps(cell.column.id, false).style}
                        >
                          {flexRender(cell.column.columnDef.cell, cell.getContext())}
                        </td>
                      );
                    })}
                  </tr>
                );
              })
            )}
            {paddingBottom > 0 && (
              <tr>
                <td style={{ height: `${paddingBottom}px` }} />
              </tr>
            )}
          </tbody>
        </table>
      </div>

    </div>
  );
}, areTableContentPropsEqual);
