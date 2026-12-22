import { useState } from "react"
import { useApi } from "./useApi"
import { Block, date, Failed, Loading, pct, Share, useMeta } from "./ui"
import StoryView from "./Story"
import type { Failures, Story } from "./types"

export function FailureList() {
  const { data, status } = useApi<Failures>("/failures")
  const { meta } = useMeta()
  const [sector, setSector] = useState("")
  if (status === "error") return <Failed what="Could not load the post-mortems." />
  if (!data) return <Loading />
  const maxLift = Math.max(...data.patterns.map((p) => p.lift ?? 0), 1)
  return (
    <>
      <div className="intro">
        <h1>What went wrong before failure</h1>
        <p>{data.warned} of {data.count} failed companies already scored elevated or worse 12 months or more before they filed.</p>
      </div>
      <Block title="Warning signs 12 to 36 months out" note="Share of annual reports with each sign, for failed companies in the window before they filed, against every report from companies that survived. A high multiple means the sign is a useful early clue.">
        <table className="table-plain">
          <thead><tr><th>Sign</th><th>Failed, 12-36 months out</th><th>Survivors</th><th>How much more common</th></tr></thead>
          <tbody>{data.patterns.map((p) => (
            <tr key={p.sign}><th scope="row">{p.sign}</th><td>{pct(p.failed_share)}</td><td>{pct(p.survivor_share, 1)}</td>
              <td>{p.lift == null ? "n/a" : <span className="standing"><Share value={p.lift} max={maxLift} tone="amber" />{p.lift.toFixed(0)}×</span>}</td></tr>
          ))}</tbody>
        </table>
      </Block>
      <div className="filters">
        <label className="select"><span>Sector</span>
          <select value={sector} onChange={(e) => setSector(e.target.value)}>
            <option value="">All sectors</option>
            {meta?.sectors.map((s) => <option key={s}>{s}</option>)}
          </select>
        </label>
        <a className="chip add-project" href="#/cases">Add a project</a>
      </div>
      <Block title="Failed companies" note="Failure chance is the model's score on the last report before the filing. Survive is the rest. A notice can be about a subsidiary only, so read it before judging the company.">
        <ul className="rows">{data.firms.filter((f) => !sector || f.sector === sector).map((f) => (
          <li key={f.cik}><a className="row row-grid fail-row" href={`#/failures/${f.cik}`}>
            <span className="cell"><b>{f.name}</b><span className="sub">{f.sector}</span></span>
            <span className="cell">Filed {date(f.failed)}</span>
            <span className="cell">{f.months_early_warning == null ? "Never flagged" : `Flagged ${Math.round(f.months_early_warning)} months before`}</span>
            <span className="cell chance"><b>{pct(f.last_probability)} fail</b><span className="sub">{pct(1 - f.last_probability)} survive</span></span>
          </a></li>
        ))}</ul>
      </Block>
    </>
  )
}

export function FailureDetail({ cik }: { cik: string }) {
  const { data, status } = useApi<Story>(`/failures/${cik}`)
  if (status === "error") return <Failed what="No post-mortem for this company." />
  if (!data) return <Loading />
  const last = data.timeline[data.timeline.length - 1]
  return (
    <>
      <a className="back" href="#/failures">All post-mortems</a>
      <div className="intro">
        <h1>{data.name}</h1>
        <p>{data.sector}. Filed a bankruptcy notice on {date(data.failed!)}. In its last report, {Math.round(last.months_before ?? 0)} months before, the model put its chance of failing at {pct(last.probability, 1)}.</p>
      </div>
      <StoryView s={data} />
    </>
  )
}
