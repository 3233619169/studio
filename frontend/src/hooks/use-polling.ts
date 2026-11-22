import * as React from "react"

import { isAbortError } from "@/api/http"

type PollRunner = (signal: AbortSignal) => Promise<void>

type UsePollingOptions = {
  enabled?: boolean
  intervalMs: number
  run: PollRunner
  onError?: (error: unknown) => void
}

/**
 * Runs one request at a time, pauses while the document is hidden, and aborts
 * the active request when the poller is disabled or unmounted.
 */
export function usePolling({
  enabled = true,
  intervalMs,
  run,
  onError,
}: UsePollingOptions): void {
  const runRef = React.useRef(run)
  const onErrorRef = React.useRef(onError)

  React.useEffect(() => {
    runRef.current = run
    onErrorRef.current = onError
  }, [run, onError])

  React.useEffect(() => {
    if (!enabled) return

    let disposed = false
    let timerId: number | undefined
    let activeController: AbortController | undefined
    let inFlight = false

    const schedule = () => {
      if (disposed) return
      timerId = window.setTimeout(() => void execute(), intervalMs)
    }

    const execute = async () => {
      if (disposed || document.hidden || inFlight) return
      inFlight = true
      activeController = new AbortController()
      try {
        await runRef.current(activeController.signal)
      } catch (error) {
        if (!isAbortError(error)) onErrorRef.current?.(error)
      } finally {
        inFlight = false
        activeController = undefined
        schedule()
      }
    }

    const onVisibilityChange = () => {
      if (document.hidden) {
        activeController?.abort()
        return
      }
      if (!inFlight) {
        if (timerId !== undefined) window.clearTimeout(timerId)
        void execute()
      }
    }

    document.addEventListener("visibilitychange", onVisibilityChange)
    void execute()

    return () => {
      disposed = true
      if (timerId !== undefined) window.clearTimeout(timerId)
      activeController?.abort()
      document.removeEventListener("visibilitychange", onVisibilityChange)
    }
  }, [enabled, intervalMs])
}
