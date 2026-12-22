import { Button } from "glisse"
import { useEffect, useRef, useState, type FormEvent } from "react"
import { api } from "./api"
import { useApi } from "./useApi"
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import { BAND_LABEL, BandMark, Block, Failed, Loading, pct, Share, useMeta, ZONE_LABEL } from "./ui"
import type { Band, Company, Row } from "./types"

type Sort = "risk" | "change" | "z" | "name"
interface Listing { total: number; bands: Record<Band, number>; companies: (Row & { change: number | null })[] }
interface Overview {
  risers: { cik: string; name: string; sector: string; probability: number; change: number; band: Band }[]
  sectors: { sector: string; firms: number; high: number; elevated: number; average: number }[]
}

const BANDS: Band[] = ["high", "elevated", "watch", "low"]
const SORTS: [Sort, string][] = [["risk", "Highest risk"], ["change", "Biggest rise"], ["z", "Lowest Altman Z''"], ["name", "Name"]]
const HEADLINE = "See distress coming before it files".split(" ")

const points = (c: number | null) => c == null ? "n/a" : (c > 0 ? "+" : c < 0 ? "-" : "") + Math.abs(c * 100).toFixed(1) + " pts"

function Setup() {
  const { meta, reload } = useMeta()
  const [busy, setBusy] = useState(false)
  async function load() {
    setBusy(true)
    try { await api("/demo/load", {}); reload() } finally { setBusy(false) }
  }
  return (
    <Block title="No data loaded yet">
      <p>Agartha scores companies from their annual reports. Load data one of two ways.</p>
      <p><b>Real filings.</b> Needs your own contact string, which the SEC requires on every request. Run in a terminal:</p>
      <pre className="code">{`set AGARTHA_EDGAR_CONTACT=Your Name you@example.com
python -m agartha.jobs ingest --active 400`}</pre>
      <p><b>Synthetic demo.</b> Fake companies that let you try every screen right now. Results on it prove nothing about the real world.</p>
      <Button variant="filled" disabled={busy || !meta} onClick={load}>{busy ? "Loading" : "Load synthetic demo"}</Button>
    </Block>
  )
}

// The headline dissolves word by word as its card scrolls away, and returns on the way back.
function Hero({ q, setQ }: { q: string; setQ: (q: string) => void }) {
  const ref = useRef<HTMLElement>(null)
  useEffect(() => {
    const el = ref.current
    if (!el || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return
    let frame = 0
    const update = () => {
      frame = 0
      const rect = el.getBoundingClientRect()
      el.style.setProperty("--t", Math.min(Math.max(-rect.top / rect.height, 0), 1).toFixed(3))
    }
    const on = () => { if (!frame) frame = requestAnimationFrame(update) }
    update()
    window.addEventListener("scroll", on, { passive: true })
    return () => { window.removeEventListener("scroll", on); cancelAnimationFrame(frame) }
  }, [])
  const submit = (e: FormEvent) => { e.preventDefault(); document.getElementById("companies")?.scrollIntoView({ behavior: "smooth" }) }
  return (
    <section className="reed hero-scroll" ref={ref}>
      <h1 aria-label={HEADLINE.join(" ")}>
        {HEADLINE.map((word, i) => (
          <span key={i} aria-hidden>
            <span className="word-in" style={{ "--d": `${80 + i * 60}ms` } as React.CSSProperties}>
              <span className="word" style={{ "--s": (0.02 + (i / HEADLINE.length) * 0.4).toFixed(3) } as React.CSSProperties}>{word}</span>
            </span>{" "}
          </span>
        ))}
      </h1>
      <form className="reed-search" onSubmit={submit}>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search a company or ticker" aria-label="Search companies" />
        <button type="submit">Search</button>
      </form>
    </section>
  )
}

// How many companies sit in each risk band. The legend doubles as the list's filter.
function BandCard({ counts, band, pick }: { counts: Record<Band, number>; band: "" | Band; pick: (b: "" | Band) => void }) {
  const all = Object.values(counts).reduce((a, b) => a + b, 0)
  return (
    <section className="card">
      <h2>Companies by risk</h2>
      <p className="figure">{counts.high + counts.elevated + counts.watch}<span className="tagline">of {all} score above the usual rate</span></p>
      <div className="meter" aria-hidden>{[...BANDS].reverse().map((b) => <i key={b} className={`m-${b}`} style={{ flexGrow: counts[b] }} />)}</div>
      <div className="stats four">{[...BANDS].reverse().map((b) => (
        <button key={b} type="button" aria-pressed={band === b} onClick={() => pick(band === b ? "" : b)}><span><i className={`key m-${b}`} aria-hidden />{BAND_LABEL[b]}</span><b>{counts[b]}</b></button>
      ))}</div>
    </section>
  )
}

function RiseCard({ top, base }: { top: Overview["risers"][number]; base: number }) {
  const { data } = useApi<Company>(`/companies/${top.cik}`)
  return (
    <section className="card">
      <h2>Biggest rise since the last report</h2>
      <p className="figure">{pct(top.probability)}<span className="badge">{points(top.change)}</span></p>
      <p className="sub"><a href={`#/company/${top.cik}`}>{top.name}</a>, {top.sector.toLowerCase()}</p>
      <div className="chart rise-chart">
        {data && (
          <ResponsiveContainer width="100%" height={190}>
            <LineChart data={data.history} margin={{ top: 12, right: 14, bottom: 0, left: 0 }}>
              <CartesianGrid stroke="var(--line)" vertical={false} />
              <XAxis dataKey="year" tick={{ fontSize: 12, fill: "var(--ink-soft)" }} stroke="var(--line-strong)" padding={{ left: 8, right: 8 }} minTickGap={24} />
              <YAxis tickFormatter={(v: number) => pct(v)} width={42} tick={{ fontSize: 12, fill: "var(--ink-soft)" }} stroke="transparent" tickCount={4} />
              <ReferenceLine y={base} stroke="var(--ink-faint)" strokeDasharray="4 4" />
              <Tooltip formatter={(v) => pct(Number(v), 1)} labelFormatter={(y) => "Fiscal year " + y} contentStyle={{ background: "var(--surface)", border: "1px solid var(--line-strong)", borderRadius: 14, color: "var(--ink)" }} />
              <Line dataKey="probability" name="Risk" stroke="var(--blue)" strokeWidth={2.5} dot={false} activeDot={{ r: 5 }} isAnimationActive={false} />
            </LineChart>
          </ResponsiveContainer>
        )}
      </div>
      <p className="sub">The dashed line is the usual rate, {pct(base, 1)}.</p>
    </section>
  )
}

// One bar per sector. Selecting a bar shows its numbers and filters the list.
function SectorCard({ sectors, sector, pick }: { sectors: Overview["sectors"]; sector: string; pick: (s: string) => void }) {
  const [over, setOver] = useState("")
  const shown = sectors.find((s) => s.sector === (over || sector)) ?? sectors[0]
  const max = Math.max(...sectors.map((s) => s.average))
  return (
    <section className="card">
      <h2>Average risk by sector</h2>
      <p className="figure">{pct(shown.average, 1)}<span className="tagline">{shown.sector}</span></p>
      <div className="bars" role="group" aria-label="Filter by sector" onPointerLeave={() => setOver("")}>
        {sectors.map((s) => (
          <button key={s.sector} type="button" aria-label={`${s.sector}, average risk ${pct(s.average, 1)}`} aria-pressed={sector === s.sector} data-on={s === shown || undefined}
            onPointerEnter={() => setOver(s.sector)} onFocus={() => setOver(s.sector)} onBlur={() => setOver("")} onClick={() => pick(sector === s.sector ? "" : s.sector)}>
            <i style={{ height: `${Math.max((s.average / max) * 100, 8)}%` }} />
          </button>
        ))}
      </div>
      <div className="stats inset">
        <div><span>Companies</span><b>{shown.firms}</b></div>
        <div><span>High or elevated</span><b>{shown.high + shown.elevated}</b></div>
        <div><span>List shows</span><b>{sector || "All sectors"}</b></div>
      </div>
    </section>
  )
}

export default function Home() {
  const { meta } = useMeta()
  const [q, setQ] = useState("")
  const [sector, setSector] = useState("")
  const [band, setBand] = useState<"" | Band>("")
  const [sort, setSort] = useState<Sort>("risk")
  const ready = !!meta?.ready
  const list = useApi<Listing>(`/companies?limit=50&sort=${sort}&band=${band}&q=${encodeURIComponent(q)}&sector=${encodeURIComponent(sector)}`, undefined, ready, 200)
  const whole = useApi<Listing>("/companies?limit=1&sort=risk", undefined, ready)
  const overview = useApi<Overview>("/overview", undefined, ready)
  if (!meta) return <Loading />
  if (!meta.ready) return <><Hero q="" setQ={() => {}} /><Setup /></>
  const rows = list.data?.companies ?? []
  const counts = list.data?.bands
  const worst = whole.data?.companies[0]
  const caught = meta.validation?.recall_top_decile
  return (
    <div className="mosaic-page">
      <div className="mosaic">
        <div>
          <Hero q={q} setQ={setQ} />
          {whole.data && <BandCard counts={whole.data.bands} band={band} pick={setBand} />}
        </div>
        <div>
          {worst && (
            <a className="card strip" href={`#/company/${worst.cik}`}>
              <span className="purple"><span>{worst.ticker ?? "Risk"}</span><b>{pct(worst.probability)}</b></span>
              <span><span className="sub">Highest risk now</span><b>{worst.name}</b></span>
            </a>
          )}
          {overview.data?.risers[0] && <RiseCard top={overview.data.risers[0]} base={meta.base_rate ?? 0} />}
          <div className="pair">
            {caught != null && <a className="card black" href="#/monitor"><span>Model check</span><b>{pct(caught)}</b><span>of failures were in the riskiest tenth</span></a>}
            <section className="card centre"><p><b>{meta.failed} bankruptcy notices</b><span className="sub">See what went wrong</span></p><a className="go" href="#/failures">Open failures</a></section>
          </div>
        </div>
        <div>
          <section className="card">
            <h2>Risk rising fastest</h2>
            {overview.status === "error" && <Failed what="Could not load the movers." />}
            <table className="mini">
              <thead><tr><th>Company</th><th>Risk</th><th>Change</th></tr></thead>
              <tbody>{overview.data?.risers.slice(1, 5).map((r) => <tr key={r.cik}><th scope="row"><a href={`#/company/${r.cik}`}>{r.name}</a></th><td>{pct(r.probability)}</td><td className="up">{points(r.change)}</td></tr>)}</tbody>
            </table>
          </section>
          {overview.data && overview.data.sectors.length > 0 && <SectorCard sectors={overview.data.sectors} sector={sector} pick={setSector} />}
        </div>
      </div>

      <section className="card table" id="companies" aria-label="Companies">
        <div className="filters">
          <div className="chips" role="group" aria-label="Risk band">
            <button aria-pressed={band === ""} onClick={() => setBand("")}>All{counts ? ` ${Object.values(counts).reduce((a, b) => a + b, 0)}` : ""}</button>
            {BANDS.map((b) => <button key={b} aria-pressed={band === b} onClick={() => setBand(band === b ? "" : b)}>{BAND_LABEL[b]}{counts ? ` ${counts[b]}` : ""}</button>)}
          </div>
          <label className="select"><span>Sector</span>
            <select value={sector} onChange={(e) => setSector(e.target.value)}>
              <option value="">All sectors</option>
              {meta.sectors.map((s) => <option key={s}>{s}</option>)}
            </select>
          </label>
          <label className="select"><span>Sort by</span>
            <select value={sort} onChange={(e) => setSort(e.target.value as Sort)}>
              {SORTS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>
        </div>
        <div className="head row-grid" aria-hidden><span>Company</span><span>Sector</span><span>Risk and change</span><span>Altman Z''</span></div>
        {list.status === "error" && <Failed what="Could not load companies." />}
        {list.status === "pending" && !list.previousData && <Loading />}
        <ul className="rows">
          {rows.map((r) => (
            <li key={r.cik}>
              <a className="row row-grid" href={`#/company/${r.cik}`}>
                <span className="cell"><b>{r.name}</b><span className="sub">{r.ticker}</span></span>
                <span className="cell">{r.sector}</span>
                <span className="cell risk"><b>{pct(r.probability)}</b><Share value={r.probability} max={0.25} tone={r.band === "high" ? "coral" : r.band === "elevated" ? "amber" : "blue"} /><BandMark band={r.band} />
                  <span className={r.change != null && r.change > 0.02 ? "up" : r.change != null && r.change < -0.02 ? "down" : "sub"}>{points(r.change)}</span></span>
                <span className="cell">{r.altman_z == null ? "n/a" : r.altman_z.toFixed(1)}<span className="sub">{ZONE_LABEL[r.zone]}</span></span>
              </a>
            </li>
          ))}
        </ul>
        {list.data && rows.length === 0 && <p className="status">No company matches.</p>}
        {list.data && <p className="note">Showing {rows.length} of {list.data.total}. Risk is the modelled chance of filing for bankruptcy within {meta.horizon_months} months; the usual rate is {pct(meta.base_rate, 1)}.</p>}
      </section>
    </div>
  )
}
