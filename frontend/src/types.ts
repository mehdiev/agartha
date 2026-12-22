export type Band = "low" | "watch" | "elevated" | "high"

export interface Validation {
  available: boolean
  auc?: number
  auc_altman_only?: number
  pr_auc?: number
  base_rate?: number
  brier?: number
  recall_top_decile?: number
  per_year?: { year: number; auc: number; failures: number }[]
  test_rows?: number
  test_failures?: number
}

export interface Meta {
  source: string
  synthetic: boolean
  disclaimer: string
  edgar_contact_set: boolean
  news_last_run: string | null
  feeds: { feed: string; status: string; at: string | null; needs_contact: boolean }[]
  events: Record<string, string>
  sectors: string[]
  ready: boolean
  firms?: number
  failed?: number
  filings?: number
  base_rate?: number
  horizon_months?: number
  validation?: Validation
}

export interface Row {
  cik: string
  name: string
  ticker: string | null
  sector: string
  size: string
  period: string
  probability: number
  band: Band
  altman_z: number | null
  zone: string
}

export interface Driver { key: string; label: string; value: number | null; contribution: number }
export interface NewsItem { id: string; published: string; source: string; title: string; link: string; summary: string; event: string; sectors: string[]; ciks: string[] }
export interface Shock { revenue_pct: number; cost_pct: number; rate_bp: number; supply_days: number }
export interface Effect { event: string; channel: string; probability_before: number; probability_after: number; delta: number; breaches: string[]; shock: Shock }
export interface PeerMetric { key: string; label: string; higher_is_better: boolean; value: number | null; survivor_median: number | null; failed_median: number | null; percentile: number | null }

export interface Company {
  firm: { cik: string; name: string; ticker: string | null; sector: string; size: string; failed: string | null }
  asof: { period: string; filed: string }
  probability: number
  base_rate: number
  band: Band
  horizon_months: number
  altman: { z: number | null; zone: string }
  beneish: { m: number | null; flag: boolean }
  drivers: Driver[]
  history: { year: number; probability: number; z: number | null }[]
  peers: { sector: string; size: string; survivors: number; failed: number; metrics: PeerMetric[] } | null
  similar_failures: { cik: string; name: string; sector: string; failed: string; distance: number; matched: string[] }[]
  actions: { title: string; why: string; probability_before: number; probability_after: number }[]
  news: { items: NewsItem[]; effects: Effect[] }
}

export interface StressResult {
  before: Record<string, number | null>
  after: Record<string, number | null>
  band_after: Band
  zone_after: string
  breaches: string[]
  cash_runway_months: number | null
}

export interface Failures {
  count: number
  warned: number
  patterns: { sign: string; failed_share: number | null; survivor_share: number | null; lift: number | null }[]
  firms: { cik: string; name: string; sector: string; failed: string; filings: number; months_early_warning: number | null; last_probability: number }[]
}

export interface StoryPoint {
  label: string; filed?: string; probability: number; fixed: number; then: number | null; months_before: number | null
  z: number | null; current_ratio: number | null; liab_assets: number | null; op_margin: number | null; signs: string[]
  revenue: number | null; op_income: number | null; net_income: number | null; cash: number | null; debt: number | null; cfo: number | null; liab: number | null; assets: number | null
}
export interface Story {
  cik: string | null; name: string; sector: string; failed: string | null; base_rate: number; basis?: "figures" | "company" | "document"
  timeline: StoryPoint[]; flag: StoryPoint | null; decision: string | null
  plan: { title: string; why: string; probability_before: number; probability_after: number }[]
  scenarios: { name: string; kind: "now" | "shock" | "fix"; probability: number }[]
  drivers: Driver[]
}
export interface FilingWords {
  notice: { url: string; sentences: string[] } | null
  report: { url: string; filed: string; period: string; read: number; causal: number; negative: number; reasons: { text: string; sentiment: string | null }[] } | null
}

export interface Signals {
  words: number
  signals: { signal: string; sentences: number; per_10k_words: number; previous: number | null; examples: string[] }[]
  new_language?: { added: { text: string }[] }
}

export interface LibraryDoc { id: string; title: string; publisher: string; url: string; added: string; words: number }
export interface Library { docs: LibraryDoc[]; generative: boolean; seed: string[] }
export interface Answer {
  answer: string | null
  mode: "claude" | "extract" | "none" | "empty"
  sources: { id: string; doc: string; publisher: string; url: string; text: string }[]
}
