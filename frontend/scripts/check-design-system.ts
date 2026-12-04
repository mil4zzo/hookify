import { existsSync, readdirSync, readFileSync, statSync } from "fs";
import { extname, join, relative, sep } from "path";

type RegexRule = {
  id: string;
  description: string;
  pattern: RegExp;
};

type Finding = {
  file: string;
  line: number;
  ruleId: string;
  description: string;
  text: string;
};

type RuleAllowlistEntry = {
  pattern: RegExp;
  rules?: string[];
  reason: string;
};

const ROOT = process.cwd();
const SCAN_DIRS = ["app", "components", "lib"];
const EXTENSIONS = new Set([".ts", ".tsx", ".css"]);

const REGEX_RULES: RegexRule[] = [
  {
    id: "hardcoded-tailwind-color",
    description: "Use semantic design tokens instead of raw Tailwind color families.",
    pattern: /\b(?:bg|text|border|from|via|to|ring|shadow)-(?:red|yellow|gray|zinc|slate|stone|neutral|white|black|emerald|blue|purple|pink|amber|orange|green|teal|cyan|sky|indigo|violet|fuchsia|rose|lime)-[A-Za-z0-9/.[\]-]+/,
  },
  {
    id: "large-radius",
    description: "Use rounded-sm, rounded-md, or rounded-lg unless this is an approved exception.",
    pattern: /\brounded-(?:xl|2xl|3xl)|\brounded-\[[^\]]+\]/,
  },
  {
    id: "raw-color",
    description: "Use theme tokens instead of raw hex/rgb/rgba values.",
    pattern: /#[0-9a-fA-F]{3,8}|\brgba?\(/,
  },
  {
    id: "emoji-icon",
    description: "Use an icon component or tokenized visual mark instead of emoji glyphs.",
    pattern: /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]|Ã°Å¸/u,
  },
  {
    id: "bare-rounded",
    description: "`rounded` sem sufixo e o mesmo 0,25rem de `rounded-sm` com outro nome. Use a escala: rounded-sm (pastilha, item de lista), rounded-md (controle), rounded-lg (cartao, painel, modal), rounded-full (pilula, avatar).",
    // So dentro de string (classe): aspa/crase antes, sem outra aspa no meio, e o mesmo
    // depois. Variavel chamada `rounded` fica de fora. Variante (`sm:rounded`) conta.
    pattern: /(?<=["'`](?:[^"'`\n]*[\s:])?)rounded(?=(?:\s[^"'`\n]*)?["'`])/,
  },
  {
    id: "outer-focus-ring",
    description: "Anel de foco desenhado FORA da caixa (focus:ring-2, ring-offset-N) e cortado por qualquer container com rolagem — havia 20 no app. Campo: foco e a propria borda (focus:border-primary). Botao e controle sem borda: classe `focus-inset` (outline 2px com deslocamento negativo).",
    // ring-0 e ring-offset-0 continuam valendo: servem para DESLIGAR anel herdado.
    pattern: /(?:focus|focus-visible):ring-(?:1|2|3|4|8)(?![\w-])|(?<![\w-])ring-offset-(?:[1-9]|background)(?![\w-])/,
  },
  {
    id: "arbitrary-font-size",
    description: "Use the type scale (text-2xs for 10px captions, text-xs and up) instead of arbitrary text-[Npx] sizes.",
    // Só px: tamanhos display em rem (títulos) e relativos em em (superscript) são deliberados.
    pattern: /\btext-\[\d+(?:\.\d+)?px\]/,
  },
  {
    id: "arbitrary-z-index",
    description: "App-layer stacking must use z-sticky/z-overlay/z-modal/z-dropdown/z-toast/z-tooltip. Arbitrary z-[N] >= 60 creates a parallel stacking system.",
    pattern: /\bz-\[(?:[6-9]\d|\d{3,})\]/,
  },
  {
    id: "structural-alpha-surface",
    description:
      "Superficie estrutural em repouso nao pode vir da escala alpha (-10..-90): ela mistura com --background, entao afunda no tema escuro e eleva no claro. Use a escada: bg-background / bg-muted / bg-card / bg-surface-2 / bg-surface-3.",
    // Passos exatos da escala (tailwind.config `alphaSteps`) — sem isso, `bg-surface-2`
    // e `bg-surface-3`, que sao os tokens CERTOS da escada, virariam falso positivo.
    // `bg-background-N` fica de fora de proposito: ali o mix e com a propria cor, o
    // que e alpha de verdade (overlay de modal).
    // Variante de estado (`hover:`, `data-[x]:`) tambem fica de fora: e receita de
    // estado, assunto do token `accent`, nao de superficie.
    pattern:
      // Paradas de gradiente (from-/via-/to-) tambem: `from-muted-50 to-muted-20` e a
      // mesma mistura com a pagina, so que em degrade.
      /(?<![\w:[\]-])(?:bg|from|via|to)-(?:card|popover|surface|input|muted|secondary|accent)-(?:10|20|30|40|50|60|70|80|90)(?![\w-])/,
  },
  {
    id: "alpha-step-out-of-scale",
    description:
      "Passo fora da escala alpha (10, 20 ... 90), ou token sem escala (card, popover, border e todo *-foreground): a classe nao gera CSS e o estilo some em silencio. Tinta: use a decada mais proxima. Borda: border-border. Texto apagado: text-muted-foreground opacity-50. Sobre superficie colorida: white/N.",
    // Numero terminado em 0 e decada (permitido); qualquer outro — 5, 15, 45, 75 — nao
    // existe no tailwind.config. card/popover nao tem escala nenhuma. surface fica de fora
    // de proposito: `surface-2`/`surface-3` sao os degraus da escada, nao passos alpha.
    // Desde a F4, border e todo *-foreground nao tem escala nenhuma (tailwind.config).
    pattern: /(?<![\w-])(?:bg|text|border(?:-[trblxy])?|ring-offset|ring|from|via|to|outline|fill|stroke|divide|shadow|decoration|placeholder|caret)-(?:(?:accent|attention|background|destructive|info|input|muted|primary|ring|success|warning)-(?:[1-9]|[1-9][1-9])|(?:card|popover|border|[a-z]+-foreground|foreground)-\d{1,2})(?![\w\/-])/,
  },
  {
    id: "semantic-color-slash-opacity",
    description:
      "Barra de opacidade em cor do tema (bg-destructive/5) nao gera CSS no Tailwind 3: a cor e var(), sem <alpha-value>, e o compilador descarta a classe. Use o passo com hifen (bg-destructive-10). A barra so vale para a paleta padrao (bg-black/60).",
    // Provado com o CLI do Tailwind: bg-destructive/5, border-warning/40 e
    // text-muted-foreground/50 nao aparecem no CSS compilado. Havia 31 no app.
    pattern: /(?<![\w-])(?:bg|text|border(?:-[trblxy])?|ring-offset|ring|from|via|to|outline|fill|stroke|divide|shadow|decoration|placeholder|caret)-(?:accent-foreground|attention-foreground|card-foreground|destructive-foreground|info-foreground|input-foreground|muted-foreground|popover-foreground|primary-foreground|ring-foreground|success-foreground|warning-foreground|accent|attention|background|border|destructive|foreground|info|input|muted|primary|ring|success|warning|card|popover|surface(?:-[23])?|(?:primary|destructive|success)-(?:950|800|600|400|300|label))\/\d{1,3}(?![\w-])/,
  },
  {
    id: "tailwind-v4-syntax",
    description:
      "Sintaxe do Tailwind 4 — o projeto esta no 3.4 e a classe nao gera CSS. aria-invalid: -> aria-[invalid=true]:, has-focus: -> has-[:focus]:, **: -> [&_seletor]:, rounded-xs/outline-hidden/bg-linear-* nao existem. Acontece ao colar componente do registro atual do shadcn, que ja emite v4.",
    // shadow-xs fica com a regra raw-shadow, que ja o pega.
    pattern:
      /(?:^|[\s"'`:])(?:\*\*:|aria-invalid:|has-(?:focus|focus-visible|focus-within|checked|disabled|hover|active|invalid|visited):)|(?<![\w-])(?:rounded-xs|outline-hidden|field-sizing-(?:content|fixed)|bg-linear-to-[a-z]+)(?![\w-])/,
  },
  {
    id: "removed-theme-token",
    description:
      "Token removido na consolidacao (F1): text-text -> text-foreground, *-brand -> *-primary, bg-secondary -> bg-card, text-secondary-foreground -> text-card-foreground. A classe nao existe mais e nao gera CSS.",
    // As variants chamadas \"secondary\" (Button, Badge) continuam validas: a regra so
    // casa com prefixo de utilitario de cor (bg-, text-...), nunca com variant=\"secondary\".
    pattern:
      /(?<![\w-])(?:bg|text|border(?:-[trblxy])?|ring|ring-offset|from|via|to|outline|fill|stroke|divide|decoration|placeholder|caret)-(?:text|brand|secondary)(?:-(?:foreground|hover|label|\d{1,3}))?(?![\w-])/,
  },
  {
    id: "raw-shadow",
    description: "Use shadow-elevation-flat/raised/overlay instead of raw Tailwind shadows.",
    pattern: /\bshadow-(?:xs|sm|md|lg|xl|2xl)\b/,
  },
  {
    id: "ad-hoc-dashed-border",
    description:
      "Tracejado tem dois donos, e o tom da borda diz qual: estado vazio (StatePanel frame=\"dashed\", tracejado APAGADO) e area que recebe arrasto (borda padrao, primary durante o arrasto). Estado vazio feito a mao: use StatePanel. Area de soltar: marque a excecao na linha.",
    pattern: /(?<![\w-])border-dashed(?![\w-])/,
  },
  {
    id: "ad-hoc-scroll-fade",
    description:
      "Veu de corte e esconder barra de rolagem sao do <ScrollRegion> (components/common/ScrollRegion). Feito a mao, cada tela inventa o seu: degrade da cor errada sobre cartao, veu fixo que mente quando a lista e curta, e um ResizeObserver duplicado por arquivo.",
    pattern: /(?<![\w-])(?:scroll-faded|scrollbar-hidden|scroll-fade-[xy])(?![\w-])|\[scrollbar-width:none\]|\[&::-webkit-scrollbar\]:hidden|\[-ms-overflow-style:none\]/,
  },
  {
    id: "placeholder-frame-outside-state",
    description:
      "`.frame-placeholder` (tracejado apagado) e exclusivo do estado vazio e so o StatePanel aplica. Fora dele vira um segundo tom de borda sem papel. Use <StatePanel frame=\"dashed\" />.",
    pattern: /(?<![\w-])frame-placeholder(?![\w-])/,
  },
  {
    id: "raw-sonner-toast",
    description:
      "`toast` cru do sonner sai cinza (globals.css forca o fundo) e sem X de fechar. Use showSuccess/showError/showWarning/showInfo/showLoading de @/lib/utils/toast (aceitam id, description e durationMs).",
    pattern: /import\s*\{[^}]*\btoast\b[^}]*\}\s*from\s*["']sonner["']/,
  },
];

const COLOR_RULES = ["hardcoded-tailwind-color", "large-radius", "raw-color", "emoji-icon"];
const CONTROL_HEIGHT_RULE = "control-height-override";
const DIRECT_PRIMITIVE_RULE = "direct-primitive-import";
const DIRECT_SKELETON_RULE = "direct-skeleton-import";
const INLINE_NOTICE_RULE = "inline-notice-pattern";
const WORKSPACE_LOADING_RULE = "workspace-state-loading";

const RULE_ALLOWLIST: RuleAllowlistEntry[] = [
  { pattern: /^components\/icons\//, rules: COLOR_RULES, reason: "brand icons keep official colors" },
  { pattern: /^components\/upload\/CreativePreview\.tsx$/, rules: [...COLOR_RULES, DIRECT_SKELETON_RULE, "raw-shadow", "arbitrary-font-size"], reason: "platform previews simulate ad surfaces" },
  { pattern: /^lib\/utils\/topBadgeStyles\.ts$/, rules: COLOR_RULES, reason: "centralized gold/silver/bronze badge recipes" },
  { pattern: /^components\/common\/TopBadge\.tsx$/, rules: COLOR_RULES, reason: "centralized gold/silver/bronze badge rendering" },
  { pattern: /^components\/common\/AppDialog\.tsx$/, rules: COLOR_RULES, reason: "runtime overlay opacity escape hatch" },
  { pattern: /^components\/charts\//, rules: [...COLOR_RULES, DIRECT_SKELETON_RULE], reason: "chart components compare computed runtime colors and render chart-shaped loading" },
  { pattern: /^app\/(?:pv|waitlist)\/opengraph-image\.tsx$/, rules: COLOR_RULES, reason: "generated image fallback styling" },
  { pattern: /^app\/global-error\.tsx$/, rules: COLOR_RULES, reason: "framework-level fallback page before theme hydration" },
  { pattern: /^app\/design-system\/page\.tsx$/, reason: "design-system catalog demonstrates raw primitives and swatches" },

  { pattern: /^components\/ui\//, rules: [DIRECT_PRIMITIVE_RULE, DIRECT_SKELETON_RULE], reason: "low-level shadcn/Radix primitives" },
  { pattern: /^components\/common\/ScrollRegion\.tsx$/, rules: ["ad-hoc-scroll-fade"], reason: "the scroll region IS the convention it enforces" },
  { pattern: /^app\/globals\.css$/, rules: ["ad-hoc-scroll-fade"], reason: "the scroll fade classes are DEFINED here" },
  { pattern: /^app\/\(auth\)\//, rules: [CONTROL_HEIGHT_RULE], reason: "auth pages keep bespoke control heights outside the app shell" },
  { pattern: /^components\/waitlist\//, rules: [CONTROL_HEIGHT_RULE], reason: "public waitlist keeps marketing-scale controls" },
  { pattern: /^components\/common\/(?:AppDialog|StandardCard|ToggleSwitch|ConfirmDialog|AutoRefreshConfirmModal|BaseKanbanWidget)\.tsx$/, rules: [DIRECT_PRIMITIVE_RULE], reason: "shared component definitions and legacy wrappers" },
  { pattern: /^components\/charts\//, rules: [DIRECT_PRIMITIVE_RULE], reason: "compact chart controls may use raw primitives" },
  { pattern: /^app\/\(auth\)\//, rules: [DIRECT_PRIMITIVE_RULE], reason: "auth pages are outside authenticated app shell recipes" },
  { pattern: /^app\/(?:api-test|ui-demo|design-system|pv|waitlist|waitlist-v2)\//, rules: [DIRECT_PRIMITIVE_RULE, DIRECT_SKELETON_RULE, INLINE_NOTICE_RULE, "emoji-icon"], reason: "dev/demo/public surfaces" },
  { pattern: /^lib\/store\/activeJobs\.ts$/, rules: ["emoji-icon"], reason: "emoji markers in console diagnostics, not UI" },
  { pattern: /^components\/share\//, rules: ["emoji-icon"], reason: "public share viewer (/s) uses deliberate playful emoji in expiry states" },
  { pattern: /^components\/upload\/(?:SlotUploadZone|FileUploadZone|BundleUploadZone)\.tsx$/, rules: ["ad-hoc-dashed-border"], reason: "drop zones: o outro dono do tracejado (borda padrao, primary no arrasto)" },
  { pattern: /^app\/design-system\//, rules: ["ad-hoc-dashed-border"], reason: "vitrine do design system desenha amostras de densidade" },
  { pattern: /^lib\/utils\/toast\.tsx$/, rules: ["raw-sonner-toast"], reason: "os helpers de toast SAO o unico consumidor do sonner" },
  { pattern: /^(?:components\/common\/States\.tsx|app\/globals\.css)$/, rules: ["placeholder-frame-outside-state"], reason: "definicao e unico consumidor do tracejado apagado" },
  { pattern: /^components\/waitlist\/(?:WaitlistV2|CanvasRevealEffect)\.tsx$/, rules: [...COLOR_RULES, DIRECT_PRIMITIVE_RULE], reason: "cinematic public waitlist v2 keeps a raw black/white/accent palette" },

  // ── Backlog da escada de superficie ─────────────────────────────────────────
  // Cada tela migrada REMOVE a sua entrada — a allowlist e o rastreador da divida.
  // F5 (2026-09-17): backlog ZERADO — nenhuma tela usa mistura estrutural. A regra
  // vale para o app inteiro; nova entrada aqui precisa de justificativa, nao de prazo.

  // Exceções pontuais de skeleton agora vivem inline nos arquivos ("design-system-exception: direct-skeleton-import - ..."),
  // para não isentar o arquivo inteiro da regra. Só diretórios/superfícies inteiras permanecem aqui.
];

function toPosix(path: string): string {
  return path.split(sep).join("/");
}

function isRuleAllowed(file: string, ruleId: string): boolean {
  return RULE_ALLOWLIST.some((entry) => entry.pattern.test(file) && (!entry.rules || entry.rules.includes(ruleId)));
}

function hasLineException(lines: string[], line: number, ruleId: string): boolean {
  const candidates = [lines[line - 1], lines[line - 2]].filter(Boolean);
  return candidates.some((text) => {
    const match = text.match(/design-system-exception:\s*([a-z0-9-]+)\s+-\s*(\S.*)$/i);
    return !!match && match[1] === ruleId;
  });
}

function walk(dir: string, files: string[] = []): string[] {
  if (!existsSync(dir)) return files;

  for (const entry of readdirSync(dir)) {
    if (entry === "node_modules" || entry === ".next" || entry === "playwright-report") continue;

    const fullPath = join(dir, entry);
    const stat = statSync(fullPath);

    if (stat.isDirectory()) {
      walk(fullPath, files);
      continue;
    }

    if (EXTENSIONS.has(extname(entry))) {
      files.push(fullPath);
    }
  }

  return files;
}

function lineNumberForOffset(content: string, offset: number): number {
  return content.slice(0, offset).split(/\r?\n/).length;
}

function lineAt(lines: string[], line: number): string {
  return (lines[line - 1] || "").trim();
}

function findPageContainerVariantFindings(file: string, content: string, lines: string[]): Finding[] {
  if (isRuleAllowed(file, "page-container-explicit-variant")) return [];
  if (!file.startsWith("app/") && !file.startsWith("components/")) return [];

  const findings: Finding[] = [];
  const tagPattern = /<PageContainer\b[\s\S]*?>/g;
  let match: RegExpExecArray | null;

  while ((match = tagPattern.exec(content))) {
    const tag = match[0];
    if (/\bvariant\s*=/.test(tag)) continue;

    const line = lineNumberForOffset(content, match.index);
    if (lineAt(lines, line).startsWith("*")) continue;
    findings.push({
      file,
      line,
      ruleId: "page-container-explicit-variant",
      description: 'Authenticated pages should choose PageContainer variant="standard" or variant="analytics".',
      text: lineAt(lines, line),
    });
  }

  return findings;
}

function findDirectPrimitiveFindings(file: string, content: string, lines: string[]): Finding[] {
  if (isRuleAllowed(file, DIRECT_PRIMITIVE_RULE)) return [];

  const importPattern = /import\s+\{([^}]+)\}\s+from\s+["']([^"']+)["']/g;
  const findings: Finding[] = [];
  let match: RegExpExecArray | null;

  while ((match = importPattern.exec(content))) {
    const imports = match[1].split(",").map((part) => part.trim().split(/\s+as\s+/)[0]);
    const source = match[2];
    const directImports = imports.filter((name) => {
      if (source === "@/components/ui/card") return name === "Card";
      if (source === "@/components/ui/dialog") return name === "Dialog";
      if (source === "@/components/ui/switch") return name === "Switch";
      return false;
    });

    if (directImports.length === 0) continue;

    const line = lineNumberForOffset(content, match.index);
    findings.push({
      file,
      line,
      ruleId: "direct-primitive-import",
      description: "Prefer StandardCard, AppDialog, ToggleSwitch, or layout recipes before direct primitives.",
      text: lineAt(lines, line),
    });
  }

  return findings;
}

function findDirectSkeletonFindings(file: string, content: string, lines: string[]): Finding[] {
  if (isRuleAllowed(file, DIRECT_SKELETON_RULE)) return [];

  const importPattern = /import\s+\{([^}]+)\}\s+from\s+["']@\/components\/ui\/skeleton["']/g;
  const findings: Finding[] = [];
  let match: RegExpExecArray | null;

  while ((match = importPattern.exec(content))) {
    const imports = match[1].split(",").map((part) => part.trim().split(/\s+as\s+/)[0]);
    if (!imports.includes("Skeleton")) continue;

    const line = lineNumberForOffset(content, match.index);
    findings.push({
      file,
      line,
      ruleId: DIRECT_SKELETON_RULE,
      description: "Use StateSkeleton or a documented media/table/chart skeleton exception instead of importing Skeleton directly.",
      text: lineAt(lines, line),
    });
  }

  return findings;
}

function findInlineNoticeFindings(file: string, lines: string[]): Finding[] {
  if (isRuleAllowed(file, INLINE_NOTICE_RULE)) return [];

  const findings: Finding[] = [];
  lines.forEach((lineText, index) => {
    if (!/className=/.test(lineText)) return;
    if (/<\/?Button\b|<button\b|<span\b|hover:|cursor-|rounded-full/.test(lineText)) return;
    if (!/\bbg-(?:destructive|warning|attention|info)-/.test(lineText)) return;
    if (!/\bborder(?:-[btlrxy])?\b/.test(lineText)) return;
    if (!/\b(?:rounded|p[xy]?)-/.test(lineText)) return;
    if (/InlineNotice/.test(lineText)) return;

    const line = index + 1;
    findings.push({
      file,
      line,
      ruleId: INLINE_NOTICE_RULE,
      description: "Notice-like warning/info/error banners should use InlineNotice or a local design-system exception.",
      text: lineAt(lines, line),
    });
  });

  return findings;
}

function findIconOnlyButtonFindings(file: string, content: string, lines: string[]): Finding[] {
  if (isRuleAllowed(file, "icon-button-accessible-label")) return [];
  const findings: Finding[] = [];
  lines.forEach((lineText, index) => {
    if (!/<Button\b/.test(lineText) || !/size=["']icon["']/.test(lineText)) return;
    if (/\baria-label\s*=|\btitle\s*=/.test(lineText)) return;

    const line = index + 1;
    findings.push({
      file,
      line,
      ruleId: "icon-button-accessible-label",
      description: 'Icon-only buttons need aria-label or title.',
      text: lineAt(lines, line),
    });
  });

  return findings;
}

function findWorkspaceLoadingFindings(file: string, lines: string[]): Finding[] {
  if (isRuleAllowed(file, WORKSPACE_LOADING_RULE)) return [];

  const findings: Finding[] = [];
  lines.forEach((lineText, index) => {
    if (!/<WorkspaceState\b/.test(lineText) || !/\bkind=["']loading["']/.test(lineText)) return;

    const line = index + 1;
    findings.push({
      file,
      line,
      ruleId: WORKSPACE_LOADING_RULE,
      description: "Page/workspace loading should render a structural StateSkeleton, not WorkspaceState kind=\"loading\".",
      text: lineAt(lines, line),
    });
  });

  return findings;
}

// Controles com altura tokenizada via variant `size` (contrato de controles do visual-standard).
const CONTROL_COMPONENTS = ["Button", "Input", "SelectTrigger", "FilterSelectButton", "SearchInputWithClear"];
const CONTROL_TAG_PATTERN = new RegExp(`<(${CONTROL_COMPONENTS.join("|")})\\b`);
// Altura core (h-8, h-9, h-[42px]...) sem prefixo de variant (sm:h-11) nem min-h/max-h; h-auto e h-full são permitidos.
const CORE_HEIGHT_PATTERN = /(?<![\w:-])!?h-(?:\d+(?:\.\d+)?|\[)/;
const CONTROL_HEIGHT_DESCRIPTION = 'Control height must come from the size variant (size="sm" | "default"), not h-* classes. See "Contrato de controles" in authenticated-app-visual-standard.md.';

function findControlHeightOverrideFindings(file: string, lines: string[]): Finding[] {
  if (isRuleAllowed(file, CONTROL_HEIGHT_RULE)) return [];

  const findings: Finding[] = [];
  const flagged = new Set<number>();

  const flag = (index: number) => {
    if (flagged.has(index)) return;
    flagged.add(index);
    findings.push({
      file,
      line: index + 1,
      ruleId: CONTROL_HEIGHT_RULE,
      description: CONTROL_HEIGHT_DESCRIPTION,
      text: lineAt(lines, index + 1),
    });
  };

  lines.forEach((lineText, index) => {
    // Caso 1: tag e className na mesma linha — altura core dentro da primeira string do className.
    // Aceita className="...", className={"..."} e className={cn("...")} — cn() é o padrão do projeto.
    const inlinePattern = new RegExp(`<(?:${CONTROL_COMPONENTS.join("|")})\\b[^<>]*?(?:className|inputClassName)\\s*=\\s*\\{?\\s*(?:cn\\(\\s*)?["'\`]([^"'\`]*)`);
    const inlineMatch = lineText.match(inlinePattern);
    if (inlineMatch && CORE_HEIGHT_PATTERN.test(inlineMatch[1])) {
      flag(index);
      return;
    }

    // Caso 2: className em linha própria dentro de uma tag multi-linha de controle.
    if (!/^\s*(?:className|inputClassName)\s*=/.test(lineText)) return;
    const attrValue = lineText.match(/["'`]([^"'`]*)/);
    if (!attrValue || !CORE_HEIGHT_PATTERN.test(attrValue[1])) return;

    for (let back = index - 1; back >= Math.max(0, index - 8); back--) {
      const prev = lines[back];
      if (CONTROL_TAG_PATTERN.test(prev) && !prev.includes(">")) {
        flag(index);
        return;
      }
      // Qualquer outra abertura/fechamento de tag encerra a busca (não é o className do controle).
      if (prev.includes("<") || prev.includes(">")) return;
    }
  });

  return findings;
}

function findInvalidExceptionFindings(file: string, lines: string[]): Finding[] {
  const findings: Finding[] = [];
  lines.forEach((lineText, index) => {
    if (!/design-system-exception:/.test(lineText)) return;
    if (/design-system-exception:\s*[a-z0-9-]+\s+-\s*\S/i.test(lineText)) return;

    findings.push({
      file,
      line: index + 1,
      ruleId: "invalid-design-system-exception",
      description: 'Use "// design-system-exception: rule-id - reason" so exceptions stay local and auditable.',
      text: lineText.trim(),
    });
  });
  return findings;
}

function scanFile(filePath: string): Finding[] {
  const file = toPosix(relative(ROOT, filePath));
  const content = readFileSync(filePath, "utf-8");
  const lines = content.split(/\r?\n/);
  const findings: Finding[] = [];

  lines.forEach((lineText, index) => {
    // Linha que e SO comentario e prosa, nao markup. Sem isto, documentar o que se
    // deixou de usar ("antes era bg-input-10") viraria violacao, e o checker
    // empurraria o codigo para comentarios piores.
    const isCommentOnly = /^\s*(?:\/\/|\*|\/\*)/.test(lineText);

    for (const rule of REGEX_RULES) {
      if (isCommentOnly) continue;
      if (isRuleAllowed(file, rule.id)) continue;
      rule.pattern.lastIndex = 0;
      if (rule.pattern.test(lineText)) {
        findings.push({
          file,
          line: index + 1,
          ruleId: rule.id,
          description: rule.description,
          text: lineText.trim(),
        });
      }
    }
  });

  findings.push(...findPageContainerVariantFindings(file, content, lines));
  findings.push(...findDirectPrimitiveFindings(file, content, lines));
  findings.push(...findDirectSkeletonFindings(file, content, lines));
  findings.push(...findInlineNoticeFindings(file, lines));
  findings.push(...findIconOnlyButtonFindings(file, content, lines));
  findings.push(...findWorkspaceLoadingFindings(file, lines));
  findings.push(...findControlHeightOverrideFindings(file, lines));
  findings.push(...findInvalidExceptionFindings(file, lines));

  return findings.filter((finding) => !isRuleAllowed(finding.file, finding.ruleId) && !hasLineException(lines, finding.line, finding.ruleId));
}

const findings = SCAN_DIRS.flatMap((dir) => walk(join(ROOT, dir))).flatMap(scanFile);

if (findings.length === 0) {
  console.log("Design-system check passed. No unapproved drift found.");
  process.exit(0);
}

console.error(`Design-system check found ${findings.length} issue(s):`);
for (const finding of findings) {
  console.error(`\n${finding.file}:${finding.line} [${finding.ruleId}] ${finding.description}`);
  console.error(`  ${finding.text}`);
}

console.error('\nUse preferred primitives/states, or add a local "// design-system-exception: rule-id - reason" comment for rare intentional exceptions.');
process.exit(1);
