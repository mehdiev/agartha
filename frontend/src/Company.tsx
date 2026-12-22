import { Button, Slider } from "glisse"
import { useState } from "react"
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import { api } from "./api"
import { useApi } from "./useApi"
import { ago, BAND_LABEL, BandMark, Block, date, Failed, Loading, num, pct, Share, times, useMeta, ZONE_LABEL } from "./ui"
import type { Answer, Company as Co, Effect, Signals, StressResult } from "./types"

const PERCENT_KEYS = new Set(["roa", "op_margin", "rev_growth", "liab_assets", "equity_ratio", "wc_assets", "cfo_liab", "d_liab_assets", "d_op_margin"])
const fmt = (key: string, v: number | null | undefined) => v == null ? "n/a" : PERCENT_KEYS.has(key) ? pct(v, 1) : num(v, 1)
const axis = { tick: { fontSize: 12, fill: "var(--ink-soft)" }, stroke: "var(--line-strong)" }

interface Shocks { rev: number; cost: number; rate: number; days: number }
const NO_SHOCK: Shocks = { rev: 0, cost: 0, rate: 0, days: 0 }

function Trajectory({ c }: { c: Co }) {
  const failedYear = c.firm.failed ? new Date(c.firm.failed).getFullYear() : null
  return (
    <Block title="Risk over time" note={`Modelled chance of failing within ${c.horizon_months} months, scored on each annual report as it was filed. The dashed line is the usual rate.`}>
      <div className="chart">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={c.history} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
            <CartesianGrid stroke="var(--line)" vertical={false} />
            <XAxis dataKey="year" {...axis} />
            <YAxis tickFormatter={(v: number) => pct(v)} width={44} {...axis} />
            <ReferenceLine y={c.base_rate} stroke="var(--ink-faint)" strokeDasharray="4 4" />
            {failedYear && <ReferenceLine x={failedYear} stroke="var(--coral)" label={{ value: "Filed", fill: "var(--coral)", fontSize: 12, position: "insideTopLeft" }} />}
            <Tooltip formatter={(v) => pct(Number(v), 1)} labelFormatter={(y) => "Fiscal year " + y} contentStyle={{ background: "var(--surface-2)", border: "1px solid var(--line-strong)", borderRadius: 10, color: "var(--ink)" }} />
            <Line dataKey="probability" name="Risk" stroke="var(--blue)" strokeWidth={2.5} dot={{ r: 3, fill: "var(--blue)" }} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </Block>
  )
}

function Drivers({ c }: { c: Co }) {
  const max = Math.max(...c.drivers.map((d) => Math.abs(d.contribution)), 0.001)
  return (
    <Block title="Why the score is what it is" note="Each bar is one ratio's push on the log-odds, relative to the average company. Left lowers risk, right raises it.">
      <ul className="drivers">
        {c.drivers.map((d) => {
          const w = Math.abs(d.contribution) / max
          const up = d.contribution > 0
          return (
            <li key={d.key}>
              <span className="dl">{d.label}<span className="sub">{fmt(d.key, d.value)}, {Math.abs(d.contribution) < 0.05 * max ? "little effect" : up ? "pushes risk up" : "lowers risk"}</span></span>
              <span className="dbar" aria-hidden>
                <span className="half"><i className="tone-teal" style={{ transform: `scaleX(${up ? 0 : w})`, transformOrigin: "right" }} /></span>
                <span className="half"><i className="tone-coral" style={{ transform: `scaleX(${up ? w : 0})`, transformOrigin: "left" }} /></span>
              </span>
            </li>
          )
        })}
      </ul>
    </Block>
  )
}

function Peers({ c }: { c: Co }) {
  if (!c.peers) return null
  const p = c.peers
  return (
    <Block title="Against peers" note={`Compared with ${p.survivors} surviving ${p.sector.toLowerCase()} firms of similar size, and the last report of ${p.failed} firms that failed.`}>
      <table className="table-plain">
        <thead><tr><th>Measure</th><th>This company</th><th>Survivors, median</th><th>Failed, median</th><th>Standing among survivors</th></tr></thead>
        <tbody>
          {p.metrics.map((m) => {
            const better = m.percentile == null ? null : m.higher_is_better ? m.percentile : 100 - m.percentile
            return (
              <tr key={m.key}>
                <th scope="row">{m.label}</th><td>{fmt(m.key, m.value)}</td><td>{fmt(m.key, m.survivor_median)}</td><td>{fmt(m.key, m.failed_median)}</td>
                <td>{better == null ? "n/a" : <span className="standing"><Share value={better} max={100} tone={better < 30 ? "coral" : better < 50 ? "amber" : "teal"} />better than {Math.round(better)}%</span>}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </Block>
  )
}

function Stress({ c, shocks, setShocks }: { c: Co; shocks: Shocks; setShocks: (s: Shocks) => void }) {
  const body = { cik: c.firm.cik, revenue_pct: shocks.rev / 100, cost_pct: shocks.cost / 100, rate_bp: shocks.rate, supply_days: shocks.days }
  const { data, status } = useApi<StressResult>("/stress", body, true, 250)
  const set = (k: keyof Shocks) => (v: number) => setShocks({ ...shocks, [k]: v })
  const presets: [string, Shocks][] = [["Demand falls 10%", { ...NO_SHOCK, rev: -10 }], ["Costs rise 10%", { ...NO_SHOCK, cost: 10 }],
    ["Rates up 200 bp", { ...NO_SHOCK, rate: 200 }], ["Supply delay 45 days", { ...NO_SHOCK, days: 45 }], ["Reset", NO_SHOCK]]
  const rows: [string, string, boolean][] = [["Distress probability", "probability", true], ["Altman Z''", "altman_z", false], ["Current ratio", "current_ratio", false],
    ["Interest cover", "int_cov", false], ["Operating margin", "op_margin", true], ["Cash flow / liabilities", "cfo_liab", true]]
  return (
    <Block title="Stress test" note="Change a condition and the filing is re-scored through the same model. Half of costs are assumed to move with revenue, and half of debt reprices with rates.">
      <div className="presets">{presets.map(([label, s]) => <button key={label} type="button" className="chip" onClick={() => setShocks(s)}>{label}</button>)}</div>
      <div className="sliders">
        <label><span>Revenue <output>{shocks.rev > 0 ? "+" : ""}{shocks.rev}%</output></span><Slider aria-label="Revenue change in percent" min={-30} max={10} step={1} value={shocks.rev} onValueChange={set("rev")} /></label>
        <label><span>Operating costs <output>{shocks.cost > 0 ? "+" : ""}{shocks.cost}%</output></span><Slider aria-label="Operating cost change in percent" min={-5} max={30} step={1} value={shocks.cost} onValueChange={set("cost")} /></label>
        <label><span>Interest rates <output>+{shocks.rate} bp</output></span><Slider aria-label="Interest rate rise in basis points" min={0} max={400} step={25} value={shocks.rate} onValueChange={set("rate")} /></label>
        <label><span>Supply delay <output>{shocks.days} days</output></span><Slider aria-label="Extra days of inventory tied up" min={0} max={90} step={5} value={shocks.days} onValueChange={set("days")} /></label>
      </div>
      {status === "error" && <Failed what="The stress test failed." />}
      {data && <>
        <p className="verdict" aria-live="polite">
          Risk goes from {pct(data.before.probability, 1)} to <b>{pct(data.after.probability, 1)}</b> ({BAND_LABEL[data.band_after].toLowerCase()}, {ZONE_LABEL[data.zone_after].toLowerCase()}).
          {data.cash_runway_months != null && ` Cash would last about ${data.cash_runway_months.toFixed(1)} months at the new burn rate.`}
          {data.breaches.length > 0 && ` Crossed: ${data.breaches.join("; ").toLowerCase()}.`}
        </p>
        <table className="table-plain">
          <thead><tr><th>Measure</th><th>Now</th><th>After</th></tr></thead>
          <tbody>{rows.map(([label, key, percent]) => (
            <tr key={key}><th scope="row">{label}</th><td>{key === "probability" ? pct(data.before[key], 1) : percent ? pct(data.before[key], 1) : num(data.before[key], 2)}</td>
              <td>{key === "probability" ? pct(data.after[key], 1) : percent ? pct(data.after[key], 1) : num(data.after[key], 2)}</td></tr>
          ))}</tbody>
        </table>
      </>}
    </Block>
  )
}

function Actions({ c }: { c: Co }) {
  if (!c.actions.length) return <Block title="Risk-reduction options"><p className="status">No ratio is weak enough to call for a specific action.</p></Block>
  return (
    <Block title="Risk-reduction options" note="Each option edits the latest filing as if it had been done, then re-scores it. Sizes are illustrative, not a plan.">
      <ul className="plain actions">
        {c.actions.map((a) => (
          <li key={a.title}>
            <b>{a.title}</b>
            <span>{a.why}</span>
            <span className="sub">Risk {pct(a.probability_before, 1)} to {pct(a.probability_after, 1)}</span>
          </li>
        ))}
      </ul>
    </Block>
  )
}

function News({ c, apply }: { c: Co; apply: (e: Effect) => void }) {
  const { meta } = useMeta()
  const { effects, items } = c.news
  if (!effects.length && !items.length) return <Block title="News that matters here"><p className="status">No recent headline touches this company's sector.</p></Block>
  return (
    <Block title="News that matters here" note="Impact is the change in this company's modelled distress risk if the event hits its sector as assumed. It reflects how much buffer the balance sheet has, and is not a price forecast.">
      <ul className="plain actions">
        {effects.map((e) => (
          <li key={e.event}>
            <b>{meta?.events[e.event] ?? e.event}</b>
            <span>Channel: {e.channel}.</span>
            <span className="sub">Risk {pct(e.probability_before, 1)} to {pct(e.probability_after, 1)} ({e.delta >= 0 ? "+" : ""}{(e.delta * 100).toFixed(1)} points){e.breaches.length ? `. Crosses: ${e.breaches.join("; ").toLowerCase()}` : ""}</span>
            <button type="button" className="chip" onClick={() => apply(e)}>Stress test with this shock</button>
          </li>
        ))}
      </ul>
      {items.length > 0 && <ul className="plain">{items.map((n) => <li key={n.id}><a href={n.link} target="_blank" rel="noreferrer">{n.title}</a><span className="sub">{n.source}, {ago(n.published)}</span></li>)}</ul>}
    </Block>
  )
}

function Research({ c }: { c: Co }) {
  const reasons = c.drivers.filter((d) => d.contribution > 0).slice(0, 2).map((d) => d.label.toLowerCase()).join(" ")
  const query = `${c.firm.sector} companies ${reasons} insolvency distress liquidity`
  const { data } = useApi<Answer>(`/research?q=${encodeURIComponent(query)}`)
  if (!data || data.sources.length === 0) return null
  return (
    <Block title="What the research says" note="Passages from PwC and peer papers in the library that match this company's sector and its main risk drivers.">
      <ol className="sources">
        {data.sources.map((s) => (
          <li key={s.id}>
            <span className="sub">{s.publisher}, {s.url ? <a href={s.url} target="_blank" rel="noreferrer">{s.doc}</a> : s.doc}</span>
            <blockquote>{s.text}</blockquote>
          </li>
        ))}
      </ol>
      <a className="link" href="#/ask">Ask the library a question</a>
    </Block>
  )
}

function Filing() {
  const [text, setText] = useState("")
  const [prior, setPrior] = useState("")
  const [result, setResult] = useState<Signals>()
  const [state, setState] = useState<"idle" | "busy" | "error">("idle")
  async function run() {
    setState("busy")
    try { setResult(await api<Signals>("/filings/signals", { text, prior_text: prior.trim().length > 40 ? prior : null })); setState("idle") } catch { setState("error") }
  }
  return (
    <Block title="Filing language" note="Paste the risk-factor or liquidity section of a filing. Optionally paste last year's to see what is new.">
      <label className="area"><span>This year's text</span><textarea value={text} onChange={(e) => setText(e.target.value)} rows={5} /></label>
      <label className="area"><span>Last year's text (optional)</span><textarea value={prior} onChange={(e) => setPrior(e.target.value)} rows={3} /></label>
      <Button variant="filled" type="button" disabled={text.trim().length < 40 || state === "busy"} onClick={run}>{state === "busy" ? "Reading" : "Find distress language"}</Button>
      {state === "error" && <p className="status status-error" role="alert">Could not read that text. Paste at least a few full sentences.</p>}
      {result && (result.signals.length === 0 ? <p className="status">No going-concern, covenant, liquidity or refinancing language found.</p> :
        <ul className="plain">{result.signals.map((s) => (
          <li key={s.signal}><b>{s.signal}</b><span className="sub">{s.sentences} sentence{s.sentences === 1 ? "" : "s"}{s.previous != null ? `, ${s.previous} last year` : ""}</span>
            {s.examples.map((e) => <blockquote key={e}>{e}</blockquote>)}</li>
        ))}</ul>)}
    </Block>
  )
}

export default function Company({ cik }: { cik: string }) {
  const { data: c, status } = useApi<Co>(`/companies/${cik}`)
  const [shocks, setShocks] = useState<Shocks>(NO_SHOCK)
  if (status === "error") return <Failed what="Could not load this company." />
  if (!c) return <Loading what="Scoring" />
  const apply = (e: Effect) => setShocks({ rev: Math.round(e.shock.revenue_pct * 100), cost: Math.round(e.shock.cost_pct * 100), rate: e.shock.rate_bp, days: e.shock.supply_days })
  return (
    <>
      <a className="back" href="#/">All companies</a>
      {c.firm.failed && <p className="banner banner-hot" role="note">This company filed a bankruptcy notice on {date(c.firm.failed)}. <a href={`#/failures/${c.firm.cik}`}>See the post-mortem</a>.</p>}
      <div className="firm-top">
        <section className="reed firm-card" aria-label="Summary">
          <div><h1>{c.firm.name}</h1><p>{[c.firm.ticker, c.firm.sector, c.firm.size + " cap"].filter(Boolean).join(", ")}</p></div>
          <div><p className="huge">{pct(c.probability)}</p><p>chance of failing within {c.horizon_months} months</p><BandMark band={c.band} /></div>
        </section>
        <Trajectory c={c} />
        <div className="firm-side">
          <section className="card black"><span>Altman Z''</span><b>{num(c.altman.z, 1)}</b><span>{ZONE_LABEL[c.altman.zone]}</span></section>
          <section className="card"><h2>Against the usual rate</h2><p className="figure">{times(c.probability, c.base_rate)}</p><p className="sub">The usual chance is {pct(c.base_rate, 1)}</p></section>
          <section className="card"><h2>Earnings check</h2><p className="figure">{c.beneish.m == null ? "n/a" : num(c.beneish.m, 2)}</p><p className="sub">Beneish M, {c.beneish.m == null ? "not enough data" : c.beneish.flag ? "signs of manipulation risk" : "no warning"}. Report filed {date(c.asof.filed)}</p></section>
        </div>
      </div>
      <div className="main-col">
        <div className="duo">
          <Drivers c={c} />
          {!c.firm.failed && <Actions c={c} />}
        </div>
        <Peers c={c} />
        {!c.firm.failed && <Stress c={c} shocks={shocks} setShocks={setShocks} />}
        <div className="duo">
          {c.similar_failures.length > 0 && (
            <Block title="Looks like these failures" note="Failed companies whose last reports were closest to this one in the model's ratio space.">
              <ul className="plain">{c.similar_failures.map((f) => (
                <li key={f.cik}><a href={`#/failures/${f.cik}`}><b>{f.name}</b></a><span className="sub">{f.sector}, filed {date(f.failed)}</span>
                  {f.matched.length > 0 && <span>Matched on {f.matched.join(", ").toLowerCase()}.</span>}</li>
              ))}</ul>
            </Block>
          )}
          {!c.firm.failed && <News c={c} apply={apply} />}
        </div>
        <Research c={c} />
        <Filing />
      </div>
    </>
  )
}
