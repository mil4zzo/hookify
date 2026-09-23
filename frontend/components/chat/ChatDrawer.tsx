"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { IconArrowDown, IconInfoCircle, IconLayoutSidebarLeftExpand, IconList, IconMaximize, IconMinimize, IconX } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Sheet, SheetContent, SheetDescription, SheetTitle } from "@/components/ui/sheet";
import { InlineNotice, StatePanel, StateSkeleton } from "@/components/common/States";
import { useFilters } from "@/lib/hooks/useFilters";
import { useClientPacks } from "@/lib/hooks/useClientSession";
import { useChatDrawerStore } from "@/lib/store/chatDrawer";
import { chatKeys, pendingMessageOf, useCancelChatMessage, useChangeChatEvent, useChatConversations, useChatMessages, useChatStatus, useSendChatMessage } from "@/lib/hooks/useChat";
import { formatPeriodShort, formatSetupSummary, parseChatError, samePackSet } from "@/lib/chat/format";
import type { ChatConversation, ChatErrorDetail, ChatMessage } from "@/lib/api/schemas";
import { cn } from "@/lib/utils/cn";
import { useQueryClient } from "@tanstack/react-query";
import { ChatComposer } from "./ChatComposer";
import { ChatConversationList } from "./ChatConversationList";
import { ChatMessageItem } from "./ChatMessageItem";

const QUOTA_WARN_AT = 35;

/**
 * Drawer global do Chat Analista (design 6.6): Sheet de ~480 px em toda página
 * autenticada; "expandir" vira tela cheia em duas colunas (lista | chat).
 *
 * Setup herdado do topbar: packs + evento + período. Antes da primeira mensagem
 * o cabeçalho segue o topbar ao vivo; depois, a conversa manda — packs/período
 * mudados no topo viram aviso + "nova conversa", evento mudado aplica-se à
 * conversa (linha de sistema). Abrir uma conversa da lista nunca mexe no topbar.
 */
export function ChatDrawer() {
  const open = useChatDrawerStore((s) => s.open);
  const setOpen = useChatDrawerStore((s) => s.setOpen);
  const fullscreen = useChatDrawerStore((s) => s.fullscreen);
  const toggleFullscreen = useChatDrawerStore((s) => s.toggleFullscreen);
  const conversationId = useChatDrawerStore((s) => s.conversationId);
  const selectConversation = useChatDrawerStore((s) => s.selectConversation);
  const view = useChatDrawerStore((s) => s.view);
  const chosenModel = useChatDrawerStore((s) => s.model);
  const setModel = useChatDrawerStore((s) => s.setModel);
  const showList = useChatDrawerStore((s) => s.showList);
  const listCollapsed = useChatDrawerStore((s) => s.listCollapsed);
  const toggleListCollapsed = useChatDrawerStore((s) => s.toggleListCollapsed);

  const qc = useQueryClient();
  const { packs } = useClientPacks();
  const { selectedPackIds, actionType, effectiveDateRange } = useFilters();

  const status = useChatStatus(open);
  const conversations = useChatConversations(open);
  const messages = useChatMessages(conversationId, open);
  const send = useSendChatMessage();
  const cancel = useCancelChatMessage();
  const changeEvent = useChangeChatEvent();

  const enabled = status.data ? status.data.enabled : true;
  const quota = status.data?.quota ?? null;
  const busy = status.data?.busy ?? null;
  const maxPacks = status.data?.max_packs ?? 5;
  // Modelos do backend. O escolhido só vale enquanto estiver na lista (ela pode encolher
  // entre dois deploys); senão, o padrão do backend manda.
  const models = useMemo(() => status.data?.models ?? [], [status.data]);
  const model = useMemo(() => {
    const fallback = status.data?.default_model ?? models[0]?.id ?? null;
    return chosenModel && models.some((m) => m.id === chosenModel) ? chosenModel : fallback;
  }, [chosenModel, models, status.data]);
  const modelLabelOf = useCallback((id: string | null) => models.find((m) => m.id === id)?.label ?? null, [models]);

  const conversation: ChatConversation | null = messages.data?.conversation ?? null;
  const pending = pendingMessageOf(messages.data);

  // ── Setup: da conversa (se existe) ou do topbar ao vivo ───────────────────
  const livePackIds = useMemo(() => Array.from(selectedPackIds).sort(), [selectedPackIds]);
  const packNameOf = useCallback((id: string) => packs.find((p) => p.id === id)?.name ?? "pack removido", [packs]);
  const setupIds = conversation ? conversation.pack_ids : livePackIds;
  const setupSummary = formatSetupSummary({
    packNames: setupIds.map(packNameOf),
    actionType: conversation ? conversation.action_type : actionType,
    focusStart: conversation ? conversation.focus_date_start : effectiveDateRange.start,
    focusStop: conversation ? conversation.focus_date_stop : effectiveDateRange.end,
  });

  // ── Topbar mudou com a conversa aberta ────────────────────────────────────
  const packsDrifted = !!conversation && !samePackSet(conversation.pack_ids, livePackIds);
  const periodDrifted = !!conversation && !!effectiveDateRange.start && !!effectiveDateRange.end && (conversation.focus_date_start !== effectiveDateRange.start || conversation.focus_date_stop !== effectiveDateRange.end);
  const liveEvent = (actionType || "").trim() || null;
  const lastAppliedEvent = useRef<string | null | undefined>(undefined);
  useEffect(() => {
    if (!conversation || !open) return;
    if (lastAppliedEvent.current === undefined) {
      lastAppliedEvent.current = liveEvent; // ao abrir, não reaplica o que já está
      return;
    }
    if (liveEvent === lastAppliedEvent.current) return;
    lastAppliedEvent.current = liveEvent;
    if ((conversation.action_type || null) !== liveEvent && !pending) {
      changeEvent.mutate({ conversationId: conversation.id, actionType: liveEvent });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [liveEvent, conversation?.id, open]);
  useEffect(() => {
    lastAppliedEvent.current = undefined;
  }, [conversationId]);

  // ── Envio, erros, retry ───────────────────────────────────────────────────
  const [lastError, setLastError] = useState<ChatErrorDetail | { code: "network"; detail: string } | null>(null);
  const [prefill, setPrefill] = useState<string | null>(null);
  const listRef = useRef<HTMLDivElement>(null);

  // Envio otimista: a pergunta aparece na hora, com o "Lendo sua pergunta…" rodando,
  // em vez de sumir até o POST voltar (numa conversa nova são duas idas ao servidor:
  // criar a conversa e enviar). Some quando a resposta do POST entra no cache — ou,
  // em erro, a pergunta volta para o campo (prefill) e o aviso explica.
  const [optimistic, setOptimistic] = useState<{ text: string; at: string } | null>(null);
  const optimisticMessages = useMemo<ChatMessage[]>(
    () =>
      optimistic
        ? [
            { id: "optimistic-user", role: "user", content: optimistic.text, status: "complete", progress: [], tool_calls: [], created_at: optimistic.at },
            { id: "optimistic-assistant", role: "assistant", content: null, status: "pending", progress: [], tool_calls: [], created_at: optimistic.at },
          ]
        : [],
    [optimistic]
  );

  // Resposta terminou: o ponto do ícone no topbar e a lista só saberiam no próximo refetch.
  const pendingId = pending?.id ?? null;
  const prevPendingId = useRef<string | null>(null);
  useEffect(() => {
    if (prevPendingId.current && !pendingId) {
      qc.invalidateQueries({ queryKey: chatKeys.conversations });
      qc.invalidateQueries({ queryKey: chatKeys.status });
    }
    prevPendingId.current = pendingId;
  }, [pendingId, qc]);

  // O título chega DEPOIS da resposta (outro modelo escreve), então o refetch acima
  // ainda pega a conversa sem título. Quando ele enfim chega pela query das mensagens,
  // a linha da lista é corrigida no cache — sem ida ao servidor.
  const conversationTitle = conversation?.title ?? null;
  useEffect(() => {
    if (!conversationId || !conversationTitle) return;
    const cache = qc.getQueryData<{ conversations: ChatConversation[] }>(chatKeys.conversations);
    const linha = cache?.conversations.find((c) => c.id === conversationId);
    if (!linha) {
      qc.invalidateQueries({ queryKey: chatKeys.conversations });   // conversa nova, ainda fora da lista
      return;
    }
    if (linha.title === conversationTitle) return;
    qc.setQueryData(chatKeys.conversations, {
      conversations: cache!.conversations.map((c) => (c.id === conversationId ? { ...c, title: conversationTitle } : c)),
    });
  }, [conversationId, conversationTitle, qc]);

  const canSend = enabled && livePackIds.length > 0 && livePackIds.length <= maxPacks && (conversation ? conversation.status === "active" : true) && !pending && !busy && (!quota || quota.used < quota.quota);

  const disabledReason = !enabled
    ? "O analista está em manutenção."
    : conversation && conversation.status !== "active"
      ? "Um pack desta conversa não está mais acessível — abra uma conversa nova."
      : quota && quota.used >= quota.quota
        ? `Você usou as ${quota.quota} perguntas de hoje. Volta à meia-noite.`
        : busy
          ? "Ainda estou respondendo outra pergunta sua."
          : livePackIds.length === 0 && !conversation
            ? "Selecione ao menos um pack no topo."
            : livePackIds.length > maxPacks && !conversation
              ? `Selecione no máximo ${maxPacks} packs para conversar (${livePackIds.length} selecionados no topo).`
              : undefined;

  const onSend = useCallback(
    (text: string) => {
      setLastError(null);
      if (!conversation && (!effectiveDateRange.start || !effectiveDateRange.end)) {
        setLastError({ code: "network", detail: "Defina um período no topo antes de perguntar." });
        return;
      }
      setOptimistic({ text, at: new Date().toISOString() });
      send.mutate(
        {
          conversationId: conversation?.id ?? null,
          text,
          model,
          setup: {
            packIds: livePackIds,
            actionType: liveEvent,
            focusStart: effectiveDateRange.start as string,
            focusStop: effectiveDateRange.end as string,
          },
        },
        {
          onSuccess: (res) => {
            if (!conversation) selectConversation(res.conversationId);
          },
          onError: (err) => {
            const detail = parseChatError(err);
            setLastError(detail ?? { code: "network", detail: "Não consegui enviar agora. Tente de novo." });
            setPrefill(text);
            qc.invalidateQueries({ queryKey: chatKeys.status });
          },
          onSettled: () => setOptimistic(null),
        }
      );
    },
    [conversation, effectiveDateRange.start, effectiveDateRange.end, livePackIds, liveEvent, model, send, selectConversation, qc]
  );

  const lastUserText = useMemo(() => {
    const list = messages.data?.messages ?? [];
    for (let i = list.length - 1; i >= 0; i--) if (list[i].role === "user" && list[i].content) return list[i].content as string;
    return null;
  }, [messages.data]);

  const onRetry = useCallback(() => {
    if (lastUserText) setPrefill(lastUserText);
  }, [lastUserText]);

  const onCancel = useCallback(() => {
    if (conversation && pending) cancel.mutate({ conversationId: conversation.id, messageId: pending.id });
  }, [conversation, pending, cancel]);

  // ── Rolagem: sombras de corte e "ir para o fim" ───────────────────────────
  // `noFim` decide as duas coisas: se a resposta nova puxa a tela (quem subiu para
  // reler nao quer ser arrastado a cada passo do progresso) e se o botao aparece.
  const [noTopo, setNoTopo] = useState(true);
  const [noFim, setNoFim] = useState(true);
  const noFimRef = useRef(true);
  const medirRolagem = useCallback(() => {
    const el = listRef.current;
    if (!el) return;
    const fim = el.scrollHeight - el.scrollTop - el.clientHeight <= 24;   // folga de 1 linha
    noFimRef.current = fim;
    setNoFim(fim);
    setNoTopo(el.scrollTop <= 8);
  }, []);
  const irParaOFim = useCallback((comportamento: ScrollBehavior = "smooth") => {
    const el = listRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: comportamento });
  }, []);

  const msgCount = messages.data?.messages.length ?? 0;
  const progressCount = pending?.progress.length ?? 0;
  useEffect(() => {
    if (noFimRef.current) irParaOFim("auto");
    // o conteudo mudou de altura: as sombras precisam ser remedidas mesmo sem rolagem
    requestAnimationFrame(medirRolagem);
  }, [msgCount, progressCount, conversationId, view, optimistic, irParaOFim, medirRolagem]);

  const busyConversationTitle = busy?.conversation_id ? conversations.data?.conversations.find((c) => c.id === busy.conversation_id)?.title ?? "outra conversa" : null;

  // ── Corpo ─────────────────────────────────────────────────────────────────
  const body = (
    <div className="flex min-h-0 flex-1 flex-col">
     <div className="relative min-h-0 flex-1">
      {/* `scrollbar-gutter: stable both-edges`: sem isto a barra de rolagem come ~15 px
          SO da direita, e a coluna centralizada daqui fica meia barra a esquerda da
          coluna do campo, que nao rola. Reservando a calha dos dois lados, os dois
          centros voltam a coincidir. */}
      <div ref={listRef} onScroll={medirRolagem} className="h-full overflow-y-auto bg-background p-3 [scrollbar-gutter:stable_both-edges]">
        <div className="mx-auto w-full max-w-3xl space-y-3">
        {!enabled && <StatePanel kind="warning" message="O analista está em manutenção." />}
        {enabled && conversationId && messages.isLoading && <StateSkeleton variant="widget" rows={3} />}
        {enabled && conversationId && messages.isError && <StatePanel kind="error" message="Não consegui carregar esta conversa." action={<Button type="button" variant="outline" size="sm" onClick={() => messages.refetch()}>Tentar de novo</Button>} />}
        {enabled && conversation && conversation.status !== "active" && (
          <InlineNotice tone="warning" action={<Button type="button" variant="outline" size="sm" onClick={() => selectConversation(null)}>Nova conversa</Button>}>
            Um pack desta conversa não está mais acessível para você. O histórico continua legível.
          </InlineNotice>
        )}
        {enabled && conversation && (packsDrifted || periodDrifted) && (
          <InlineNotice tone="info" action={<Button type="button" variant="outline" size="sm" onClick={() => selectConversation(null)}>Nova conversa</Button>}>
            {packsDrifted && periodDrifted
              ? `Você mudou os packs e o período no topo; esta conversa continua em ${setupIds.length} ${setupIds.length === 1 ? "pack" : "packs"}, ${formatPeriodShort(conversation.focus_date_start, conversation.focus_date_stop)}.`
              : packsDrifted
                ? `Você mudou os packs no topo; esta conversa continua com ${setupIds.map(packNameOf).join(", ")}.`
                : `Você mudou o período no topo; esta conversa continua em ${formatPeriodShort(conversation.focus_date_start, conversation.focus_date_stop)}.`}
          </InlineNotice>
        )}
        {messages.data?.messages.map((m) => (
          <ChatMessageItem key={m.id} message={m} onRetry={onRetry} modelLabelOf={modelLabelOf} />
        ))}
        {optimisticMessages.map((m) => (
          <ChatMessageItem key={m.id} message={m} />
        ))}
        {lastError && (
          <InlineNotice
            tone={lastError.code === "chat_quota" || lastError.code === "chat_too_many_packs" ? "warning" : "destructive"}
            action={
              lastError.code === "chat_busy" && lastError.conversation_id ? (
                <div className="flex gap-3">
                  <Button type="button" variant="outline" size="sm" onClick={() => selectConversation(lastError.conversation_id as string)}>
                    Ir para lá
                  </Button>
                  {lastError.message_id && (
                    <Button type="button" variant="outline" size="sm" onClick={() => cancel.mutate({ conversationId: lastError.conversation_id as string, messageId: lastError.message_id as string })}>
                      Parar aquela
                    </Button>
                  )}
                </div>
              ) : undefined
            }
          >
            {lastError.code === "chat_busy"
              ? `Ainda estou respondendo em ${busyConversationTitle ?? "outra conversa"}.`
              : lastError.code === "chat_quota"
                ? `Você usou as ${lastError.quota ?? quota?.quota ?? ""} perguntas de hoje. Volta à meia-noite.`
                : lastError.code === "chat_disabled"
                  ? "O analista está em manutenção."
                  : lastError.code === "chat_pack_conflict"
                    ? "Os packs selecionados compartilham anúncios no mesmo dia — o Manager também não deixa somar os dois. Ajuste a seleção no topo."
                    : lastError.code === "chat_pack_unavailable"
                      ? "Um dos packs selecionados não está acessível para você."
                      : lastError.detail}
          </InlineNotice>
        )}
        {enabled && quota && quota.used >= QUOTA_WARN_AT && quota.used < quota.quota && (
          <p className="text-center text-xs text-muted-foreground">
            {quota.used} de {quota.quota} perguntas de hoje usadas.
          </p>
        )}
        </div>
      </div>

      {/* Sombras de corte: dizem que ha conteudo alem da borda, e so aparecem quando
          ha. `from-background` e a cor da propria regiao — degrade de superficie sai
          do token, nunca de um passo da escala alpha. `pointer-events-none` para nao
          roubar o clique do que esta por baixo. */}
      <div
        aria-hidden
        className={cn(
          "pointer-events-none absolute inset-x-0 top-0 h-8 bg-gradient-to-b from-background to-transparent transition-opacity",
          noTopo && "opacity-0"
        )}
      />
      <div
        aria-hidden
        className={cn(
          "pointer-events-none absolute inset-x-0 bottom-0 h-10 bg-gradient-to-t from-background to-transparent transition-opacity",
          noFim && "opacity-0"
        )}
      />
      {!noFim && (
        <Button
          type="button"
          variant="outline"
          size="icon"
          onClick={() => irParaOFim()}
          className="absolute bottom-3 left-1/2 -translate-x-1/2 rounded-full shadow-elevation-overlay"
          aria-label="Ir para a última mensagem"
        >
          <IconArrowDown className="h-4 w-4" />
        </Button>
      )}
     </div>
      <ChatComposer
        disabled={!canSend}
        disabledReason={disabledReason}
        sending={send.isPending}
        onSend={onSend}
        prefill={prefill}
        onPrefillConsumed={() => setPrefill(null)}
        models={models}
        model={model}
        onModelChange={setModel}
        responding={!!pending || !!optimistic}
        onCancel={pending ? onCancel : undefined}
        cancelling={cancel.isPending}
      />
    </div>
  );

  const header = (
    <div className={cn("flex items-start gap-2", fullscreen ? "px-5 py-4" : "px-4 py-3")}>
      {/* Recolhida a lista, o botao de traze-la de volta fica ONDE ela estava — a
          esquerda do titulo. Do outro lado da tela, junto de fechar e reduzir, o
          mesmo botao ficava longe do que ele controla. */}
      {fullscreen && listCollapsed && (
        <Button type="button" variant="ghost" size="icon" className="flex-shrink-0" onClick={toggleListCollapsed} aria-label="Mostrar as conversas">
          <IconLayoutSidebarLeftExpand className="h-4 w-4" />
        </Button>
      )}
      <div className="min-w-0 flex-1">
        <SheetTitle className="truncate">{conversation?.title ?? (conversation ? "Conversa" : "Nova conversa")}</SheetTitle>
        <SheetDescription className="mt-1 truncate" title={setupSummary}>
          {setupSummary}
        </SheetDescription>
      </div>
      <div className="flex flex-shrink-0 items-center gap-3">
        {/* O que o analista enxerga/não faz mora AQUI, não no corpo: era texto fixo que
            parecia mensagem da conversa e que quem usa todo dia relê à toa. */}
        <Popover>
          <PopoverTrigger asChild>
            <Button type="button" variant="ghost" size="icon" aria-label="O que o analista faz">
              <IconInfoCircle className="h-4 w-4" />
            </Button>
          </PopoverTrigger>
          <PopoverContent align="end" className="w-80 space-y-2 text-xs">
            <p className="text-foreground">Pergunte sobre os dados dos packs selecionados no topo.</p>
            <ul className="space-y-1.5 text-muted-foreground">
              <li>
                <span className="text-foreground">O que ele enxerga:</span> métricas, campanhas, conjuntos, copy e transcrições dos packs selecionados, no período da conversa (e todo o histórico dos packs, se você pedir).
              </li>
              <li>
                <span className="text-foreground">O que ele não faz:</span> não vê imagens nem vídeos, e não altera nada na Meta — só analisa e sugere.
              </li>
              <li>
                <span className="text-foreground">Tempo:</span> respostas levam cerca de 1 minuto. Você pode fechar e voltar.
              </li>
            </ul>
          </PopoverContent>
        </Popover>
        {!fullscreen && (
          <Button type="button" variant="ghost" size="icon" className={cn(view === "list" && "state-pressed text-white hover:bg-primary hover:text-white")} onClick={view === "list" ? () => selectConversation(conversationId) : showList} aria-label={view === "list" ? "Voltar à conversa" : "Conversas"} aria-pressed={view === "list"}>
            <IconList className="h-4 w-4" />
          </Button>
        )}
        <Button type="button" variant="ghost" size="icon" onClick={toggleFullscreen} aria-label={fullscreen ? "Reduzir" : "Expandir"}>
          {fullscreen ? <IconMinimize className="h-4 w-4" /> : <IconMaximize className="h-4 w-4" />}
        </Button>
        <Button type="button" variant="ghost" size="icon" onClick={() => setOpen(false)} aria-label="Fechar">
          <IconX className="h-4 w-4" />
        </Button>
      </div>
    </div>
  );

  const list = (
    <ChatConversationList
      conversations={conversations.data?.conversations}
      loading={conversations.isLoading}
      activeId={conversationId}
      busyConversationId={busy?.conversation_id ?? null}
      onSelect={(id) => selectConversation(id)}
      onCollapse={fullscreen ? toggleListCollapsed : undefined}
    />
  );

  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <SheetContent side={fullscreen ? "full" : "right"} className={cn("hidden md:flex", fullscreen && "sm:max-w-none")} onOpenAutoFocus={(e) => e.preventDefault()}>
        {fullscreen ? (
          <div className="flex min-h-0 flex-1">
            {/* A lista e o UNICO plano no nivel do painel; a coluna do chat desce para
                o fundo das mensagens. `bg-card` explicito para nao depender de herdar
                do Sheet. */}
            {!listCollapsed && <aside className="hidden w-72 flex-shrink-0 flex-col border-r border-border bg-card md:flex">{list}</aside>}
            <div className="flex min-h-0 flex-1 flex-col bg-background">
              {header}
              {body}
            </div>
          </div>
        ) : (
          // Mesmo nivel do modo tela cheia: o cabecalho acompanha o fundo das
          // mensagens, e so o painel (a barra do campo) fica um nivel acima.
          <div className="flex min-h-0 flex-1 flex-col bg-background">
            {header}
            {view === "list" ? list : body}
          </div>
        )}
      </SheetContent>
    </Sheet>
  );
}
