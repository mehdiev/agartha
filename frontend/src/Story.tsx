import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import { useApi } from "./useApi"
import { Block, date, Loading, num, pct, Share, useMeta } from "./ui"
import type { FilingWords, Story, StoryPoint } from "./types"

const axis = { tick: { fontSize: 12, fill: "var(--ink-soft)" }, stroke: "var(--line-strong)" }
const tip = { contentStyle: { background: "var(--surface-2)", border: "1px solid var(--line-strong)", borderRadius: 10, color: "var(--ink)" }, cursor: { fill: "rgba(120, 170, 255, 0.08)" } }
const legend = { wrapperStyle: { fontSize: 13, color: "var(--ink-soft)", paddingTop: 8 } }

export function usd(v: number | null | undefined) {
  if (v == null) return "n/a"
  const a = Math.abs(v), sign = v < 0 ? "-" : ""
  return sign + (a >= 1e9 ? `$${(a / 1e9).toFixed(1)}B` : a >= 1e6 ? `$${(a / 1e6).toFixed(0)}M` : a >= 1e3 ? `$${(a / 1e3).toFixed(0)}K` : `$${a.toFixed(0)}`)
}

function RiskPaths({ s }: { s: Story }) {
  return (
    <Block title={s.failed ? "What happened, and what would have happened" : "Chance of failing"} note="Each point is one annual report. The second line scores the same report as if every fix that applies had been made: more long-term cash, less debt, a lower interest bill, a better margin.">
      <div className="chart">
        <ResponsiveContainer width="100%" height={260}>
          <LineChart data={s.timeline} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
            <CartesianGrid stroke="var(--line)" vertical={false} />
            <XAxis dataKey="label" padding={{ left: 16, right: 16 }} {...axis} />
            <YAxis tickFormatter={(v: number) => pct(v)} width={44} {...axis} />
            <ReferenceLine y={s.base_rate} stroke="var(--ink-faint)" strokeDasharray="4 4" />
            <Tooltip formatter={(v) => pct(Number(v), 1)} {...tip} />
            <Legend {...legend} />
            <Line dataKey="probability" name={s.failed ? "As it went" : "As it stands"} stroke="var(--coral)" strokeWidth={2.5} dot={{ r: 3, fill: "var(--coral)" }} isAnimationActive={false} />
            <Line dataKey="fixed" name="With the fixes" stroke="var(--teal)" strokeWidth={2.5} strokeDasharray="6 4" dot={{ r: 3, fill: "var(--teal)" }} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </Block>
  )
}

function Money({ s, title, a, b }: { s: Story; title: string; a: [keyof StoryPoint, string, string]; b: [keyof StoryPoint, string, string] }) {
  if (!s.timeline.some((t) => t[a[0]] != null || t[b[0]] != null)) return null
  return (
    <Block title={title}>
      <div className="chart">
        <ResponsiveContainer width="100%" height={220}>
          <BarChart data={s.timeline} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
            <CartesianGrid stroke="var(--line)" vertical={false} />
            <XAxis dataKey="label" {...axis} />
            <YAxis tickFormatter={usd} width={60} {...axis} />
            <ReferenceLine y={0} stroke="var(--line-strong)" />
            <Tooltip formatter={(v) => usd(Number(v))} {...tip} />
            <Legend {...legend} />
            {[a, b].map(([key, name, color]) => <Bar key={key} dataKey={key} name={name} fill={color} radius={3} maxBarSize={28} isAnimationActive={false} />)}
          </BarChart>
        </ResponsiveContainer>
      </div>
    </Block>
  )
}

function Outlook({ s }: { s: Story }) {
  const max = Math.max(...s.scenarios.map((x) => x.probability), 0.01)
  return (
    <Block title={s.failed ? "What could have happened from the last report" : "What could happen next"} note="The latest report, scored again under each condition. Half of costs move with sales, and half of debt reprices with interest rates.">
      <ul className="plain outlook">{s.scenarios.map((x) => (
        <li key={x.name}><span>{x.name}</span><Share value={x.probability} max={max} tone={x.kind === "fix" ? "teal" : x.kind === "now" ? "coral" : "amber"} /><b>{pct(x.probability, 1)}</b></li>
      ))}</ul>
    </Block>
  )
}

function Early({ s }: { s: Story }) {
  const known = s.timeline.filter((t) => t.then != null)
  const last = s.timeline[s.timeline.length - 1]
  const signs = (s.flag ?? last).signs
  return (
    <Block title="How data and AI could have changed it">
      <ol className="plain steps">
        <li><b>Collect the data</b><span>A pipeline reads every annual report the day the SEC publishes it. This company left {s.timeline.length} usable reports, from {s.timeline[0].label} to {last.label}.</span></li>
        <li><b>Turn it into warning signs</b><span>{signs.length ? `The ${(s.flag ?? last).label} report already showed: ${signs.map((x) => x.startsWith("Altman") ? x : x[0].toLowerCase() + x.slice(1)).join("; ")}.` : "No single ratio crossed a warning line, so only the combined score could help."}</span></li>
        <li><b>Predict, using only what was known then</b><span>{
          s.flag ? <>A model trained only on bankruptcies known by {s.flag.filed?.slice(0, 4)} would have raised an alert on {date(s.flag.filed ?? "")}, <b>{Math.round(s.flag.months_before ?? 0)} months before the filing</b>, with a {pct(s.flag.then, 1)} chance of failing against a usual {pct(s.base_rate, 1)}.</>
          : known.length ? "A model trained only on earlier bankruptcies would not have raised an alert here. The figures alone did not give it away, so this case is a miss."
          : "Too few earlier bankruptcies were on record to train a model at that time, so no honest prediction can be shown."}</span></li>
        <li><b>Act while there was time</b><span>{s.plan.length ? `At that point ${s.plan.length === 1 ? "one fix" : s.plan.length + " fixes"} would have lowered the modelled risk. They are listed below.` : "No standard balance-sheet fix applied at that point."}</span></li>
      </ol>
    </Block>
  )
}

function Plan({ s }: { s: Story }) {
  return (
    <Block title={s.failed ? "What they could have done better" : "What they could do"} note={s.decision && s.failed ? `Based on the report for the year ending ${date(s.decision)}. This is what the model links to lower risk, not proof that it would have saved the company.` : "This is what the model links to lower risk, not a promise."}>
      {s.plan.length === 0 ? <p className="status">No single standard fix applies.</p> : (
        <ul className="plain outlook-plan">{s.plan.map((p) => (
          <li key={p.title}><b>{p.title}</b><span>{p.why}</span><span className="sub">Chance of failing {pct(p.probability_before, 1)} to {pct(p.probability_after, 1)}</span></li>
        ))}</ul>
      )}
    </Block>
  )
}

function Words({ cik }: { cik: string }) {
  const { data, status } = useApi<FilingWords>(`/failures/${cik}/words`)
  const { meta } = useMeta()
  if (status === "error") return null
  if (!data) return <Block title="What happened"><Loading what="Reading the company's own filings at the SEC. The first time can take a minute" /></Block>
  const { notice, report } = data
  if (!notice?.sentences.length && !report) return <Block title="What happened"><p className="status">{meta?.edgar_contact_set ? "The filings for this company could not be read right now. Reload to try again." : "To read this company's own filings, the SEC asks for a contact. Put your name and email in the .env file as AGARTHA_EDGAR_CONTACT, then restart the app."}</p></Block>
  return (
    <Block title="What happened" note="Quoted from the company's own SEC filings, with the legal definitions in brackets left out.">
      {notice && notice.sentences.length > 0 && <>
        <p>{notice.sentences.join(" ")}</p>
        <p className="sub"><a href={notice.url} target="_blank" rel="noreferrer">Read the bankruptcy notice</a></p>
      </>}
      {report && report.reasons.length > 0 && <>
        <h3>What management said was going wrong</h3>
        <ul className="plain">{report.reasons.map((r) => <li key={r.text}>{r.text}</li>)}</ul>
      </>}
      {report && <p className="sub"><a href={report.url} target="_blank" rel="noreferrer">Read the last annual report</a>, filed {date(report.filed)}. {report.read.toLocaleString("en")} sentences read, {report.causal} gave a reason for a change.</p>}
    </Block>
  )
}

/** Everything the app knows about one company's path: what happened, the graphs, what could happen, and what to do. */
export default function StoryView({ s }: { s: Story }) {
  const { meta } = useMeta()
  const max = Math.max(...s.drivers.map((d) => d.contribution), 0.001)
  return (
    <div className="main-col story">
      {s.failed && s.cik && !meta?.synthetic && <Words cik={s.cik} />}
      <RiskPaths s={s} />
      <div className="duo">
        <Money s={s} title="Sales and profit" a={["revenue", "Sales", "var(--blue)"]} b={["net_income", "Net profit", "var(--amber)"]} />
        <Money s={s} title="Cash against everything owed" a={["cash", "Cash", "var(--teal)"]} b={["liab", "Total owed", "var(--coral)"]} />
      </div>
      <div className="duo">
        <Block title={s.failed ? "What went wrong" : "What pushes the risk up"} note="The ratios in the last report that raise the chance of failing most.">
          {s.drivers.length === 0 ? <p className="status">Nothing in the figures raises the risk above average.</p> : (
            <ul className="plain outlook">{s.drivers.map((d) => <li key={d.label}><span>{d.label}<span className="sub">{num(d.value, 2)}</span></span><Share value={d.contribution} max={max} tone="coral" /></li>)}</ul>
          )}
        </Block>
        <Outlook s={s} />
      </div>
      {s.failed && <Early s={s} />}
      <Plan s={s} />
      {s.cik && (
        <Block title="Report by report">
          <table className="table-plain">
            <thead><tr><th>Year</th>{s.failed && <th>Months before</th>}<th>Risk</th><th>Altman Z''</th><th>Current ratio</th><th>Liabilities / assets</th><th>Warning signs</th></tr></thead>
            <tbody>{[...s.timeline].reverse().map((t) => (
              <tr key={t.label + t.filed}><th scope="row">{t.label}</th>{s.failed && <td>{Math.round(t.months_before ?? 0)}</td>}<td>{pct(t.probability, 1)}</td><td>{num(t.z, 1)}</td>
                <td>{num(t.current_ratio, 2)}</td><td>{pct(t.liab_assets)}</td><td>{t.signs.length ? t.signs.join("; ") : "None"}</td></tr>
            ))}</tbody>
          </table>
        </Block>
      )}
    </div>
  )
}
