import { useState, type FormEvent } from "react"
import { api } from "./api"
import { Block, toBase64 } from "./ui"
import type { Answer } from "./types"

const IDEAS = [
  "What warning signs should a board watch for?",
  "Why are smaller companies failing more often?",
  "How is private credit changing insolvencies?",
  "Which sectors are under the most pressure?",
]
const DOC_IDEAS = ["What happened?", "Why did sales or profit fall?", "How much debt is there?", "What are the biggest risks?"]

// Turns "[1]" in an answer into a link to the matching passage.
function Cited({ text }: { text: string }) {
  const open = (n: string) => {
    const source = document.getElementById(`src-${n}`)
    source?.closest("details")?.setAttribute("open", "")
    source?.scrollIntoView({ behavior: "smooth", block: "center" })
  }
  return <>{text.split(/(\[\d+\])/g).map((part, i) => /^\[\d+\]$/.test(part) ? <button key={i} type="button" className="cite" aria-label={`Source ${part.slice(1, -1)}`} onClick={() => open(part.slice(1, -1))}>{part}</button> : part)}</>
}

export default function Ask() {
  const [q, setQ] = useState("")
  const [pasted, setPasted] = useState("")
  const [file, setFile] = useState<File>()
  const [answer, setAnswer] = useState<Answer>()
  const [asked, setAsked] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const hasDoc = Boolean(file || pasted.trim())
  async function ask(question: string) {
    setQ(question); setBusy(true); setError("")
    try {
      const body: Record<string, unknown> = { question }
      if (file) { body.name = file.name; body.data = await toBase64(file) } else if (pasted.trim()) body.text = pasted
      setAnswer(await api<Answer>("/ask", body)); setAsked(question)
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  const submit = (e: FormEvent) => { e.preventDefault(); if (q.trim().length >= 3) ask(q.trim()) }
  return (
    <>
      <section className="hero hero-slim">
        <h1>Ask a question</h1>
        <form className="ask-box" onSubmit={submit}>
          <div className="glow-field">
            <input value={q} onChange={(e) => setQ(e.target.value)} maxLength={500} aria-label="Question" placeholder={hasDoc ? "Ask about your document" : "Ask about distress, insolvency or credit"} />
            <button className="cta" type="submit" disabled={busy || q.trim().length < 3}>{busy ? "Reading" : "Ask"}</button>
          </div>
          {file ? <p className="attached"><span>{file.name}</span><button type="button" className="chip" onClick={() => setFile(undefined)}>Remove</button></p> : <>
            <textarea value={pasted} onChange={(e) => setPasted(e.target.value)} rows={pasted ? 6 : 3} aria-label="Document to ask about" placeholder="Paste a document here to ask about it" />
            <label className="attach chip"><span>Or choose a PDF, web page or text file</span><input type="file" accept=".pdf,.html,.htm,.txt,.md" onChange={(e) => { setFile(e.target.files?.[0]); e.target.value = "" }} /></label>
          </>}
        </form>
        <div className="ideas">{(hasDoc ? DOC_IDEAS : IDEAS).map((idea) => <button key={idea} type="button" className="pill" onClick={() => ask(idea)} disabled={busy}>{idea}</button>)}</div>
      </section>
      <div className="main-col" aria-live="polite">
        {error && <p className="status status-error" role="alert">{error}</p>}
        {answer && (
          <Block title={asked}>
            {answer.answer && answer.answer.split("\n\n").map((p) => <p key={p} className="answer"><Cited text={p} /></p>)}
            {answer.sources.length > 0 && (
              <details className="bench"><summary>Where this comes from</summary>
                <ol className="sources">{answer.sources.map((s, i) => (
                  <li key={s.id} id={`src-${i + 1}`}>
                    <span className="sub"><b>{s.id}</b> {s.publisher}, {s.url ? <a href={s.url} target="_blank" rel="noreferrer">{s.doc}</a> : s.doc}</span>
                    <blockquote>{s.text}</blockquote>
                  </li>
                ))}</ol>
              </details>
            )}
          </Block>
        )}
      </div>
    </>
  )
}
