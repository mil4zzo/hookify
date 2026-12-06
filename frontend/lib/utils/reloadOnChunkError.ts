// Aba aberta antes de um deploy aponta para chunks que já não existem (404) →
// ChunkLoadError. Recarregar pega o build novo; a trava evita loop se o chunk
// continuar faltando.
const KEY = "chunk-reload-at"

export function reloadOnChunkError(error: Error): boolean {
  if (typeof window === "undefined") return false
  if (error.name !== "ChunkLoadError" && !/Loading chunk [\w-]+ failed/.test(error.message)) return false
  const last = Number(sessionStorage.getItem(KEY) ?? 0)
  if (Date.now() - last < 30_000) return false
  sessionStorage.setItem(KEY, String(Date.now()))
  window.location.reload()
  return true
}
