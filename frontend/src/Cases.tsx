import { useEffect, useState } from "react"
import { api } from "./api"
import { useApi } from "./useApi"
import StoryView from "./Story"
import { Block, date, Failed, Loading, pct, Share, toBase64, useMeta } from "./ui"
import type { Band, Signals, Story } from "./types"

interface Metrics { firms: number; failed: number; ratios: number; base_rate: number; network_auc: number; network_pr_auc: number; linear_auc: number; linear_pr_auc: number; top5_failed_share: number; source: string; method: string }
interface Status { state: "none" | "training" | "ready" | "failed"; metrics?: Metrics }
interface Firm { id: number; failed: boolean; score: number }
interface Step { ratio: string; lever: string; from: number; to: number; score_after: number; effect: number }
interface Detail extends Firm {
  base_rate: number; percentile: number
  neighbours: { id: number; distance: number }[]
  what_if: { start: number; end: number; target: number; steps: Step[] }
}
interface Source { id: number; doc: string; publisher: string; url: string | null; text: string }
interface Consult extends Detail { brief: string; memo: { answer: string | null; mode: string; sources: Source[] } }

const fig = (v: number) => Math.abs(v) >= 1000 ? v.toExponential(1) : Number(v.toPrecision(3)).toString()

function Memo({ id }: { id: number }) {
  const [on, setOn] = useState(false)
  useEffect(() => setOn(false), [id])
  const { data, status } = useApi<Consult>(`/cases/${id}/consult`, undefined, on)
  if (!on) return <button className="chip" onClick={() => setOn(true)}>Write the consultant memo</button>
  if (status === "error") return <Failed what="Could not write the memo." />
  if (!data) return <Loading what="Reading the research library" />
  const { memo } = data
  return (
    <div className="memo">
      {memo.answer
        ? <p className="answer">{memo.answer}</p>
        : <p className="note">No API key is set, so no memo is written. These are the library passages that match each change above. Set <code>ANTHROPIC_API_KEY</code> to have Claude turn them into a plan.</p>}
      <ol className="sources">
        {memo.sources.map((s, i) => (
          <li key={s.id}>
            <span className="sub">[{i + 1}] {s.publisher}, {s.url ? <a href={s.url} target="_blank" rel="noreferrer">{s.doc}</a> : s.doc}</span>
            <blockquote>{s.text}</blockquote>
          </li>
        ))}
      </ol>
    </div>
  )
}

function Case({ id }: { id: number }) {
  const { data, status } = useApi<Detail>(`/cases/${id}`)
  if (status === "error") return <Failed what="Could not load this firm." />
  if (!data) return <Loading />
  const w = data.what_if
  return (
    <Block title={`Firm ${id}`} note={data.failed ? "Went bankrupt in the data." : "Did not go bankrupt in the data."}>
      <div className="case-score">
        <b>{pct(data.score)}</b>
        <span className="sub">modelled chance of failing, {Math.round(data.score / data.base_rate)}x the usual {pct(data.base_rate, 1)}. Riskier than {Math.round(data.percentile * 100)}% of firms.</span>
      </div>
      <h3>{data.failed ? "What could have changed it" : "What would lower it"}</h3>
      {w.steps.length === 0 ? <p className="status">No single ratio change gets this firm below the usual rate.</p> : (
        <ol className="plain steps">
          {w.steps.map((s) => (
            <li key={s.ratio}>
              <b>{s.lever}</b>
              <span className="sub">{s.ratio}: {fig(s.from)} to {fig(s.to)}, the median of healthy firms</span>
              <span>Risk after this change: {pct(s.score_after)}</span>
            </li>
          ))}
        </ol>
      )}
      <p className="note">Risk goes from {pct(w.start)} to {pct(w.end)} with these changes, applied in order. This is what the model associates with failure, not proof that the change would have saved the firm.</p>
      <h3>Failed firms it resembles</h3>
      <ul className="plain">{data.neighbours.map((n) => <li key={n.id}><a href={`#/cases/${n.id}`}>Firm {n.id}</a><span className="sub">distance {n.distance.toFixed(1)}</span></li>)}</ul>
      <h3>Consultant</h3>
      <Memo id={id} />
    </Block>
  )
}

function Benchmark({ id }: { id?: string }) {
  const [tick, setTick] = useState(0)
  const [kind, setKind] = useState<"failed" | "lookalike">("lookalike")
  const status = useApi<Status>("/cases/status", undefined, true, 0, tick)
  const state = status.data?.state ?? status.previousData?.state
  useEffect(() => {
    if (state !== "training") return
    const timer = window.setInterval(() => setTick((n) => n + 1), 2500)
    return () => window.clearInterval(timer)
  }, [state])
  const list = useApi<{ firms: Firm[] }>(`/cases?kind=${kind}&limit=40`, undefined, state === "ready")
  const m = status.data?.metrics ?? status.previousData?.metrics
  const selected = id !== undefined && /^\d+$/.test(id) ? Number(id) : undefined
  const start = () => api("/cases/start", {}).then(() => setTick((n) => n + 1))
  return (
    <div className="cases-page">
      {state === "none" && (
        <Block title="Load the public data" note="Downloads the UCI bankruptcy data for 6,819 Taiwan Stock Exchange firms (1999 to 2009, 220 failed) and trains the network. About a minute the first time.">
          <button className="chip" onClick={start}>Download and train</button>
        </Block>
      )}
      {state === "training" && <Block title="Training"><Loading what="Downloading and training the network" /></Block>}
      {state === "failed" && <Block title="Could not load"><p>The download or training failed. Check your internet connection, then try again.</p><button className="chip" onClick={start}>Try again</button></Block>}
      {state === "ready" && m && (
        <div className="case-grid">
          <div className="case-main">
            <div className="gl reveal in"><section className="block">
              <h2>How well it works</h2>
              <p className="note">Every firm is scored by a model that never saw it (5-fold cross validation), on {m.firms.toLocaleString()} firms and {m.ratios} ratios.</p>
              <ul className="plain metrics">
                <li><b>{m.network_auc.toFixed(2)}</b><span className="sub">network AUC. A simple logistic model gets {m.linear_auc.toFixed(2)}, so the network is not better.</span></li>
                <li><b>{Math.round(m.top5_failed_share * 100)}%</b><span className="sub">of failed firms sit in the riskiest 5% of the list</span></li>
                <li><b>{pct(m.base_rate, 1)}</b><span className="sub">of firms in the data failed</span></li>
              </ul>
            </section></div>
            <div className="gl gl-clear reveal in"><section className="block">
              <div className="chips" role="group" aria-label="List">
                <button aria-pressed={kind === "lookalike"} onClick={() => setKind("lookalike")}>Look-alikes</button>
                <button aria-pressed={kind === "failed"} onClick={() => setKind("failed")}>Failed firms</button>
              </div>
              <p className="note">{kind === "lookalike" ? "Firms that did not fail in the data but score closest to the ones that did." : "Firms that failed, with the model's out-of-sample score."}</p>
              {!list.data && <Loading />}
              <ul className="plain cases">
                {list.data?.firms.map((f) => (
                  <li key={f.id}><a className="mover" aria-current={selected === f.id} href={`#/cases/${f.id}`}>
                    <span><b>Firm {f.id}</b><span className="sub">{f.failed ? "failed" : "did not fail"}</span></span>
                    <span className="mover-num"><b>{pct(f.score)}</b><Share value={f.score} max={1} tone="coral" /></span>
                  </a></li>
                ))}
              </ul>
            </section></div>
          </div>
          <aside className="case-side">
            {selected !== undefined ? <Case id={selected} /> : <Block title="Pick a firm"><p>Select a firm to see what it resembles, what would lower its risk, and a consultant memo built from the research library.</p></Block>}
            <p className="note">Data: {m.source}. Firms are anonymous. {m.method}</p>
          </aside>
        </div>
      )}
    </div>
  )
}

interface Project { id: string; title: string; sector: string; has_doc: boolean; failure: number | null; success: number | null; band: Band | null; failed: string | null; language_index: number | null }
interface Analysis extends Project {
  story: Story | null
  language: (Signals & { index: number; tone: { net_tone: number } }) | null
  memo: { answer: string | null; mode: string; sources: Source[] }
}

const FIGURES: [string, string, boolean][] = [
  ["revenue", "Revenue", true], ["op_income", "Operating income", true], ["net_income", "Net income", true], ["assets", "Total assets", true],
  ["liab", "Total liabilities", true], ["cur_assets", "Current assets", true], ["cur_liab", "Current liabilities", true], ["cash", "Cash", true],
  ["equity", "Equity", true], ["cfo", "Operating cash flow", false], ["retained", "Retained earnings", false], ["interest_exp", "Interest expense", false],
  ["debt", "Total debt", false], ["receivables", "Receivables", false], ["inventory", "Inventory", false],
]

function Chance({ f }: { f: Project }) {
  if (f.failure == null) return <span className="sub">{f.language_index == null ? "No score yet" : `Distress language ${f.language_index}/100`}</span>
  return <span className="chance"><b className={f.band ? `band-${f.band}` : ""}>{pct(f.failure)} fail</b><span className="sub">{pct(1 - f.failure)} survive</span></span>
}

const BASIS = {
  company: "Figures come from this company's real annual reports at the SEC.",
  document: "Figures were read from the statements in your document. Check them against the original.",
  figures: "Figures are the ones you typed.",
}

function ProjectView({ id, onRemoved }: { id: string; onRemoved: () => void }) {
  const { data, status } = useApi<Analysis>(`/cases/files/${id}`)
  const { meta } = useMeta()
  if (status === "error") return <Failed what="Could not analyse this project." />
  if (!data) return <Loading what="Reading the document and scoring the company" />
  const s = data.story
  const last = s?.timeline[s.timeline.length - 1]
  const found = (data.language?.signals ?? []).filter((x) => x.sentences > 0).sort((x, y) => y.sentences - x.sentences)
  return (
    <>
      <a className="back" href="#/cases">All projects</a>
      <div className="intro">
        <h1>{data.title}</h1>
        <p>{[data.sector, s?.failed ? `Filed for bankruptcy on ${date(s.failed)}` : ""].filter(Boolean).join(". ") || "No sector chosen"}.</p>
      </div>
      <div className="main-col">
        {s && last ? (
          <div className="case-score">
            <b>{pct(last.probability)} fail, {pct(1 - last.probability)} survive</b>
            <span className="sub">Chance over the 24 months after {s.failed ? "its last report before the filing" : "the latest figures"}, against a usual {pct(s.base_rate, 1)}. {s.basis && BASIS[s.basis]}{s.basis === "company" && s.name.toLowerCase() !== data.title.toLowerCase() ? ` Matched to ${s.name}.` : ""}{meta?.synthetic ? " The model is still trained on made-up companies, so this is only an illustration." : ""}</span>
          </div>
        ) : <Block title="No percentages yet"><p>This document has no full set of statements, and its name does not match a company in the SEC data. Upload an annual report, name the project after a listed US company, or add the project again with its key figures.</p></Block>}
        {s && <StoryView s={s} />}
        {data.language && found.length > 0 && (
          <Block title="Warning language in your document">
            <ul className="plain">{found.map((x) => <li key={x.signal}><b>{x.signal}</b><span className="sub">{x.sentences} sentence{x.sentences === 1 ? "" : "s"}</span>{x.examples[0] && <blockquote>{x.examples[0]}</blockquote>}</li>)}</ul>
          </Block>
        )}
        {(data.memo.answer || data.memo.sources.length > 0) && (
          <Block title="What the research says">
            {data.memo.answer && <p className="answer">{data.memo.answer}</p>}
            <ol className="sources">{data.memo.sources.map((x, i) => (
              <li key={x.id}><span className="sub">[{i + 1}] {x.publisher}, {x.url ? <a href={x.url} target="_blank" rel="noreferrer">{x.doc}</a> : x.doc}</span><blockquote>{x.text}</blockquote></li>
            ))}</ol>
          </Block>
        )}
        <button className="chip add-project" onClick={() => { if (window.confirm(`Remove ${data.title} and its document?`)) api(`/cases/files/${id}/remove`, {}).then(onRemoved) }}>Remove this project</button>
      </div>
    </>
  )
}

function AddProject({ onAdded }: { onAdded: (id: string) => void }) {
  const { meta } = useMeta()
  const [open, setOpen] = useState(false)
  const [title, setTitle] = useState("")
  const [sector, setSector] = useState("")
  const [unit, setUnit] = useState("millions")
  const [link, setLink] = useState("")
  const [pasted, setPasted] = useState("")
  const [figures, setFigures] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  async function submit(file?: File) {
    setBusy(true); setError("")
    try {
      const filled = Object.fromEntries(Object.entries(figures).filter(([, v]) => v.trim() !== "").map(([k, v]) => [k, Number(v)]))
      const body: Record<string, unknown> = { title: title.trim() || file?.name.replace(/\.[^.]+$/, "") || "Untitled project", sector, unit }
      if (Object.keys(filled).length) body.figures = filled
      if (file) { body.name = file.name; body.data = await toBase64(file) } else if (link.trim()) body.url = link.trim(); else if (pasted.trim()) body.text = pasted
      const added = await api<{ id: string }>("/cases/file", body)
      setTitle(""); setLink(""); setPasted(""); setFigures({}); setOpen(false)
      onAdded(added.id)
    } catch (e) { setError(e instanceof Error ? e.message : "Could not add that.") }
    finally { setBusy(false) }
  }
  if (!open) return <button className="chip add-project" onClick={() => setOpen(true)}>Add a project</button>
  return (
    <div className="gl reveal in"><section className="block">
      <h2>Add a project</h2>
      <div className="form-grid">
        <label className="select"><span>Project name</span><input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Company or case name" /></label>
        <label className="select"><span>Sector</span>
          <select value={sector} onChange={(e) => setSector(e.target.value)}>
            <option value="">Choose a sector</option>
            {meta?.sectors.map((s) => <option key={s}>{s}</option>)}
            <option>Other</option>
          </select>
        </label>
      </div>
      <h3>Document</h3>
      <label className="drop">
        <span><b>Choose a file</b><span className="sub">PDF, HTML or text, up to 30 MB. Adds it right away.</span></span>
        <input type="file" accept=".pdf,.html,.htm,.txt,.md" disabled={busy} onChange={(e) => { const f = e.target.files?.[0]; if (f) submit(f); e.target.value = "" }} />
      </label>
      <input className="wide" value={link} onChange={(e) => setLink(e.target.value)} placeholder="Or paste a public link" aria-label="Public link" />
      <textarea className="wide" value={pasted} onChange={(e) => setPasted(e.target.value)} rows={4} placeholder="Or paste the text here" aria-label="Pasted text" />
      <details className="bench">
        <summary>Key figures for a failure percentage (optional)</summary>
        <label className="select"><span>Amounts are in</span>
          <select value={unit} onChange={(e) => setUnit(e.target.value)}>{["units", "thousands", "millions", "billions"].map((u) => <option key={u}>{u}</option>)}</select>
        </label>
        <div className="form-grid">
          {FIGURES.map(([key, label, required]) => (
            <label className="select" key={key}><span>{label}{required ? "" : " (optional)"}</span>
              <input inputMode="decimal" value={figures[key] ?? ""} onChange={(e) => setFigures({ ...figures, [key]: e.target.value })} />
            </label>
          ))}
        </div>
        <p className="note">The first nine are needed together. Take them from the annual report or the 10-K.</p>
      </details>
      <div className="form-actions">
        <button className="chip" disabled={busy || (!link.trim() && !pasted.trim() && !Object.keys(figures).length)} onClick={() => submit()}>Add project</button>
        <button className="chip" onClick={() => setOpen(false)}>Cancel</button>
      </div>
      {busy && <Loading what="Adding the project" />}
      {error && <Failed what={error} />}
    </section></div>
  )
}

export default function Cases({ id }: { id?: string }) {
  const { meta } = useMeta()
  const [tick, setTick] = useState(0)
  const [sector, setSector] = useState("")
  const [bench, setBench] = useState(false)
  const files = useApi<{ files: Project[] }>("/cases/files", undefined, true, 0, tick)
  const project = id !== undefined && /^[0-9a-f]{16}$/.test(id) ? id : undefined
  const shown = (files.data?.files ?? []).filter((f) => !sector || f.sector === sector)
  if (project) return <ProjectView id={project} onRemoved={() => { setTick((n) => n + 1); window.location.hash = "#/cases" }} />
  return (
    <div className="cases-page">
      <div className="intro">
        <h1>Your projects</h1>
        <p>Add a company's document, whether it went bankrupt or not. You get its chance of failing, graphs of what happened, what could happen next, and what would lower the risk.</p>
      </div>
      <div className="main-col">
        <AddProject onAdded={(newId) => { setTick((n) => n + 1); window.location.hash = `#/cases/${newId}` }} />
        <div className="gl gl-clear reveal in"><section className="block">
          <div className="list-head">
            <h2>Projects</h2>
            <label className="select"><span>Sector</span>
              <select value={sector} onChange={(e) => setSector(e.target.value)}>
                <option value="">All sectors</option>
                {meta?.sectors.map((s) => <option key={s}>{s}</option>)}
                <option>Other</option>
              </select>
            </label>
          </div>
          {files.status === "error" && <Failed what="Could not load your projects." />}
          {files.data && shown.length === 0 && <p className="status">{files.data.files.length ? "No project in this sector." : "No projects yet. Add one, or upload a PDF from docs/real-cases."}</p>}
          <ul className="plain cases">
            {shown.map((f) => (
              <li key={f.id}><a className="mover" href={`#/cases/${f.id}`}>
                <span><b>{f.title}</b><span className="sub">{f.sector || "No sector"}{f.failed ? `, went bankrupt ${date(f.failed)}` : ""}</span></span>
                <span className="mover-num"><Chance f={f} />{f.failure != null && <Share value={f.failure} max={1} tone="coral" />}</span>
              </a></li>
            ))}
          </ul>
        </section></div>
      </div>
      <details className="bench" open={bench || id !== undefined} onToggle={(e) => setBench((e.target as HTMLDetailsElement).open)}>
        <summary>Optional: public benchmark data (6,819 Taiwan firms)</summary>
        {(bench || id !== undefined) && <Benchmark id={id} />}
      </details>
    </div>
  )
}
