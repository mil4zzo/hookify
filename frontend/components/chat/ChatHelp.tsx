"use client";

import { IconArrowLeft } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { useSettingsModalStore } from "@/lib/store/settingsModal";

/** O que o analista sabe fazer, com perguntas prontas. Cada grupo é uma ferramenta do backend. */
const SECTIONS: { title: string; what: string; examples: string[] }[] = [
  {
    title: "Rankings e listas",
    what: "Ordena e filtra anúncios, conjuntos ou campanhas por qualquer métrica, com miniatura e botão para abrir a mesma lista no Manager.",
    examples: [
      "Quais os 10 anúncios com menor CPMQL no período?",
      "Mostre em barras o CTR dos 8 anúncios que mais gastaram.",
      "Quais anúncios gastaram mais de 300 sem nenhum MQL?",
    ],
  },
  {
    title: "Ficha e comparação",
    what: "Abre a ficha de um anúncio ou põe até 3 lado a lado, marcando o melhor em cada métrica.",
    examples: ["Compare lado a lado os 3 anúncios com melhor hook.", "Mostre a ficha do anúncio que mais gastou."],
  },
  {
    title: "Vídeo, retenção e transcrição",
    what: "Toca o vídeo com a curva de retenção ao lado ou com a transcrição sincronizada (clique numa frase para ir até ela).",
    examples: ["Mostre o vídeo com melhor hook e a curva de retenção.", "Mostre a transcrição do vídeo que mais converteu."],
  },
  {
    title: "Evolução no tempo",
    what: "Gráfico por dia de até 3 métricas, com o total do período e a variação contra o período anterior.",
    examples: ["Como o CPR evoluiu dia a dia no período?", "Gasto, CPMQL e CTR por dia comparados ao período anterior."],
  },
  {
    title: "Economia do lead",
    what: "CPL máximo, CPL real e margem por anúncio, a partir da economia cadastrada no pack.",
    examples: ["Quais anúncios estão abaixo da meta de margem?", "Qual a margem média dos anúncios ativos?"],
  },
  {
    title: "Análise livre",
    what: "Cruza métricas, copy e transcrições para explicar o que mudou e sugerir o que testar.",
    examples: ["Por que o CPMQL piorou nos últimos dias?", "O que as copies dos 5 anúncios que mais convertem têm em comum?"],
  },
];

const GOOD_TO_KNOW: [string, string][] = [
  ["O que ele enxerga", "os packs selecionados no topo, no período e no evento da conversa (e todo o histórico dos packs, se você pedir)."],
  ["Números", "os quadros mostram o número que veio do banco, o mesmo do Manager; o modelo não redigita."],
  ["O que ele não faz", "não altera nada na Meta e não olha a imagem ou o vídeo em si: analisa métricas, copy e transcrição."],
  ["Tempo", "uma resposta leva cerca de 1 minuto. Você pode fechar e voltar."],
];

/**
 * Ajuda do chat: aparece no lugar da conversa vazia e pelo ⓘ do cabeçalho. Clicar num
 * exemplo põe a pergunta no campo (não envia: dá para ajustar antes e não gasta cota).
 */
export function ChatHelp({ onPick, onBack }: { onPick: (text: string) => void; onBack?: () => void }) {
  const openSettings = useSettingsModalStore((s) => s.openSettings);
  return (
    <div className="space-y-4">
      {onBack && (
        <Button type="button" variant="ghost" size="sm" onClick={onBack}>
          <IconArrowLeft /> Voltar à conversa
        </Button>
      )}
      <div className="space-y-1">
        <h2 className="text-sm font-semibold text-foreground">O que o analista faz</h2>
        <p className="text-xs text-muted-foreground">Pergunte em português, do seu jeito. Clique num exemplo para colocá-lo no campo.</p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        {SECTIONS.map((s) => (
          <section key={s.title} className="flex flex-col gap-2 rounded-lg border border-border bg-card p-3">
            <div className="space-y-0.5">
              <h3 className="text-xs font-semibold text-foreground">{s.title}</h3>
              <p className="text-xs text-muted-foreground">{s.what}</p>
            </div>
            <ul className="flex flex-col gap-1">
              {s.examples.map((q) => (
                <li key={q}>
                  <button type="button" onClick={() => onPick(q)} className="focus-inset w-full rounded-md bg-surface-2 px-2 py-1.5 text-left text-xs text-foreground hover:bg-surface-3">
                    {q}
                  </button>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
      <ul className="space-y-1.5 text-xs text-muted-foreground">
        {GOOD_TO_KNOW.map(([k, v]) => (
          <li key={k}>
            <span className="text-foreground">{k}:</span> {v}
          </li>
        ))}
        <li>
          <span className="text-foreground">No seu Claude ou Cursor:</span> as mesmas ferramentas, pelo MCP.{" "}
          <button type="button" className="focus-inset rounded-sm text-primary underline-offset-4 hover:underline" onClick={() => openSettings("mcp")}>
            Ver como conectar
          </button>
        </li>
      </ul>
    </div>
  );
}
