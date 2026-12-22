import { Block, Loading, num, pct, useMeta } from "./ui"

export default function Method() {
  const { meta } = useMeta()
  if (!meta) return <Loading />
  const v = meta.validation
  return (
    <>
      <div className="intro">
        <h1>How the scores work</h1>
        <p>What is measured, how it was checked, and where it stops being reliable.</p>
      </div>
      <Block title="Data">
        <p>Source: <b>{meta.source === "sec" ? "SEC EDGAR annual reports (10-K) and Item 1.03 bankruptcy filings" : meta.source === "synthetic" ? "synthetic demo companies, not real" : "none loaded"}</b>.
          {meta.firms != null && ` ${meta.firms} companies, ${meta.failed} of them failed, ${meta.filings} annual reports.`}</p>
        <p>Each ratio uses the value first reported for that year, so later restatements cannot leak hindsight. Banks and insurers are left out: their balance sheets break ratios built for operating companies.</p>
        <p>To load real filings, set your own contact string (the SEC requires one) and run the ingest. It takes a few minutes and caches what it downloads:</p>
        <pre className="code">{`set AGARTHA_EDGAR_CONTACT=Your Name you@example.com
python -m agartha.jobs ingest --active 400`}</pre>
      </Block>
      <Block title="Model">
        <p>Target: the company files for bankruptcy within {meta.horizon_months ?? 24} months after an annual report is filed. Model: logistic regression on 13 standardised ratios covering liquidity, leverage, interest cover, profitability, cash flow, growth and size. It is chosen because every number can be traced to a ratio. Failures are rare, so training weights them up, then the probabilities are shifted back to the real base rate.</p>
        <p>Altman Z'' (distress below 1.1, safe above 2.6) and Beneish M (flag above -1.78) are shown beside it as the classic cross-checks.</p>
      </Block>
      <Block title="Checking it" note="Walk-forward: each test year is scored by a model trained only on reports whose outcome was already known before that year began.">
        {v?.available ? <>
          <table className="table-plain">
            <tbody>
              <tr><th scope="row">Ranking quality (AUC), this model</th><td>{num(v.auc, 3)}</td></tr>
              <tr><th scope="row">Ranking quality (AUC), Altman Z'' alone</th><td>{num(v.auc_altman_only, 3)}</td></tr>
              <tr><th scope="row">Precision-recall area</th><td>{num(v.pr_auc, 3)} against a base rate of {pct(v.base_rate, 1)}</td></tr>
              <tr><th scope="row">Failures caught in the top 10% of scores</th><td>{pct(v.recall_top_decile)}</td></tr>
              <tr><th scope="row">Brier score (lower is better)</th><td>{num(v.brier, 4)}</td></tr>
              <tr><th scope="row">Test set</th><td>{v.test_rows} reports, {v.test_failures} followed by bankruptcy</td></tr>
            </tbody>
          </table>
          <table className="table-plain">
            <thead><tr><th>Test year</th><th>AUC</th><th>Failures</th></tr></thead>
            <tbody>{v.per_year?.map((y) => <tr key={y.year}><th scope="row">{y.year}</th><td>{num(y.auc, 3)}</td><td>{y.failures}</td></tr>)}</tbody>
          </table>
          {meta.synthetic && <p className="status status-error">On synthetic data these numbers only prove the pipeline runs: the generator and the model share assumptions.</p>}
        </> : <p className="status">Not enough failures to validate yet.</p>}
      </Block>
      <Block title="News impact">
        <p>Feeds are fetched on a schedule, deduplicated by headline, timestamped, then tagged with an event type and sectors by keyword rules, and matched to company names. An event is turned into a shock for each sector, such as costs up 8% for transport on a fuel spike, and the company is re-scored. The change in distress probability is the impact.</p>
        <p>The shock sizes are stated assumptions kept in one table in the code, not measured effects. Keyword tagging misses negation and non-English stories. Treat the news layer as a prompt to look at a balance sheet, never as a forecast.</p>
        <pre className="code">python -m agartha.jobs news --every 30</pre>
      </Block>
      <Block title="Limits">
        <p>Few companies fail, so any estimate is noisy and the ranking matters more than the exact percentage. A low score does not mean safe: fraud, a sudden lawsuit or a market panic can bypass the ratios. The model reads annual reports that are up to a year old. This is a statistical aid for asking better questions, not investment advice.</p>
      </Block>
    </>
  )
}
