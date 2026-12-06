"use client";

import { useState } from "react";
import { IconCopy, IconTrash } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { StatePanel, StateSkeleton } from "@/components/common/States";
import { api } from "@/lib/api/endpoints";
import { env } from "@/lib/config/env";
import { formatLocaleDate } from "@/lib/i18n/locale";
import { showError, showSuccess } from "@/lib/utils/toast";

const KEY = ["mcp", "tokens"] as const;
const MCP_URL = `${env.API_BASE_URL.replace(/\/$/, "")}/mcp`;

function copy(text: string, what: string) {
  navigator.clipboard.writeText(text).then(
    () => showSuccess(`${what} copiado.`),
    () => showError("Não consegui copiar. Selecione o texto e copie à mão."),
  );
}

function CodeBlock({ text, label }: { text: string; label: string }) {
  return (
    <div className="flex items-start gap-2 rounded-md border border-border bg-background p-2">
      <pre className="min-w-0 flex-1 whitespace-pre-wrap break-all font-mono text-xs text-foreground">{text}</pre>
      <Button type="button" variant="ghost" size="icon" onClick={() => copy(text, label)} aria-label={`Copiar ${label}`}>
        <IconCopy />
      </Button>
    </div>
  );
}

const EXAMPLES = [
  "Pelo Hookify, quais os 10 anúncios com menor CPMQL nos últimos 7 dias?",
  "Pelo Hookify, compare o CPR desta semana com a anterior e me diga o que mudou.",
  "Pelo Hookify, o que as copies dos anúncios que mais convertem têm em comum? Sugira 3 novas.",
];

/**
 * Aba "Conectar ao Claude" das Configurações: gera o token pessoal do MCP e mostra como
 * colá-lo no claude.ai, no Claude Code e no Cursor. O token aparece uma vez só (o banco
 * guarda o hash).
 */
export function McpConnectSettings() {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: KEY, queryFn: () => api.mcp.listTokens() });
  const [name, setName] = useState("");
  const [created, setCreated] = useState<string | null>(null);

  const create = useMutation({
    mutationFn: (n: string) => api.mcp.createToken(n),
    onSuccess: (res) => {
      setCreated(res.token);
      setName("");
      qc.invalidateQueries({ queryKey: KEY });
    },
    onError: (err) => showError(err),
  });
  const revoke = useMutation({
    mutationFn: (id: string) => api.mcp.revokeToken(id),
    onSuccess: () => {
      showSuccess("Token revogado. O conector que usava este token para de funcionar.");
      qc.invalidateQueries({ queryKey: KEY });
    },
    onError: (err) => showError(err),
  });

  const token = created ?? "SEU_TOKEN";
  const header = `Authorization: Bearer ${token}`;

  return (
    <div className="space-y-6">
      <div>
        <h3 className="mb-2 text-lg font-semibold text-foreground">Conectar ao Claude</h3>
        <p className="text-sm text-muted-foreground">
          Use os dados do Hookify direto no seu Claude ou Cursor (MCP). As respostas usam as mesmas ferramentas e os mesmos números do chat do Hookify; a IA roda no seu plano do Claude.
        </p>
      </div>

      <section className="space-y-2">
        <h4 className="text-sm font-semibold text-foreground">1. Gere um token</h4>
        <form
          className="flex gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (name.trim()) create.mutate(name.trim());
          }}
        >
          <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={60} placeholder="Nome (ex.: Claude do notebook)" aria-label="Nome do token" />
          <Button type="submit" size="sm" disabled={!name.trim() || create.isPending}>
            Gerar token
          </Button>
        </form>
        {created && (
          <div className="space-y-1">
            <CodeBlock text={created} label="Token" />
            <p className="text-xs text-warning">Copie agora: ele não aparece de novo. Quem tem o token lê os dados dos seus packs.</p>
          </div>
        )}
      </section>

      <section className="space-y-3">
        <h4 className="text-sm font-semibold text-foreground">2. Cole no seu app</h4>
        <div className="space-y-1">
          <p className="text-xs text-foreground">
            <span className="font-medium">claude.ai e Claude Desktop:</span> Configurações › Conectores › Adicionar conector personalizado. Cole a URL abaixo e, em cabeçalhos da requisição, adicione o cabeçalho de autorização.
          </p>
          <CodeBlock text={MCP_URL} label="URL" />
          <CodeBlock text={header} label="Cabeçalho" />
        </div>
        <div className="space-y-1">
          <p className="text-xs text-foreground">
            <span className="font-medium">Claude Code:</span> rode no terminal.
          </p>
          <CodeBlock text={`claude mcp add --transport http hookify ${MCP_URL} --header "${header}"`} label="Comando" />
        </div>
        <div className="space-y-1">
          <p className="text-xs text-foreground">
            <span className="font-medium">Cursor:</span> em Settings › MCP › Add, cole no mcp.json.
          </p>
          <CodeBlock text={JSON.stringify({ mcpServers: { hookify: { url: MCP_URL, headers: { Authorization: `Bearer ${token}` } } } }, null, 2)} label="Configuração" />
        </div>
      </section>

      <section className="space-y-2">
        <h4 className="text-sm font-semibold text-foreground">3. Pergunte</h4>
        <ul className="space-y-1 text-xs text-muted-foreground">
          {EXAMPLES.map((q) => (
            <li key={q}>“{q}”</li>
          ))}
        </ul>
        <p className="text-xs text-muted-foreground">O Claude lista seus packs, pergunta quais usar e busca os números no Hookify. Ele não altera nada na Meta.</p>
      </section>

      <section className="space-y-2">
        <h4 className="text-sm font-semibold text-foreground">Seus tokens</h4>
        {list.isLoading ? (
          <StateSkeleton variant="widget" rows={2} />
        ) : list.isError ? (
          <StatePanel kind="error" message="Não consegui carregar seus tokens." action={<Button type="button" variant="outline" size="sm" onClick={() => list.refetch()}>Tentar de novo</Button>} />
        ) : !list.data?.tokens.length ? (
          <StatePanel kind="empty" message="Nenhum token ainda." />
        ) : (
          <>
            <ul className="divide-y divide-border rounded-md border border-border">
              {list.data.tokens.map((t) => (
                <li key={t.id} className="flex items-center gap-3 px-3 py-2">
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-xs font-medium text-foreground">{t.name}</p>
                    <p className="text-xs text-muted-foreground">
                      <span className="font-mono">{t.prefix}…</span> · criado em {formatLocaleDate(t.created_at, { dateStyle: "short" })} ·{" "}
                      {t.last_used_at ? `usado em ${formatLocaleDate(t.last_used_at, { dateStyle: "short" })}` : "nunca usado"}
                    </p>
                  </div>
                  <Button type="button" variant="destructiveOutline" size="sm" disabled={revoke.isPending} onClick={() => revoke.mutate(t.id)}>
                    <IconTrash /> Revogar
                  </Button>
                </li>
              ))}
            </ul>
            <p className="text-xs text-muted-foreground">
              Hoje: {list.data.calls_today} de {list.data.daily_quota} consultas ao Hookify.
            </p>
          </>
        )}
      </section>
    </div>
  );
}
