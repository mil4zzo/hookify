"use client"

import * as Sentry from "@sentry/nextjs"
import { useEffect } from "react"
import { reloadOnChunkError } from "@/lib/utils/reloadOnChunkError"

export default function Error({
  error,
  reset,
}: {
  error: Error & { digest?: string }
  reset: () => void
}) {
  useEffect(() => {
    if (reloadOnChunkError(error)) return
    Sentry.captureException(error)
  }, [error])

  return (
    <div className="flex min-h-[50vh] flex-col items-center justify-center gap-4 p-8">
      <h2 className="text-xl font-semibold text-foreground">Algo deu errado</h2>
      <p className="text-sm text-muted-foreground">
        Ocorreu um erro inesperado. Tente novamente.
      </p>
      <button
        onClick={reset}
        className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-white hover:bg-primary-90 transition-colors"
      >
        Tentar novamente
      </button>
    </div>
  )
}
