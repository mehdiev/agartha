import { useApi } from "./useApi"
import { Block, Failed, Loading, num, pct, useMeta } from "./ui"

interface Service { url: string; up: boolean }

export default function Monitor() {
  const { meta } = useMeta()
  const { data, status } = useApi<{ grafana: Service; mlflow: Service }>("/monitor")
  const v = meta?.validation
  return (
    <>
      <div className="intro">
        <h1>How the system is doing</h1>
        <p>MLflow keeps every trained model and its scores. Grafana shows the live app: requests, speed, errors, model quality and news freshness.</p>
      </div>
      <div className="main-col">
        {status === "error" && <Failed what="Could not check the monitoring tools." />}
        {!data && status !== "error" && <Loading what="Checking MLflow and Grafana" />}
        {v?.available && (
          <Block title="The model now" note={`Tested year by year on ${v.test_rows?.toLocaleString("en")} reports, with ${v.test_failures} failures, always trained on earlier years only.`}>
            <table className="table-plain"><tbody>
              <tr><th scope="row">AUC (0.5 is a coin toss, 1 is perfect)</th><td>{num(v.auc)}</td></tr>
              <tr><th scope="row">AUC of the textbook Altman Z'' score</th><td>{num(v.auc_altman_only)}</td></tr>
              <tr><th scope="row">Failures caught in the riskiest tenth</th><td>{pct(v.recall_top_decile)}</td></tr>
              <tr><th scope="row">Usual chance of failing within 24 months</th><td>{pct(v.base_rate, 1)}</td></tr>
            </tbody></table>
            {data?.mlflow.up ? <p><a className="link" href={data.mlflow.url} target="_blank" rel="noreferrer">Open the model runs in MLflow</a></p>
              : data && <p className="status">MLflow is not running. Start it with <code>powershell -ExecutionPolicy Bypass -File .\run.ps1</code>.</p>}
          </Block>
        )}
        {data && (
          <Block title="Live dashboard">
            {data.grafana.up ? <>
              <iframe className="grafana" title="Grafana dashboard" src={`${data.grafana.url}/d/agartha/agartha?kiosk&theme=dark&refresh=15s`} />
              <p><a className="link" href={`${data.grafana.url}/d/agartha/agartha`} target="_blank" rel="noreferrer">Open in Grafana</a></p>
            </> : <p className="status">Grafana is not running. Open Docker Desktop, then run <code>powershell -ExecutionPolicy Bypass -File .\run.ps1</code>.</p>}
          </Block>
        )}
      </div>
    </>
  )
}
