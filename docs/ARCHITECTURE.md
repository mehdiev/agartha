# Agartha architecture

Agartha is a financial-distress early-warning app. It scores companies on the chance of bankruptcy within 24 months, explains the score, and reads research to suggest what a company could do.

## Components

```mermaid
flowchart LR
  subgraph Sources
    SEC[SEC EDGAR filings]
    RSS[News feeds: Fed, EIA, BBC, Google News]
    PWC[PwC and peer research PDFs]
    USER[User projects: PDF, link, text, key figures]
    UCI[UCI Taiwan bankruptcy data]
  end
  subgraph App["web container: FastAPI + React"]
    ING[Ingest: edgar.py, news.py, rag.py, projects.py]
    DB[(SQLite: firms, filings, news, docs, meta)]
    MODEL[Distress model: logistic regression + Altman Z + Beneish M]
    NN[Benchmark network: 3 MLPs]
    RAG[RAG: BM25 + TF-IDF + rank fusion, optional Claude]
    API[REST API /api/v1]
    UI[React UI served from /]
    MET[/metrics/]
  end
  SEC --> ING
  RSS --> ING
  PWC --> ING
  USER --> ING
  UCI --> NN
  ING --> DB --> MODEL --> API
  DB --> RAG --> API
  NN --> API
  API --> UI
  MODEL -- params, metrics, model --> MLF[(MLflow tracking + registry)]
  NN -- metrics --> MLF
  API --> MET
  MET --> PROM[Prometheus] --> GRAF[Grafana dashboard]
```

| Service (compose) | Role | Port |
| --- | --- | --- |
| `web` | API and UI. Trains the model on first use, logs it to MLflow, exposes `/metrics`. | 8000 |
| `news` | Reads the feeds every 30 minutes into the same database. | none |
| `mlflow` | Experiment tracking UI and model registry. Reads the volume that `web` writes. | 5001 |
| `prometheus` | Scrapes `web:8000/metrics` every 15 s. | 9090 |
| `grafana` | Dashboard "Agartha: service and model", provisioned from `deploy/grafana`. | 3000 |

## Data flow

1. **Ingest.** `edgar.py` pulls company facts from SEC (needs `AGARTHA_EDGAR_CONTACT`). The loaded data is real: 491 bankruptcies and 265 active companies. `demo.py` can build a synthetic cohort for tests. `news.py` stores headlines, tags a sector and an event type, and refreshes on a timer. `rag.py` stores research documents.
2. **Features.** `ratios.py` turns each annual report into 13 model ratios plus Altman Z'' and Beneish M.
3. **Model.** `risk.py` fits a regularised logistic regression with balanced classes, then shifts the intercept back to the true base rate so the output is a probability. Validation is walk-forward: for each test year, train only on filings old enough that their outcome is known.
4. **Explain.** Each score comes with the ratios that pushed it up, and `actions.py` re-scores the firm after standard fixes (liquidity buffer, less leverage, refinancing, margin repair).
5. **Research.** `rag.py` retrieves PwC and peer passages for a company or project. With `ANTHROPIC_API_KEY` set, Claude writes the plan from those passages; without it the app shows the passages.
6. **Projects.** `projects.py` lets a user add a company by document and key figures. With figures it gets a failure % (and survive % = 100 − failure %); a document alone gets a distress-language index.

## MLflow

- **When:** once per dataset version, right after the model trains (`risk.get_model` calls `tracking.in_background`). The Taiwan benchmark logs when it finishes training.
- **What:** parameters (model type, C, horizon, validation method, data source), metrics (AUC, Altman-only AUC, PR-AUC, Brier, recall in the top decile, base rate, firm and filing counts), the AUC per test year as a time series, `coefficients.json`, `validation.json`, and the fitted pipeline.
- **Registry:** the pipeline is registered as `agartha-distress`; each retrain adds a version.
- **Where:** `.agartha/mlflow.db` (SQLite) and `.agartha/mlartifacts/`. Set `MLFLOW_TRACKING_URI` to log to a server instead; set `AGARTHA_MLFLOW=0` to turn it off.
- **Safety:** tracking runs in a background thread and swallows errors, so a tracking failure never breaks scoring.
- **View:** `docker compose up mlflow` then open http://127.0.0.1:5001, or locally `mlflow ui --port 5001 --backend-store-uri sqlite:///.agartha/mlflow.db`.

## Grafana and Prometheus

`metrics.py` exposes `/metrics` in Prometheus format.

| Metric | Meaning |
| --- | --- |
| `agartha_http_requests_total{method,route,status}` | Requests, by route template, so `/companies/{cik}` is one series |
| `agartha_http_request_seconds` | Latency histogram per route |
| `agartha_model_loaded`, `agartha_model_auc`, `agartha_model_auc_altman_only`, `agartha_model_pr_auc`, `agartha_model_brier`, `agartha_model_recall_top_decile`, `agartha_model_base_rate` | The loaded model's validation |
| `agartha_firms{status}` | Active and failed firms in the model |
| `agartha_news_items`, `agartha_news_age_seconds` | Headline count and seconds since the last feed read |
| `agartha_library_docs`, `agartha_library_words`, `agartha_projects` | Research library and projects |

A scrape reads only what is already loaded and cheap counts from SQLite; it never trains a model. `/metrics` has no login, so keep it on a private network (compose binds every port to 127.0.0.1).

The dashboard has stat tiles for the model (AUC against the Altman baseline, Brier, recall in the top decile), news freshness, request rate and p95 latency per route, 5xx errors, and firm and document counts.

## Pipelines and deployment

- **Evaluation pipeline:** `pipeline.py` validates the data (Pandera), evaluates the model and writes the Evidently drift report. DVC (`dvc.yaml`) and Prefect (`flows.py`) both call it. It never changes the served model.
- **Feature store:** `feature_repo/` defines the 13 ratios in Feast, with current values and values as known on a past date. The app still computes its own ratios.
- **Kubernetes:** `deploy/k8s/` runs the same five services. Each has one replica, because SQLite allows one writer.
- **Terraform:** `deploy/terraform/` creates a local kind cluster, loads the image and applies those files.
- **CI:** `.github/workflows/ci.yml` tests the backend, builds the pages, starts the image and checks the Kubernetes and Terraform files. Deployment stays manual.

## Design choices a reviewer may ask about

- **Why logistic regression, not a neural network?** On the Taiwan benchmark three MLPs reach AUC 0.932 against 0.935 for logistic regression, so the network does not earn its complexity. The network stays as a documented benchmark.
- **Why SQLite?** One writer, small data, zero setup. Move to Postgres if more than one web process writes.
- **Why walk-forward validation?** Random splits leak the future into training and overstate AUC.
- **What is the limit?** Annual reports come once a year, so the model sees slow decline and misses sudden shocks. On real SEC data (walk-forward) its AUC is 0.82 against 0.78 for Altman Z'', and 63% of failures land in the riskiest tenth. The rest are missed. Survivors are sampled and weighted back up, so the usual rate of about 2% is an estimate.
- **Security.** Request bodies are capped (2 MB, 42 MB for uploads), fetching a user link is guarded against SSRF, and the EDGAR contact comes from the environment, never from code.

## Run

```
docker compose up --build         # app :8000, MLflow :5001, Prometheus :9090, Grafana :3000
```

Usual way on Windows: `powershell -ExecutionPolicy Bypass -File .\run.ps1`. It starts MLflow and the app directly, and Prometheus and Grafana in Docker.
