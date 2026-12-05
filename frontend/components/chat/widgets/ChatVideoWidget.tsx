"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { AdPlayArea } from "@/components/common/AdPlayArea";
import { VideoPlayer } from "@/components/common/VideoPlayer";
import type { ChatVideoWidget as ChatVideoWidgetData, RankingsItem } from "@/lib/api/schemas";
import { useSharedAdNameDetail } from "@/lib/ads/sharedAdDetail";
import { cn } from "@/lib/utils/cn";
import { WidgetCard, useChatValueFormat } from "./shared";

// Ponto da curva da Meta -> segundo: 0..14 são segundos; depois 15, 20, 25, 30, 40, 50, 60.
const TAIL_SECONDS = [15, 20, 25, 30, 40, 50, 60];
const pointSecond = (i: number) => (i < 15 ? i : TAIL_SECONDS[i - 15] ?? 60);
const HOOK_SECOND = 3;

/**
 * show_video: o vídeo em pé à esquerda e, à direita, a curva de retenção (onde as pessoas
 * saem; o tracejado é o corte do hook, a linha branca acompanha o vídeo) ou a transcrição
 * (a frase que está tocando acende; clicar numa frase leva o vídeo até ela).
 * Vídeo e curva vêm do mesmo caminho da tela de detalhes, nos packs da conversa.
 */
export function ChatVideoWidget({ widget }: { widget: ChatVideoWidgetData }) {
  const { format } = useChatValueFormat();
  const row = useMemo(
    () => ({ ad_id: widget.ad_id, ad_name: widget.nome, group_key: widget.nome, thumbnail: widget.thumb ?? null }) as unknown as RankingsItem,
    [widget.ad_id, widget.nome, widget.thumb],
  );
  const { model, isLoadingMedia, isLoadingDetail } = useSharedAdNameDetail({
    ad: row,
    dateStart: widget.inicio,
    dateStop: widget.fim,
    actionType: widget.evento,
    enabled: !!widget.ad_id && !!widget.inicio && !!widget.fim,
    packIds: widget.packs,
  });
  const videoRef = useRef<HTMLVideoElement>(null);
  const [playing, setPlaying] = useState(false);
  const [now, setNow] = useState(0);
  const src = model?.videoSourceUrl ?? null;

  useEffect(() => {
    const v = videoRef.current;
    if (!v) return;
    const tick = () => setNow(v.currentTime);
    v.addEventListener("timeupdate", tick);
    return () => v.removeEventListener("timeupdate", tick);
  }, [playing, src]);

  const seek = (second: number) => {
    if (!src) return;
    setPlaying(true);
    requestAnimationFrame(() => {
      if (videoRef.current) videoRef.current.currentTime = second;
    });
  };

  return (
    <WidgetCard className="flex gap-3 p-3">
      <div className="w-36 shrink-0">
        {playing && src ? (
          <VideoPlayer ref={videoRef} src={src} autoPlay className="aspect-[9/16] w-full" />
        ) : (
          <AdPlayArea
            thumbnailUrl={widget.thumb ?? model?.thumbnailUrl ?? undefined}
            alt={widget.nome}
            aspectRatio="9:16"
            className="w-full rounded-md"
            alwaysShowPlay
            disablePlay={!src}
            onPlayClick={() => setPlaying(true)}
          />
        )}
        {!src && (
          <p className="mt-1 text-2xs text-muted-foreground">{isLoadingMedia ? "Carregando o vídeo…" : "Vídeo indisponível agora."}</p>
        )}
      </div>
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <span className="truncate text-xs font-medium text-foreground" title={widget.nome}>
          {widget.nome}
        </span>
        {widget.modo === "transcricao" ? (
          <Transcript segments={widget.segmentos ?? []} now={playing ? now : -1} onSeek={src ? seek : undefined} />
        ) : (
          <>
            <div className="flex gap-4">
              {[
                ["Hook", widget.hook],
                ["Hold", widget.hold_rate],
              ].map(([label, v]) => (
                <div key={label as string} className="flex flex-col">
                  <span className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">{label as string}</span>
                  <span className="text-lg font-semibold tabular-nums text-foreground">{format(v, "percent")}</span>
                </div>
              ))}
            </div>
            <RetentionMini curve={model?.retentionSeries ?? []} now={playing ? now : null} loading={!model || isLoadingDetail} />
          </>
        )}
      </div>
    </WidgetCard>
  );
}

function RetentionMini({ curve, now, loading }: { curve: number[]; now: number | null; loading: boolean }) {
  const pts = curve.map((v, i) => ({ s: pointSecond(i), v: Number(v) })).filter((p) => Number.isFinite(p.v));
  if (pts.length < 2) {
    return <p className="mt-auto text-xs text-muted-foreground">{loading ? "Carregando a curva…" : "Sem curva de retenção no período."}</p>;
  }
  const W = 260;
  const H = 140;
  const maxS = pts[pts.length - 1].s || 1;
  const top = Math.max(100, ...pts.map((p) => p.v));
  const x = (s: number) => (Math.min(s, maxS) / maxS) * W;
  const y = (v: number) => H - (v / top) * H;
  const line = pts.map((p, i) => `${i ? "L" : "M"}${x(p.s).toFixed(1)},${y(p.v).toFixed(1)}`).join(" ");
  return (
    <div className="mt-auto flex flex-col gap-1">
      <svg viewBox={`0 0 ${W} ${H}`} className="h-36 w-full overflow-visible" role="img" aria-label={`Curva de retenção: ${Math.round(pts[0].v)}% no início, ${Math.round(pts[pts.length - 1].v)}% aos ${maxS} s`}>
        <path d={`${line} L${W},${H} L0,${H} Z`} className="fill-primary-20" />
        <path d={line} className="fill-none stroke-primary-label" strokeWidth={2} />
        <line x1={x(HOOK_SECOND)} x2={x(HOOK_SECOND)} y1={0} y2={H} className="stroke-warning" strokeDasharray="3 3" />
        {now != null && <line x1={x(now)} x2={x(now)} y1={0} y2={H} className="stroke-foreground" strokeWidth={1.5} />}
        <line x1={0} x2={W} y1={H} y2={H} className="stroke-border" />
      </svg>
      <div className="flex justify-between text-2xs text-muted-foreground">
        <span>0 s</span>
        <span className="text-warning">{HOOK_SECOND} s · hook</span>
        <span>{maxS} s</span>
      </div>
    </div>
  );
}

function Transcript({ segments, now, onSeek }: { segments: { s: number; texto: string }[]; now: number; onSeek?: (s: number) => void }) {
  const active = segments.reduce((acc, seg, i) => (now >= seg.s ? i : acc), -1);
  const mmss = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  return (
    <ol className="flex flex-col gap-0.5">
      {segments.map((seg, i) => (
        <li key={`${seg.s}-${i}`}>
          <button
            type="button"
            disabled={!onSeek}
            onClick={() => onSeek?.(seg.s)}
            className={cn("focus-inset flex w-full gap-2 rounded-sm px-2 py-1 text-left", i === active ? "bg-primary-10" : "enabled:hover:bg-surface-2")}
          >
            <span className="w-8 shrink-0 text-2xs tabular-nums text-muted-foreground">{mmss(seg.s)}</span>
            <span className="text-xs leading-snug text-foreground">{seg.texto}</span>
          </button>
        </li>
      ))}
    </ol>
  );
}
