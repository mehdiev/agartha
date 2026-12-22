import { useEffect, useState } from "react"
import { api } from "./api"
import { useApi } from "./useApi"
import { ago, Block, Failed, Loading, pct, useMeta } from "./ui"
import type { NewsItem } from "./types"

interface Exposed { cik: string; name: string; sector: string; probability_before: number; probability_after: number; delta: number; channel: string }

function Exposure({ item }: { item: NewsItem }) {
  const sectors = item.sectors.join(",")
  const { data, status } = useApi<{ firms: Exposed[] }>(`/impact?event=${item.event}&sectors=${encodeURIComponent(sectors)}&limit=5`)
  if (status === "error") return <Failed what="Could not rank exposure." />
  if (!data) return <Loading what="Ranking exposure" />
  if (!data.firms.length) return <p className="status">No scored company is exposed to this kind of event through its sector.</p>
  return (
    <ul className="plain exposure">{data.firms.map((f) => (
      <li key={f.cik}><a href={`#/company/${f.cik}`}><b>{f.name}</b></a><span className="sub">{f.sector}</span>
        <span>Risk {pct(f.probability_before, 1)} to {pct(f.probability_after, 1)}, {f.channel}.</span></li>
    ))}</ul>
  )
}

export default function NewsPage() {
  const { meta } = useMeta()
  const [event, setEvent] = useState("")
  const [sector, setSector] = useState("")
  const [open, setOpen] = useState<string>()
  const [run, setRun] = useState(0)
  const [busy, setBusy] = useState(false)
  const { data, status } = useApi<{ items: NewsItem[]; last_run: string | null; feeds: { feed: string; status: string; at: string | null }[] }>(
    `/news?limit=60&event=${event}&sector=${encodeURIComponent(sector)}`, undefined, true, 0, run)
  // The server re-reads the feeds on its own; the page asks for the stored list every minute.
  useEffect(() => {
    const timer = window.setInterval(() => setRun((n) => n + 1), 60_000)
    return () => window.clearInterval(timer)
  }, [])
  async function refresh() {
    setBusy(true)
    try { await api("/news/refresh", {}); setRun((n) => n + 1) } finally { setBusy(false) }
  }
  return (
    <div className="news-page">
      <div className="intro">
        <h1>News and who it hurts</h1>
        <p>Free public feeds, sorted by event type and sector, then tied to company balance sheets.</p>
        {data?.last_run && <p className="live"><span className="dot" aria-hidden /> Live. Feeds re-read every 15 minutes, last at {ago(data.last_run)}. This page refreshes every minute.</p>}
      </div>
      <div className="news-grid">
        <div className="news-main">
          {status === "error" && <Failed what="Could not load the news." />}
          {!data && status !== "error" && <Loading />}
          {data && data.items.length === 0 && (
            <Block title="Nothing here yet">
              <p>No headlines are stored{event || sector ? " for this filter" : ""}. Fetch the feeds now, or run the scheduled job so this fills on its own:</p>
              <pre className="code">python -m agartha.jobs news --every 30</pre>
            </Block>
          )}
          {data && data.items.length > 0 && (
            <div className="gl gl-clear reveal in">
              <section className="block">
                <ul className="news">{data.items.map((n) => (
                  <li key={n.id}>
                    <a href={n.link} target="_blank" rel="noreferrer" className="headline">{n.title}</a>
                    <span className="sub">{n.source}, {ago(n.published)}</span>
                    <span className="tags"><span className="tag">{meta?.events[n.event] ?? n.event}</span>{n.sectors.map((s) => <span className="tag" key={s}>{s}</span>)}</span>
                    <button className="more" aria-expanded={open === n.id} onClick={() => setOpen(open === n.id ? undefined : n.id)}>{open === n.id ? "Hide exposure" : "Who is most exposed"}</button>
                    {open === n.id && <Exposure item={n} />}
                  </li>
                ))}</ul>
              </section>
            </div>
          )}
        </div>
        <aside className="news-side">
          <div className="gl reveal in">
            <section className="block">
              <h2>Filter</h2>
              <div className="chips" role="group" aria-label="Event type">
                <button aria-pressed={event === ""} onClick={() => setEvent("")}>All events</button>
                {Object.entries(meta?.events ?? {}).map(([key, label]) => <button key={key} aria-pressed={event === key} onClick={() => setEvent(key)}>{label}</button>)}
              </div>
              <label className="select"><span>Sector</span>
                <select value={sector} onChange={(e) => setSector(e.target.value)}>
                  <option value="">All sectors</option>
                  {meta?.sectors.map((s) => <option key={s}>{s}</option>)}
                </select>
              </label>
            </section>
          </div>
          <Block title="Feeds" note="Each feed is fetched at most once a second per host. A failed feed is skipped and shown here. Headlines are context: whether an event moves a company depends on its balance sheet.">
            <ul className="plain">{(data?.feeds ?? meta?.feeds ?? []).map((f) => <li key={f.feed}><b>{f.feed}</b><span className="sub">{f.status}{f.at ? `, ${ago(f.at)}` : ""}</span></li>)}</ul>
            <button type="button" className="chip" disabled={busy} onClick={refresh}>{busy ? "Fetching" : "Fetch feeds now"}</button>
          </Block>
        </aside>
      </div>
    </div>
  )
}
