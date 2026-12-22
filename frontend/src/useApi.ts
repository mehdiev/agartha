import { useEffect, useState } from "react"
import { api } from "./api"

export function useApi<T>(path: string, body?: unknown, enabled = true, delay = 0, retry = 0) {
  const [latest, setLatest] = useState<{ key: string; data: T }>()
  const [failedKey, setFailedKey] = useState<string>()
  const payload = body === undefined ? undefined : JSON.stringify(body)
  const key = JSON.stringify([path, payload, retry])
  useEffect(() => {
    if (!enabled) return
    const controller = new AbortController()
    setFailedKey(undefined)
    const timer = window.setTimeout(() => {
      api<T>(path, payload === undefined ? undefined : JSON.parse(payload), controller.signal).then((data) => {
        if (controller.signal.aborted) return
        setLatest({ key, data })
      }).catch(() => { if (!controller.signal.aborted) setFailedKey(key) })
    }, delay)
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [path, payload, key, enabled, delay])
  const data = enabled && failedKey !== key && latest?.key === key ? latest.data : undefined
  const status: "error" | "pending" | "ready" = failedKey === key ? "error" : data === undefined ? "pending" : "ready"
  return { data, status, previousData: latest?.data }
}
