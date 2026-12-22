import { TabBar } from "glisse"
import { useEffect, useState } from "react"
import { useApi } from "./useApi"
import Ask from "./Ask"
import Cases from "./Cases"
import Company from "./Company"
import { FailureList, FailureDetail } from "./Failures"
import Home from "./Home"
import Monitor from "./Monitor"
import NewsPage from "./News"
import { MetaContext, useHash } from "./ui"
import type { Meta } from "./types"

// Big headings fade in as they scroll into view and fade out as they leave, on every page, including ones that render later.
function useHeadingReveal() {
  useEffect(() => {
    const main = document.querySelector("main")
    if (!main || !("IntersectionObserver" in window) || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return
    const seen = new IntersectionObserver((entries) => entries.forEach((e) => e.target.setAttribute("data-reveal", e.isIntersecting ? "in" : "out")), { rootMargin: "-6% 0px -10% 0px" })
    const watch = () => main.querySelectorAll("h1:not(.hero-scroll h1), h2, .intro p, .case-score b").forEach((el) => { if (!el.hasAttribute("data-reveal")) { el.setAttribute("data-reveal", "out"); seen.observe(el) } })
    watch()
    const mutations = new MutationObserver(watch)
    mutations.observe(main, { childList: true, subtree: true })
    return () => { seen.disconnect(); mutations.disconnect() }
  }, [])
}

const TABS = [
  { value: "companies", label: "Firms", href: "#/" },
  { value: "cases", label: "Cases", href: "#/cases" },
  { value: "failures", label: "Failures", href: "#/failures" },
  { value: "news", label: "News", href: "#/news" },
  { value: "ask", label: "Ask", href: "#/ask" },
  { value: "monitor", label: "Monitor", href: "#/monitor" },
]

// Each page gets its own light: a (diagonal blue to cyan), b (cream edge), c (steel blue), d (mirrored).
const BG: Record<string, string> = { cases: "b", failures: "b", news: "e", ask: "d", company: "b", monitor: "e" }

export default function App() {
  useHeadingReveal()
  const [reloads, setReloads] = useState(0)
  const { data: meta } = useApi<Meta>("/meta", undefined, true, 0, reloads)
  const [head, id] = useHash()
  const tab = head === "cases" ? "cases" : head === "failures" ? "failures" : head === "news" ? "news" : head === "ask" ? "ask" : head === "monitor" ? "monitor" : "companies"
  const view = head === "company" && id ? <Company cik={id} />
    : head === "cases" ? <Cases id={id} />
    : head === "failures" ? (id ? <FailureDetail cik={id} /> : <FailureList />)
    : head === "news" ? <NewsPage />
    : head === "ask" ? <Ask />
    : head === "monitor" ? <Monitor />
    : <Home />
  return (
    <MetaContext.Provider value={{ meta, reload: () => setReloads((n) => n + 1) }}>
      <div className="app" data-glisse-backdrop data-bg={BG[head ?? ""] ?? "a"} data-layout={tab === "companies" ? "cards" : undefined}>
        <div className="bg" aria-hidden />
        <header className="top">
          <a className="brand" href="#/">Agartha</a>
          <nav aria-label="Sections" onClick={(e) => { const link = (e.target as HTMLElement).closest("a"); if (link && link.getAttribute("href") === (window.location.hash || "#/")) window.scrollTo({ top: 0, behavior: "smooth" }) }}><TabBar className="tabs" items={TABS} value={tab} /></nav>
          <span />
        </header>
        <main>{view}</main>
        <footer className="foot">{meta?.disclaimer ?? "Statistical risk estimates from public filings, not investment advice."}</footer>
      </div>
    </MetaContext.Provider>
  )
}
