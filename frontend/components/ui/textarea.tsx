import * as React from "react";

import { cn } from "@/lib/utils/cn";

export type TextareaProps = React.TextareaHTMLAttributes<HTMLTextAreaElement>;

/**
 * Textarea do design system — o mesmo campo do `Input` (borda no nivel 3, hover no 4,
 * foco desenhado POR DENTRO na propria borda). Altura colapsa para o conteudo
 * (`h-auto`, permitido pelo contrato de controles): quem chama controla `rows`, nunca `h-*`.
 */
const Textarea = React.forwardRef<HTMLTextAreaElement, TextareaProps>(({ className, ...props }, ref) => (
  <textarea
    ref={ref}
    className={cn(
      "flex h-auto w-full resize-none rounded-md border border-surface-3 bg-input px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground hover:border-border focus-visible:outline-none focus-visible:border-primary disabled:cursor-not-allowed disabled:opacity-50",
      className
    )}
    {...props}
  />
));
Textarea.displayName = "Textarea";

export { Textarea };
