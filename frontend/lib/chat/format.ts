/**
 * Helpers puros do Chat Analista (sem React): rótulos, períodos, estados vistos
 * pelo usuário (design 6.6, tabela de estados) e a política de links do
 * renderer de markdown. Testados em `__tests__/format.test.ts`.
 */
import type { ChatErrorDetail, ChatMessage } from '@/lib/api/schemas'
import { ChatErrorDetailSchema } from '@/lib/api/schemas'

// ── Rótulos ───────────────────────────────────────────────────────────────────

/** "conversion:Purchase" → "Purchase"; vazio → "sem evento". Espelha o topbar. */
export function formatActionTypeLabel(actionType: string | null | undefined): string {
  const raw = (actionType ?? '').trim()
  if (!raw) return 'sem evento'
  return raw.replace(/^(conversion|action):/, '')
}

const MONTHS_PT = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez']

function parseIsoDate(s: string | null | undefined): { y: number; m: number; d: number } | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s ?? '')
  if (!m) return null
  return { y: Number(m[1]), m: Number(m[2]), d: Number(m[3]) }
}

/**
 * "2026-11-01".."2026-11-30" → "1–30 nov"; meses diferentes → "12 ago – 30 nov";
 * anos diferentes → "12 ago 2025 – 30 nov 2026". Um lado só → "desde 12 ago".
 */
export function formatPeriodShort(start: string | null | undefined, end: string | null | undefined): string {
  const a = parseIsoDate(start)
  const b = parseIsoDate(end)
  if (!a && !b) return '—'
  if (a && !b) return `desde ${a.d} ${MONTHS_PT[a.m - 1]}`
  if (!a && b) return `até ${b.d} ${MONTHS_PT[b.m - 1]}`
  if (!a || !b) return '—'
  if (a.y === b.y && a.m === b.m) {
    return a.d === b.d ? `${a.d} ${MONTHS_PT[a.m - 1]}` : `${a.d}–${b.d} ${MONTHS_PT[a.m - 1]}`
  }
  if (a.y === b.y) return `${a.d} ${MONTHS_PT[a.m - 1]} – ${b.d} ${MONTHS_PT[b.m - 1]}`
  return `${a.d} ${MONTHS_PT[a.m - 1]} ${a.y} – ${b.d} ${MONTHS_PT[b.m - 1]} ${b.y}`
}

/** 42000 → "42 s"; 72000 → "1 min 12 s"; < 1 s → "<1 s". */
export function formatElapsed(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return '—'
  const s = Math.round(ms / 1000)
  if (s < 1) return '<1 s'
  if (s < 60) return `${s} s`
  const m = Math.floor(s / 60)
  const r = s % 60
  return r === 0 ? `${m} min` : `${m} min ${r} s`
}

/** 1234 → "1,2 s"; 250 → "250 ms" (tempo de uma consulta). */
export function formatQueryMs(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return '—'
  if (ms < 1000) return `${Math.round(ms)} ms`
  return `${(ms / 1000).toFixed(1).replace('.', ',')} s`
}

export function formatRows(n: number | null | undefined): string {
  if (n === null || n === undefined) return ''
  return n === 1 ? '1 linha' : `${n} linhas`
}

// ── Setup da conversa ─────────────────────────────────────────────────────────

export interface SetupSummaryInput {
  packNames: string[]
  actionType: string | null | undefined
  focusStart: string | null | undefined
  focusStop: string | null | undefined
  /** Início do histórico disponível (min date_start dos packs). */
  historyStart?: string | null
}

/**
 * "3 packs · Compra · 1–30 nov · histórico desde 12 ago"
 *
 * A última parte é o início do dado que existe (o `date_start` mais antigo dos packs),
 * e ela diz coisas OPOSTAS conforme caia antes ou depois do período em foco:
 * - antes: dá para pedir mais passado do que o período mostra → "histórico desde";
 * - depois: o período promete mais do que o pack tem → "dados só desde", porque ali é
 *   limite, não convite. Foi o caso de 22/09: foco de 22 ago a 21 set num pack que
 *   começa em 17 set, e a resposta veio sobre 17–21 set sem que a frase avisasse.
 */
export function formatSetupSummary(input: SetupSummaryInput): string {
  const n = input.packNames.length
  const packs = n === 0 ? 'nenhum pack' : n === 1 ? input.packNames[0] : `${n} packs`
  const parts = [packs, formatActionTypeLabel(input.actionType), formatPeriodShort(input.focusStart, input.focusStop)]
  const hist = parseIsoDate(input.historyStart)
  if (hist) {
    const limita = !!input.focusStart && !!input.historyStart && input.historyStart > input.focusStart
    parts.push(`${limita ? 'dados só desde' : 'histórico desde'} ${hist.d} ${MONTHS_PT[hist.m - 1]}`)
  }
  return parts.join(' · ')
}

/** Dois conjuntos de packs iguais (ordem não importa)? */
export function samePackSet(a: Iterable<string>, b: Iterable<string>): boolean {
  const sa = new Set(a)
  const sb = new Set(b)
  if (sa.size !== sb.size) return false
  for (const x of sa) if (!sb.has(x)) return false
  return true
}

// ── Estados vistos pelo usuário (design 6.6) ──────────────────────────────────

export type OutcomeTone = 'info' | 'warning' | 'destructive' | 'success'

export interface MessageOutcome {
  tone: OutcomeTone
  text: string
  hint?: string
  /** O usuário pode tentar de novo (reenvia a última pergunta). Conta na cota. */
  retry?: boolean
}

/** Banner de uma resposta que não é `complete`. `null` quando não há o que dizer. */
export function describeMessageOutcome(message: Pick<ChatMessage, 'role' | 'status' | 'failure_reason'>): MessageOutcome | null {
  if (message.role !== 'assistant') return null
  const reason = message.failure_reason ?? ''
  switch (message.status) {
    case 'partial':
      if (reason === 'max_tokens') {
        return { tone: 'warning', text: 'A resposta ficou longa demais e foi cortada.', hint: 'Pergunte algo mais específico.' }
      }
      if (reason === 'tool_failures') {
        return { tone: 'warning', text: 'As consultas falharam seguidas vezes — a resposta é parcial.', hint: 'Reformule a pergunta ou peça menos de uma vez.' }
      }
      return { tone: 'warning', text: 'Cheguei ao limite de consultas desta pergunta — a resposta é parcial.', hint: 'Pergunte algo mais específico.' }
    case 'failed':
      if (reason === 'timeout') {
        return { tone: 'destructive', text: 'Demorou demais.', hint: 'Tente uma pergunta mais específica (esta contou na cota).', retry: true }
      }
      if (reason === 'pack_unavailable') {
        return { tone: 'destructive', text: 'Um pack desta conversa não está mais acessível para você.', hint: 'Abra uma conversa nova com os packs atuais.' }
      }
      if (reason === 'input_budget') {
        return { tone: 'destructive', text: 'A pergunta exigiu mais dados do que cabe numa resposta.', hint: 'Pergunte algo mais específico (esta contou na cota).' }
      }
      return { tone: 'destructive', text: 'Não consegui responder agora.', hint: 'Tentar de novo conta na cota.', retry: true }
    case 'cancelled':
      return { tone: 'info', text: 'Parado por você.' }
    default:
      return null
  }
}

/** "3 consultas · 42 s" para a linha colapsada do progresso. */
/**
 * A linha que abre o detalhe da resposta: "Pensou por 43 s · 2 consultas".
 *
 * O modelo e o custo NAO entram aqui — ficam dentro do detalhe. O que o usuario quer
 * saber de relance e quanto a resposta demorou e em quantas consultas ela se apoia;
 * qual modelo respondeu so importa quando se esta comparando, e aí ele abre.
 */
export function summarizeProgress(message: Pick<ChatMessage, 'progress' | 'usage'>): string {
  const n = message.progress.length
  const ms = message.usage && typeof message.usage.duration_ms === 'number' ? (message.usage.duration_ms as number) : null
  const parts: string[] = []
  if (ms !== null) parts.push(`Pensou por ${formatElapsed(ms)}`)
  if (n > 0) parts.push(n === 1 ? '1 consulta' : `${n} consultas`)
  return parts.length ? parts.join(' · ') : 'sem consultas'
}

/** Custo estimado da resposta (`usage.cost_usd`), como "US$ 0,0035". */
export function formatCostUsd(message: Pick<ChatMessage, 'usage'>): string | null {
  const v = message.usage?.cost_usd
  if (typeof v !== 'number' || !Number.isFinite(v)) return null
  return `US$ ${v.toLocaleString('pt-BR', { minimumFractionDigits: 4, maximumFractionDigits: 4 })}`
}

/** Id do modelo que respondeu (gravado em `usage.model`), ou null. */
export function messageModelId(message: Pick<ChatMessage, 'usage'>): string | null {
  const m = message.usage?.model
  return typeof m === 'string' && m ? m : null
}

export function hasPendingMessage(messages: ReadonlyArray<Pick<ChatMessage, 'status'>>): boolean {
  return messages.some((m) => m.status === 'pending')
}

// ── Links do markdown ─────────────────────────────────────────────────────────

/**
 * Só links relativos do próprio Hookify (`/manager?drill=...`). Nada de host
 * externo, `//`, esquemas, nem data:. Um copy malicioso em pack compartilhado
 * não pode virar canal de exfiltração por URL (design 6.6).
 */
export function isAllowedHref(href: string | null | undefined): boolean {
  if (!href) return false
  const h = href.trim()
  if (!h.startsWith('/')) return false
  if (h.startsWith('//')) return false
  if (/[\\ -]/.test(h)) return false
  return true
}

// ── Erros das rotas ───────────────────────────────────────────────────────────

/** Extrai o `detail` estruturado das rotas do chat de um erro do Axios. */
export function parseChatError(err: unknown): ChatErrorDetail | null {
  const anyErr = err as { response?: { data?: { detail?: unknown } } } | null
  const detail = anyErr?.response?.data?.detail
  if (!detail || typeof detail !== 'object') return null
  const parsed = ChatErrorDetailSchema.safeParse(detail)
  return parsed.success ? parsed.data : null
}

export function httpStatusOf(err: unknown): number | undefined {
  const anyErr = err as { response?: { status?: number } } | null
  return anyErr?.response?.status
}
