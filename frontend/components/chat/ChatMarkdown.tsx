"use client";

import { memo, type ReactNode } from "react";
import Link from "next/link";
import type { Route } from "next";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

import { isAllowedHref } from "@/lib/chat/format";
import { cn } from "@/lib/utils/cn";

/**
 * Renderer de markdown do Chat Analista — o único do frontend (design 6.6).
 *
 * Allowlist, não blocklist: só os elementos abaixo viram DOM; o resto é
 * desembrulhado em texto (`unwrapDisallowed`). HTML cru nunca entra
 * (`skipHtml`). Imagem não existe. Link só relativo do próprio Hookify
 * (`isAllowedHref`); qualquer outro vira texto puro — um copy malicioso num pack
 * compartilhado não ganha um canal de saída por URL.
 */
const ALLOWED_ELEMENTS = ["p", "strong", "em", "del", "br", "hr", "ul", "ol", "li", "blockquote", "code", "pre", "h1", "h2", "h3", "h4", "table", "thead", "tbody", "tr", "th", "td", "a"];

function SafeLink({ href, children }: { href?: string; children?: ReactNode }) {
  if (!isAllowedHref(href)) {
    return <span className="text-muted-foreground">{children}</span>;
  }
  // Outra aba: a conversa fica onde está, e o Manager abre com os filtros do link.
  return (
    <Link href={href as Route} target="_blank" rel="noopener noreferrer" className="font-medium text-primary underline underline-offset-2 hover:opacity-80">
      {children}
    </Link>
  );
}

const components: Components = {
  a: ({ href, children }) => <SafeLink href={href}>{children}</SafeLink>,
  p: ({ children }) => <p className="my-2 leading-relaxed first:mt-0 last:mb-0">{children}</p>,
  h1: ({ children }) => <h3 className="mb-2 mt-3 text-base font-semibold text-foreground first:mt-0">{children}</h3>,
  h2: ({ children }) => <h3 className="mb-2 mt-3 text-base font-semibold text-foreground first:mt-0">{children}</h3>,
  h3: ({ children }) => <h4 className="mb-1.5 mt-3 text-sm font-semibold text-foreground first:mt-0">{children}</h4>,
  h4: ({ children }) => <h4 className="mb-1.5 mt-2 text-sm font-semibold text-foreground first:mt-0">{children}</h4>,
  ul: ({ children }) => <ul className="my-2 list-disc space-y-1 pl-5">{children}</ul>,
  ol: ({ children }) => <ol className="my-2 list-decimal space-y-1 pl-5">{children}</ol>,
  li: ({ children }) => <li className="leading-relaxed">{children}</li>,
  strong: ({ children }) => <strong className="font-semibold text-foreground">{children}</strong>,
  blockquote: ({ children }) => <blockquote className="my-2 border-l-2 border-border pl-3 text-muted-foreground">{children}</blockquote>,
  hr: () => <hr className="my-3 border-border" />,
  code: ({ className, children }) => {
    const isBlock = typeof className === "string" && className.includes("language-");
    return isBlock ? (
      <code className="block whitespace-pre text-xs">{children}</code>
    ) : (
      <code className="rounded-sm bg-surface-2 px-1 py-0.5 text-xs">{children}</code>
    );
  },
  pre: ({ children }) => <pre className="my-2 overflow-x-auto rounded-md border border-border bg-background p-3 text-xs">{children}</pre>,
  table: ({ children }) => (
    <div className="my-2 overflow-x-auto rounded-md border border-border bg-background">
      <table className="w-full border-collapse text-xs tabular-nums">{children}</table>
    </div>
  ),
  thead: ({ children }) => <thead className="text-foreground">{children}</thead>,
  // A borda some na ULTIMA LINHA (tbody), nao na ultima celula: `last:` no td tirava o
  // filete da coluna da direita em todas as linhas.
  tbody: ({ children }) => <tbody className="[&>tr:last-child>td]:border-b-0">{children}</tbody>,
  th: ({ children, style }) => <th style={style} className="border-b border-border px-2 py-1.5 text-left font-semibold">{children}</th>,
  td: ({ children, style }) => <td style={style} className="border-b border-border px-2 py-1.5 align-top">{children}</td>,
};

export const ChatMarkdown = memo(function ChatMarkdown({ content, className }: { content: string; className?: string }) {
  return (
    <div className={cn("text-sm text-foreground", className)}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} allowedElements={ALLOWED_ELEMENTS} unwrapDisallowed skipHtml components={components}>
        {content}
      </ReactMarkdown>
    </div>
  );
});
