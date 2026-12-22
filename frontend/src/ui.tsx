import { Glass } from "glisse"
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react"
import type { Band, Meta } from "./types"

export const MetaContext = createContext<{ meta: Meta | undefined; reload: () => void }>({ meta: undefined, reload: () => {} })
export const useMeta = () => useContext(MetaContext)

export const BAND_LABEL: Record<Band, string> = { low: "Low", watch: "Watch", elevated: "Elevated", high: "High" }
export const ZONE_LABEL: Record<string, string> = { safe: "Safe zone", grey: "Grey zone", distress: "Distress zone", unknown: "Not enough data" }

export const pct = (v: number | null | undefined, digits = 0) =>
  v == null ? "n/a" : v > 0 && v < 0.005 ? "<1%" : (v * 100).toFixed(digits) + "%"
export const num = (v: number | null | undefined, digits = 2) => (v == null ? "n/a" : v.toFixed(digits))
export const times = (p: number, base: number) => (p / base >= 10 ? Math.round(p / base) : (p / base).toFixed(1)) + "×"
export const date = (iso: string) => new Date(iso).toLocaleDateString("en", { year: "numeric", month: "short", day: "numeric" })
export function ago(iso: string) {
  const hours = (Date.now() - new Date(iso).getTime()) / 36e5
  return hours < 1 ? "just now" : hours < 24 ? Math.round(hours) + " h ago" : Math.round(hours / 24) + " d ago"
}

export function useHash() {
  const [hash, setHash] = useState(() => window.location.hash || "#/")
  useEffect(() => {
    const on = () => { setHash(window.location.hash || "#/"); window.scrollTo(0, 0) }
    window.addEventListener("hashchange", on)
    return () => window.removeEventListener("hashchange", on)
  }, [])
  return hash.replace(/^#/, "").split("/").filter(Boolean)
}

// One shape per band, so the level never rests on colour alone.
export function BandMark({ band }: { band: Band }) {
  const common = { width: 16, height: 16, viewBox: "0 0 16 16", "aria-hidden": true, focusable: false } as const
  return (
    <span className={`band band-${band}`}>
      {band === "high" ? <svg {...common}><path d="M8 1.5 15 14H1Z" fill="currentColor" /><path d="M8 6v4M8 11.6v.4" stroke="var(--surface)" strokeWidth="1.8" strokeLinecap="round" /></svg>
        : band === "elevated" ? <svg {...common}><path d="M8 1 15 8 8 15 1 8Z" fill="currentColor" /></svg>
        : band === "watch" ? <svg {...common}><circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" strokeWidth="2" /><circle cx="8" cy="8" r="2" fill="currentColor" /></svg>
        : <svg {...common}><circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" strokeWidth="2" /><path d="M5.2 8h5.6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></svg>}
      {BAND_LABEL[band]}
    </span>
  )
}

// Fades a block in the first time it scrolls into view.
export function useReveal<T extends HTMLElement>() {
  const ref = useRef<T>(null)
  useEffect(() => {
    const el = ref.current
    if (!el || !("IntersectionObserver" in window)) { el?.classList.add("in"); return }
    const seen = new IntersectionObserver(([entry]) => { if (entry.isIntersecting) { el.classList.add("in"); seen.disconnect() } }, { rootMargin: "0px 0px -8% 0px" })
    seen.observe(el)
    return () => seen.disconnect()
  }, [])
  return ref
}

// Liquid-glass frame with a calm translucent layer inside, so text never sits on the refraction itself.
export function GlassCard({ children, className = "" }: { children: ReactNode; className?: string }) {
  const ref = useReveal<HTMLDivElement>()
  return <Glass ref={ref} className={`gc reveal ${className}`}>{children}</Glass>
}

// Frosted glass drawn in CSS only. Used where many cards share a page, so just a few surfaces pay for real refraction.
export function Block({ title, children, note }: { title: string; children: ReactNode; note?: ReactNode }) {
  const ref = useReveal<HTMLDivElement>()
  return <div ref={ref} className="gl reveal"><section className="block"><h2>{title}</h2>{note && <p className="note">{note}</p>}{children}</section></div>
}

export function Loading({ what = "Loading" }: { what?: string }) {
  return <p className="status" role="status">{what}…</p>
}

export function Failed({ what }: { what: string }) {
  return <p className="status status-error" role="alert">{what} Check that the API is running, then reload.</p>
}

export function Share({ value, max = 1, tone = "blue" }: { value: number; max?: number; tone?: "blue" | "amber" | "coral" | "teal" }) {
  return <span className="share" aria-hidden><i className={`tone-${tone}`} style={{ transform: `scaleX(${Math.min(Math.max(value / max, 0), 1)})` }} /></span>
}

export const toBase64 = (file: File) => new Promise<string>((resolve, reject) => {
  const reader = new FileReader()
  reader.onload = () => resolve(String(reader.result).split(",")[1] ?? "")
  reader.onerror = () => reject(new Error("Could not read that file."))
  reader.readAsDataURL(file)
})
