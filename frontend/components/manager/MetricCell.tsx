"use client";

import React from "react";
import { SparklineBars, getSparklineBarNumericDisplay } from "@/components/common/SparklineBars";
import { SparklineSkeleton } from "@/components/common/SparklineSkeleton";
import { MetricNotApplicable } from "@/components/common/MetricNotApplicable";
import { useRowHoveredDay, setHoveredBar, clearHoveredBar } from "@/lib/hooks/useRowBarHover";
import { Badge } from "@/components/ui/badge";
import { RankingsItem } from "@/lib/api/schemas";
import type { ManagerCellMode } from "./managerCellMode";
import { cn } from "@/lib/utils/cn";
import { rowMqlCut } from "@/lib/utils/mqlMetrics";

const MQL_SERIES_METRICS: ReadonlySet<string> = new Set(["mqls", "cpmql", "mql_rate"]);
import { getMetricQualityToneByAverage, getMetricValueTextClass } from "@/lib/utils/metricQuality";
import {
  buildMetricSeriesFromSourceSeries,
  formatMetricValue,
  getManagerMetricCurrentValue,
  getManagerMetricDeltaPresentation,
  getManagerMetricEmptyKind,
  getManagerMetricTrendPresentation,
  getMetricSeriesAvailability,
  type ManagerAverages,
  type ManagerMetricKey,
} from "@/lib/metrics";

interface MetricCellProps {
  row: RankingsItem | { original?: RankingsItem };
  value: React.ReactNode;
  metric: ManagerMetricKey;
  getRowKey: (row: any) => string;
  byKey: Map<string, any>;
  endDate?: string;
  /** O que a célula mostra acima do número: nada, a variação vs. média ou o sparkline. */
  cellMode?: ManagerCellMode;
  averages: ManagerAverages;
  formatCurrency: (n: number) => string;
  actionType?: string;
  hasSheetIntegration?: boolean;
  mqlLeadscoreMin?: number | null;
  minimal?: boolean; // Prop para modo minimal
  lightweight?: boolean; // Quando true, SparklineBars usa title nativo em vez de Radix Tooltip
  colorMetricValue?: boolean; // Quando true, colore o número da métrica pela distância da média (escala de 5 tons, igual aos sparklines)
}

// Custom comparison function for React.memo
function arePropsEqual(prev: MetricCellProps, next: MetricCellProps): boolean {
  // Value comparison removida: value é sempre um novo ReactNode criado inline,
  // então a comparação sempre retorna false, tornando o memo ineficaz.
  // O valor real já é verificado através da comparação do row.original abaixo.

  // Metric comparison
  if (prev.metric !== next.metric) return false;

  // Row comparison (check original object reference)
  const prevOriginal = "original" in prev.row ? prev.row.original : prev.row;
  const nextOriginal = "original" in next.row ? next.row.original : next.row;
  if (prevOriginal !== nextOriginal) return false;

  // Primitive props
  if (prev.endDate !== next.endDate) return false;
  if (prev.cellMode !== next.cellMode) return false;
  if (prev.actionType !== next.actionType) return false;
  if (prev.hasSheetIntegration !== next.hasSheetIntegration) return false;
  if (prev.mqlLeadscoreMin !== next.mqlLeadscoreMin) return false;
  if (prev.minimal !== next.minimal) return false;
  if (prev.lightweight !== next.lightweight) return false;
  if (prev.colorMetricValue !== next.colorMetricValue) return false;

  // Function references (should be stable if parent uses useCallback)
  if (prev.getRowKey !== next.getRowKey) return false;
  if (prev.formatCurrency !== next.formatCurrency) return false;

  // Map reference comparison (byKey should be stable via useMemo)
  if (prev.byKey !== next.byKey) return false;

  // Averages comparison (compare relevant metric average only)
  const avgKey = prev.metric === "cpmql" ? "cpmql" : prev.metric;
  if (prev.averages[avgKey] !== next.averages[avgKey]) return false;

  return true;
}

export const MetricCell = React.memo(function MetricCell({ row, value, metric, getRowKey, byKey, endDate, cellMode = "trend", averages, formatCurrency, actionType, hasSheetIntegration, mqlLeadscoreMin: screenMqlLeadscoreMin, minimal = false, lightweight = false, colorMetricValue = false }: MetricCellProps) {
  // row já é o objeto agregado (info.row.original), então precisamos ajustar
  const original: RankingsItem = ("original" in row ? row.original : row) as RankingsItem;
  // O corte de MQL da LINHA (carimbado pelo Manager), senão o da tela.
  const mqlLeadscoreMin = rowMqlCut(original, screenMqlLeadscoreMin);
  const rowKey = getRowKey(row);

  // Cor do número da métrica pela distância da média (mesma escala de 5 tons dos sparklines).
  // Usa os mesmos insumos do sparkline: valor atual da linha × média do pack × polaridade.
  // packAverage é null para "spend" (soma, não média) → sem cor, comportamento correto.
  const valueColorClass = React.useMemo(() => {
    if (!colorMetricValue) return "";
    const currentValue = getManagerMetricCurrentValue(original as any, metric, { actionType, mqlLeadscoreMin, hasSheetIntegration });
    if (currentValue == null || !Number.isFinite(currentValue)) return "";
    const { packAverage, inverseColors } = getManagerMetricTrendPresentation(metric, averages);
    if (packAverage == null) return "";
    const tone = getMetricQualityToneByAverage(currentValue, packAverage, inverseColors);
    return getMetricValueTextClass(tone);
  }, [colorMetricValue, original, metric, actionType, mqlLeadscoreMin, hasSheetIntegration, averages]);

  // Métrica de VÍDEO numa linha de IMAGEM: não se aplica. Sai antes de tudo —
  // antes do skeleton, do sparkline e do hover — porque não há série para animar
  // nem dia para destacar. É a única ausência que ganha ícone; as outras (CPR sem
  // conversão, CTR sem impressão) seguem com travessão e sparkline.
  const emptyKind = getManagerMetricEmptyKind(original as any, metric, { actionType, mqlLeadscoreMin, hasSheetIntegration });

  // Dia em hover para esta linha (sincronizado entre todas as colunas via store por rowKey).
  // A data (quando relevante) é mostrada pela tooltip flutuante do próprio SparklineBars,
  // ancorada na barra sob o cursor — aqui só trocamos o número exibido.
  const hoveredDayIndex = useRowHoveredDay(rowKey);
  const valueFormatter = React.useCallback(
    (n: number) => formatMetricValue(metric, n, { currencyFormatter: formatCurrency }),
    [metric, formatCurrency],
  );
  const handleBarHover = React.useCallback((index: number) => setHoveredBar(rowKey, index), [rowKey]);
  const handleBarLeave = React.useCallback(() => clearHoveredBar(rowKey), [rowKey]);

  const seriesLoading = Boolean((original as any).series_loading);
  const BAR_COUNT = 5;
  const FADE_DURATION_MS = 500;
  const STAGGER_MS = 250;
  const SPARKLINE_START_DELAY_MS = 250;
  const loadedBarsCount =
    Array.isArray((original as any).series?.axis) && (original as any).series.axis.length > 0
      ? Math.min(BAR_COUNT, (original as any).series.axis.length)
      : BAR_COUNT;
  const TOTAL_STAGGERED_TRANSITION_MS = SPARKLINE_START_DELAY_MS + (Math.max(loadedBarsCount, 1) - 1) * STAGGER_MS + FADE_DURATION_MS;
  // "skeleton": apenas skeleton visível
  // "transition": skeleton saindo + sparkline entrando (sobrepostos)
  // "done": apenas sparkline visível (skeleton desmontado)
  const [sparklinePhase, setSparklinePhase] = React.useState<"skeleton" | "transition" | "done">(seriesLoading ? "skeleton" : "done");
  const fadeTimerRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);

  React.useEffect(() => {
    if (fadeTimerRef.current) {
      clearTimeout(fadeTimerRef.current);
      fadeTimerRef.current = null;
    }

    if (cellMode !== "trend") {
      setSparklinePhase("done");
      return;
    }

    if (seriesLoading) {
      setSparklinePhase("skeleton");
      return;
    }

    setSparklinePhase((prev) => {
      if (prev === "skeleton") {
        // Após a transição completa, remove o skeleton do DOM sem trocar o SparklineBars
        fadeTimerRef.current = setTimeout(() => {
          setSparklinePhase("done");
          fadeTimerRef.current = null;
        }, TOTAL_STAGGERED_TRANSITION_MS);
        return "transition";
      }
      // Se já estava em "done" (dados carregados sem passar pelo skeleton), mantém
      return "done";
    });

    return () => {
      if (fadeTimerRef.current) {
        clearTimeout(fadeTimerRef.current);
        fadeTimerRef.current = null;
      }
    };
  }, [seriesLoading, cellMode, TOTAL_STAGGERED_TRANSITION_MS]);

  if (emptyKind === "format") {
    return <MetricNotApplicable minimal={minimal} />;
  }

  if (cellMode === "trend" && sparklinePhase === "skeleton") {
    return (
      <div className={`flex flex-col items-center ${minimal ? "gap-1" : "gap-3"}`}>
        <SparklineSkeleton minimal={minimal} barCount={loadedBarsCount} staggeredFadeOut={false} />
        <span className={cn(minimal ? "text-xs" : "text-base", "font-medium leading-none", valueColorClass)}>{value}</span>
      </div>
    );
  }

  const dates = original.series?.axis || (endDate ? byKey.get(rowKey)?.axis : null);

  const seriesData = original.series ? (original.series as any) : endDate ? byKey.get(rowKey)?.series : undefined;
  // Linha sem corte (packs com cortes diferentes): o número é "—", e o sparkline de MQL
  // também — a série do banco conta cada dia pelo corte de cada pack.
  const s = mqlLeadscoreMin === null && MQL_SERIES_METRICS.has(metric) ? undefined : buildMetricSeriesFromSourceSeries(seriesData, metric, { actionType, mqlLeadscoreMin });

  // Normalizar s para sempre ser um array (padronizar undefined → array de nulls)
  // Isso garante que sempre renderizamos o sparkline, mesmo quando não há dados
  const normalizedSeries = s || (dates ? Array(dates.length).fill(null) : Array(5).fill(null));

  // Modo "trend": sparkline acima do número
  if (cellMode === "trend") {
    const trendPresentation = getManagerMetricTrendPresentation(metric, averages);

    // Obter série apropriada para determinar disponibilidade de dados baseada na métrica
    const seriesData = original.series ? (original.series as any) : undefined;
    const { dataAvailability, zeroValueLabel } = getMetricSeriesAvailability(seriesData, metric, {
      actionType,
      mqlLeadscoreMin,
    });

    // Dia em hover (sincronizado entre colunas da linha): troca o número exibido pelo
    // valor daquele dia. Cada célula calcula o próprio valor a partir do índice
    // compartilhado — usa os mesmos insumos do sparkline. Convenção numérica pura
    // ("—" para indefinido, valor formatado inclusive zero real) para coincidir com
    // o vocabulário da célula agregada (fora do hover) — a data/label verbal fica na
    // tooltip flutuante do próprio sparkline, não aqui.
    const idx = hoveredDayIndex;
    const isDayHovered = idx != null && idx >= 0;
    let hoveredDisplay: string | null = null;
    let hoveredColorClass = "";
    if (isDayHovered) {
      const hv = normalizedSeries[idx] as number | null | undefined;
      const hasExplicit = Array.isArray(dataAvailability) && idx < dataAvailability.length;
      const hoveredHasData = hasExplicit ? dataAvailability[idx] === true : hv != null && !Number.isNaN(hv as number);
      hoveredDisplay = getSparklineBarNumericDisplay({ value: hv, hasData: hoveredHasData, valueFormatter });
      // Colore o número do dia igual à barra em hover (dia × média do pack), respeitando o toggle.
      if (colorMetricValue && hv != null && Number.isFinite(hv) && trendPresentation.packAverage != null) {
        hoveredColorClass = getMetricValueTextClass(getMetricQualityToneByAverage(Number(hv), trendPresentation.packAverage, trendPresentation.inverseColors));
      }
    }

    const valueNode = isDayHovered ? (
      <span className={cn(minimal ? "text-xs" : "text-base", "font-medium leading-none", hoveredColorClass)}>{hoveredDisplay}</span>
    ) : (
      <span className={cn(minimal ? "text-xs" : "text-base", "font-medium leading-none", valueColorClass)}>{value}</span>
    );

    // "transition": skeleton saindo + sparkline entrando sobrepostos.
    // "done": apenas sparkline, sem troca de nó (evita o piscar).
    // Em ambos os casos, o SparklineBars fica no DOM — só o skeleton é desmontado.
    const sparklineBars = (
      <SparklineBars
        series={normalizedSeries}
        size="small"
        className={minimal ? "w-12 h-4" : "w-16 h-6"}
        lightweight={lightweight}
        staggeredFadeIn={sparklinePhase === "transition"}
        fadeInDurationMs={FADE_DURATION_MS}
        fadeInStaggerMs={STAGGER_MS}
        fadeInStartDelayMs={sparklinePhase === "transition" ? SPARKLINE_START_DELAY_MS : 0}
        valueFormatter={valueFormatter}
        inverseColors={trendPresentation.inverseColors}
        packAverage={trendPresentation.packAverage}
        dynamicColor={!trendPresentation.colorless}
        colorMode={trendPresentation.useTrendMode ? "series" : undefined}
        dataAvailability={dataAvailability}
        zeroValueLabel={zeroValueLabel}
        dates={dates}
        hoveredIndex={hoveredDayIndex}
        onBarHover={handleBarHover}
        onBarLeave={handleBarLeave}
      />
    );

    if (sparklinePhase === "transition") {
      return (
        <div className={`flex flex-col items-center ${minimal ? "gap-1" : "gap-3"}`}>
          <div className={`relative ${minimal ? "w-12 h-4" : "w-16 h-6"}`}>
            <div className="absolute inset-0">
              <SparklineSkeleton
                minimal={minimal}
                barCount={loadedBarsCount}
                staggeredFadeOut
                fadeOutDurationMs={FADE_DURATION_MS}
                fadeOutStaggerMs={STAGGER_MS}
              />
            </div>
            <div className="absolute inset-0">
              {sparklineBars}
            </div>
          </div>
          <span className={cn(minimal ? "text-xs" : "text-base", "font-medium leading-none", valueColorClass)}>{value}</span>
        </div>
      );
    }

    // "done": skeleton desmontado, SparklineBars sem animação de entrada (já estava visível)
    return (
      <div className={`flex flex-col items-center ${minimal ? "gap-1" : "gap-3"}`}>
        {sparklineBars}
        {valueNode}
      </div>
    );
  }

  // Modo "value": a célula é só o número — sem badge de variação e sem sparkline
  // (e, por consequência, sem nenhuma série pedida ao backend).
  if (cellMode === "value") {
    return (
      <div className={`flex flex-col items-center ${minimal ? "gap-1" : "gap-3"}`}>
        <span className={cn(minimal ? "text-xs" : "text-base", "font-medium leading-none", valueColorClass)}>{value}</span>
      </div>
    );
  }

  const currentValue = getManagerMetricCurrentValue(original as any, metric, {
    actionType,
    mqlLeadscoreMin,
    hasSheetIntegration,
  });
  const deltaPresentation = getManagerMetricDeltaPresentation(original as any, metric, averages, {
    actionType,
    mqlLeadscoreMin,
    hasSheetIntegration,
  });

  if (currentValue === null || isNaN(currentValue) || !isFinite(currentValue) || deltaPresentation.kind === "hidden") {
    // Se não conseguimos extrair o valor, mostrar apenas o valor original
    return (
      <div className="flex flex-col items-center gap-3">
        <span className={cn("text-base font-medium leading-none", valueColorClass)}>{value}</span>
      </div>
    );
  }

  // Modo "média": badge só verde (melhora) / vermelho (piora) / neutro (empate) —
  // sem a escala de 5 tons usada em sparklines/cards (ver getManagerMetricDeltaPresentation).
  const deltaBadgeVariant = deltaPresentation.tone === "success" ? "success" : deltaPresentation.tone === "destructive" ? "destructive" : "outline";

  return (
    <div className={`flex flex-col items-center ${minimal ? "gap-1" : "gap-3"}`}>
      {/* success/destructive já vêm compactas do componente; outline (empate) precisa do mesmo tamanho aqui pontualmente, sem mudar o variant global (usado como chip maior em outras telas) */}
      <Badge variant={deltaBadgeVariant} className={deltaBadgeVariant === "outline" ? "rounded-sm px-1 py-0 text-2xs" : undefined}>
        {deltaPresentation.text}
      </Badge>
      <span className={cn(minimal ? "text-xs" : "text-base", "font-medium leading-none", valueColorClass)}>{value}</span>
    </div>
  );
}, arePropsEqual);
