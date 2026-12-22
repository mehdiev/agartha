const root = "/api/v1"
const tokenKey = "agartha-operator-token"
export const authExpired = "agartha-auth-expired"

export const operatorToken = {
  get: () => { try { return sessionStorage.getItem(tokenKey) } catch { return null } },
  set: (token: string | null) => {
    try { if (token) sessionStorage.setItem(tokenKey, token); else sessionStorage.removeItem(tokenKey) } catch { /* storage disabled */ }
  },
}

export function authHeaders(headers: Record<string, string> = {}): Record<string, string> {
  const token = operatorToken.get()
  return token ? { ...headers, Authorization: "Bearer " + token } : headers
}

export function signOutOn401(status: number, path: string) {
  if (status !== 401 || path === "/security/token") return
  operatorToken.set(null)
  window.dispatchEvent(new Event(authExpired))
}

export async function request(path: string, body?: unknown, signal?: AbortSignal) {
  const response = await fetch(root + path, {
    method: body === undefined ? "GET" : "POST",
    headers: authHeaders(body === undefined ? {} : { "Content-Type": "application/json" }),
    body: body === undefined ? undefined : JSON.stringify(body),
    signal,
  })
  signOutOn401(response.status, path)
  if (!response.ok) {
    const detail = await response.json().then((body: { detail?: unknown }) => typeof body.detail === "string" ? body.detail : "", () => "")
    throw new Error(detail || "Agartha API returned " + response.status + ".")
  }
  return response
}

export async function api<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  return (await request(path, body, signal)).json()
}

export function download(blob: Blob, filename: string) {
  const address = URL.createObjectURL(blob)
  const link = document.createElement("a")
  link.href = address
  link.download = filename
  document.body.append(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(address), 1000)
}

export const number = (value: number, digits = 1) => value.toLocaleString("en-US", {
  minimumFractionDigits: digits, maximumFractionDigits: digits,
})
export const signed = (value: number, digits = 1) => (value > 0 ? "+" : value < 0 ? "−" : "") + number(Math.abs(value), digits)
export const severity = (value: number) => value >= 75 ? "critical" : value >= 55 ? "elevated" : value >= 40 ? "watch" : "stable"
export const utcTime = (date: string) => new Date(date).toISOString().slice(11, 19)
export function coordinates(point: [number, number]) {
  return number(Math.abs(point[1]), 2) + "°" + (point[1] >= 0 ? "N" : "S") + " / " +
    number(Math.abs(point[0]), 2) + "°" + (point[0] >= 0 ? "E" : "W")
}
