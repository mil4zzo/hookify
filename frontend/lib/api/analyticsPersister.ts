/**
 * Persister das queries analíticas pesadas (ad-performance e série) — fase 2 do
 * plano de cache (documentation/plano-rollup-rankings.md).
 *
 * O PRINCÍPIO
 * -----------
 * O banco só é tocado quando o dado mudou. A fase 1 pôs o carimbo de frescor dos
 * packs (refresh + sync de planilha) na queryKey: dado novo = chave nova. Logo a
 * resposta de uma chave é imutável — pode viver em disco e ser servida em qualquer
 * recarga, aba ou dia, sem refetch. `staleTime: Infinity` nos hooks e
 * `refetchOnRestore: false` aqui fecham o circuito: restaurar do disco NÃO dispara
 * busca. Mudança que não passa pelo carimbo (status, orçamento, tag) precisa de
 * `markAnalyticsChanged` — ver abaixo.
 *
 * ISOLAMENTO POR USUÁRIO
 * ----------------------
 * A queryKey não carrega user_id, e tags são do ATOR (um pack compartilhado tem o
 * mesmo id para dois usuários). `buster` = user id: entrada de outro usuário é
 * descartada na leitura. E o logout apaga o store inteiro (session.ts).
 *
 * MUDANÇA QUE O CARIMBO NÃO VÊ
 * ----------------------------
 * Status (pausar/ativar aqui, ou no Gerenciador e trazido pelo sync de foco),
 * orçamento e tag mudam a resposta SEM mudar o carimbo. As invalidações e patches
 * em memória só alcançam as queries que estão em memória — e o gcTime é de 60 s.
 * A entrada em disco de um período visitado antes ficava com o retrato da hora em
 * que foi buscada e voltava intacta: "hoje" com 5 anúncios ativos, "hoje e ontem"
 * com 3, cada período congelado num momento diferente (a RPC é monótona no
 * período; quem não era é o cache).
 *
 * `markAnalyticsChanged()` grava o instante da mudança (localStorage: vale entre
 * abas e recargas). Na leitura, resposta BUSCADA antes dele é descartada e vira
 * busca nova. A hora que vale é a do pedido ao servidor (`fetched_at`, posto pelo
 * useAdPerformance), não a do `dataUpdatedAt`: um patch manual renova este último
 * sem renovar o resto da linha.
 *
 * TAMANHO
 * -------
 * Até ~9 MB por resposta do ad-performance em colunas (10 mil linhas; ver
 * `serializeAnalyticsQuery`); cada (período × packs × agrupamento ×
 * evento × frescor) é uma entrada. `persisterGc()` no primeiro uso da sessão
 * remove o que passou de `maxAge` ou é de outro usuário.
 */

import { experimental_createQueryPersister } from '@tanstack/query-persist-client-core'
import type { AsyncStorage, PersistedQuery } from '@tanstack/query-persist-client-core'
import type { Query, QueryKey } from '@tanstack/react-query'
import { queryPersistStorage } from '@/lib/storage/queryPersistStorage'
import { asRowPayload, columnsFromRows, isColumnarPayload } from '@/lib/api/managerColumns'

export const ANALYTICS_PERSIST_PREFIX = 'hookify-analytics'
export const ANALYTICS_PERSIST_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000
// Bump para descartar tudo de uma vez (ex.: mudança de contrato do payload).
// v2: as entradas da v1 não têm `fetched_at` e podem guardar status velho.
export const ANALYTICS_PERSIST_VERSION = 'v2'

/** Campo que o useAdPerformance põe na resposta: Date.now() de quando PEDIU ao servidor. */
export const FETCHED_AT_FIELD = 'fetched_at'

const LOCAL_CHANGE_STORAGE_KEY = 'hookify-analytics-local-change'

/**
 * `all`: muda linha de qualquer agrupamento (status de anúncio, tag).
 * `parents`: só as linhas de conjunto/campanha (orçamento, status só do pai).
 */
export type AnalyticsChangeScope = 'all' | 'parents'

type LocalChangeMarks = Record<AnalyticsChangeScope, number>

// Espelho em memória: sem localStorage (SSR, testes, site data bloqueado) a aba
// atual continua protegida.
let memoryMarks: LocalChangeMarks = { all: 0, parents: 0 }

/** Os instantes das últimas mudanças locais (status/orçamento/tag), por escopo. */
export function readLocalChangeMarks(): LocalChangeMarks {
  try {
    const raw = globalThis.localStorage?.getItem(LOCAL_CHANGE_STORAGE_KEY)
    if (raw) {
      const stored = JSON.parse(raw) as Partial<LocalChangeMarks>
      return {
        all: Math.max(Number(stored.all) || 0, memoryMarks.all),
        parents: Math.max(Number(stored.parents) || 0, memoryMarks.parents),
      }
    }
  } catch {
    // best-effort: fica o espelho em memória
  }
  return memoryMarks
}

/**
 * Chamar ANTES de patchar/invalidar o cache por uma mudança que não passa pelo
 * carimbo de frescor. Respostas buscadas antes deste instante deixam de valer no disco.
 */
export function markAnalyticsChanged(scope: AnalyticsChangeScope = 'all'): void {
  const marks = { ...readLocalChangeMarks(), [scope]: Date.now() }
  memoryMarks = marks
  try {
    globalThis.localStorage?.setItem(LOCAL_CHANGE_STORAGE_KEY, JSON.stringify(marks))
  } catch {
    // best-effort
  }
}

/** A resposta em disco foi buscada antes de uma mudança local que a afeta? */
function predatesLocalChange(pq: PersistedQuery): boolean {
  const key = pq?.queryKey
  // A série diária não carrega status, orçamento nem tag.
  if (!Array.isArray(key) || key[1] !== 'rankings') return false
  const data = pq.state?.data as Record<string, unknown> | undefined
  const fetchedAt = Number(data?.[FETCHED_AT_FIELD]) || pq.state?.dataUpdatedAt || 0
  const marks = readLocalChangeMarks()
  if (fetchedAt < marks.all) return true
  // group_by na posição 4 (queryKeys.adPerformance)
  return (key[4] === 'adset_id' || key[4] === 'campaign_id') && fetchedAt < marks.parents
}

export type AnalyticsPersister = ReturnType<typeof experimental_createQueryPersister<string>>

/** Prefixos de queryKey que este persister cobre. */
export const PERSISTED_ANALYTICS_PREFIXES: ReadonlyArray<ReadonlyArray<string>> = [
  ['analytics', 'rankings'],
  ['analytics', 'rankings-series'],
]

export function isPersistedAnalyticsKey(queryKey: QueryKey): boolean {
  if (!Array.isArray(queryKey)) return false
  return PERSISTED_ANALYTICS_PREFIXES.some((p) => p.every((part, i) => queryKey[i] === part))
    // as chaves de drill (children) compartilham o prefixo ['analytics','rankings'] mas
    // têm um marcador de texto na posição 2; as persistidas têm a data (YYYY-MM-DD) ali.
    && typeof queryKey[2] === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(queryKey[2] as string)
}

export function busterFor(userId: string): string {
  return `${ANALYTICS_PERSIST_VERSION}:${userId}`
}

/**
 * Grava a resposta do Manager em COLUNAS (161). Medido em 16/09 com 10 mil linhas:
 * 16 MB de texto em linhas contra 9 MB em colunas, por entrada — e cada combinação de
 * período, packs, aba e evento é uma entrada. A memória da tela continua em linhas
 * (a troca de status edita linhas direto no cache); só o disco muda de formato.
 *
 * Se as linhas não tiverem todas os mesmos campos (um update manual pode ter mexido
 * em alguma), grava em linhas como sempre: "campo ausente" não pode virar "nulo".
 */
export function serializeAnalyticsQuery(pq: PersistedQuery): string {
  const data = pq.state?.data as Record<string, unknown> | undefined
  const rows = data?.data
  if (data && Array.isArray(rows) && rows.length > 0) {
    const packed = columnsFromRows(rows as Array<Record<string, unknown>>)
    if (packed) {
      const { data: _rows, ...topo } = data
      void _rows
      return JSON.stringify({ ...pq, state: { ...pq.state, data: { ...topo, ...packed } } })
    }
  }
  return JSON.stringify(pq)
}

/** Aceita os dois formatos: entradas gravadas antes da 161 estão em linhas. */
export function deserializeAnalyticsQuery(stored: string): PersistedQuery {
  const pq = JSON.parse(stored) as PersistedQuery
  if (predatesLocalChange(pq)) {
    // dataUpdatedAt 0 = vencida para o persister: ele apaga a entrada e o queryFn busca.
    return { ...pq, state: { ...pq.state, dataUpdatedAt: 0 } }
  }
  const data = pq?.state?.data
  if (isColumnarPayload(data)) {
    pq.state.data = asRowPayload(data)
  }
  return pq
}

const byUser = new Map<string, AnalyticsPersister>()
let current: AnalyticsPersister | null = null

/**
 * Um persister por usuário, criado uma vez. Na criação, agenda o GC das entradas
 * vencidas/de outro usuário. `storage` injetável para teste.
 */
export function getAnalyticsPersister(
  userId: string | null | undefined,
  storage: AsyncStorage<string> | null = queryPersistStorage,
): AnalyticsPersister | undefined {
  if (!userId) return undefined
  let p = byUser.get(userId)
  if (!p) {
    p = experimental_createQueryPersister<string>({
      storage,
      prefix: ANALYTICS_PERSIST_PREFIX,
      buster: busterFor(userId),
      maxAge: ANALYTICS_PERSIST_MAX_AGE_MS,
      refetchOnRestore: false,
      serialize: serializeAnalyticsQuery,
      deserialize: deserializeAnalyticsQuery,
    })
    byUser.set(userId, p)
    void p.persisterGc().catch(() => { /* best-effort */ })
  }
  current = p
  return p
}

/** O persister do usuário ativo — para o provider regravar updates manuais (setQueryData). */
export function getCurrentAnalyticsPersister(): AnalyticsPersister | null {
  return current
}

/**
 * Regrava a entrada de uma query analítica após um update MANUAL (toggle de status,
 * tag): o persisterFn só grava no caminho de fetch. Sem isto, a recarga restauraria
 * o estado de antes do toggle.
 */
export function persistManualAnalyticsUpdate(query: Query): void {
  if (!current || !isPersistedAnalyticsKey(query.queryKey)) return
  void current.persistQuery(query).catch(() => { /* best-effort */ })
}

/** Só para testes: esquece as instâncias. */
export function __resetAnalyticsPersisters(): void {
  byUser.clear()
  current = null
  memoryMarks = { all: 0, parents: 0 }
}
