# Agartha

Financial distress post-mortems and early warning from public filings. It is a risk tool, not a stock predictor.

- **Post-mortems.** Which warning signs showed up 12 to 36 months before companies filed for bankruptcy.
- **Early warning.** Each active company gets a distress probability, an explanation, a peer comparison, a stress test and risk-reduction options.
- **News impact.** Free public feeds are ingested daily, tagged by event type and sector, and turned into a change in each company's modelled distress risk. No price forecasts.

By Youssef Ghalab and Mehdi Bakour. [Project report (PDF, French)](livrables/Agartha-rapport.pdf) · [Presentation (PDF, French)](livrables/Agartha-presentation.pdf) · [Mac installation guide (PDF, French)](livrables/Agartha-installation-Mac.pdf) · [Architecture](docs/ARCHITECTURE.md)

## What you need

| | With Docker (Mac, Windows, Linux) | Windows, without building in Docker |
|---|---|---|
| Install | [Git](https://git-scm.com/downloads) and [Docker Desktop](https://www.docker.com/products/docker-desktop/) | [Git](https://git-scm.com/downloads), [Python](https://www.python.org/downloads/) 3.11 or newer, [Node.js](https://nodejs.org) 22.12 or newer. Docker Desktop is optional: without it only Grafana and Prometheus are off |
| Free ports | 8000, 5001, 3000, 9090 | the same |
| Internet | for the first build, and for news | the same |

On a Mac, choose the "Apple Silicon" Docker Desktop for an M1 or newer chip, and "Intel" otherwise. Keep a few GB of disk free for the Docker images.

The real company data is in the repository, so there is nothing to import. No account or key is needed.

## Install and start

**1. Get the project.** In a terminal (PowerShell on Windows):

```
git clone https://github.com/mehdiev/agartha.git
cd agartha
```

Already cloned? Run `git pull` in the folder to get the latest version.

**2. Start it, one of two ways.**

With Docker, on any computer. Open Docker Desktop, wait until it says it is running, then:

```
docker compose up --build
```

On Windows, without building in Docker:

```powershell
powershell -ExecutionPolicy Bypass -File .\run.ps1
```

The first start takes several minutes with Docker, and can take 10 to 15 minutes with `run.ps1`. Later starts are fast. Leave the terminal open.

**3. Open the pages.**

| Page | Address |
|---|---|
| App | http://localhost:8000 |
| API documentation | http://localhost:8000/docs |
| MLflow, the model runs | http://localhost:5001 |
| Grafana, the live dashboard | http://localhost:3000 |
| Prometheus, the raw measurements | http://localhost:9090 |

The first page takes a few seconds because the model trains then. News and the research papers for Ask download by themselves in the first minutes.

**4. Stop it.** Press Ctrl+C in the terminal. After `run.ps1`, `docker compose stop` also stops Grafana and Prometheus. To delete the containers and the data they saved: `docker compose down -v`.

## Use the app

| Tab | What to do |
|---|---|
| Firms | Search a company or pick one from the list, sorted by risk. Its page shows the score, the reasons, its peers and a stress test: click "Demand falls 10%" or move the sliders |
| Cases | Add a company's annual report as a PDF and get its risk (see below) |
| Failures | Pick a bankrupt company to see which warning signs came first |
| News | Click "Who is most exposed" under a headline to see the companies it could hurt most |
| Ask | Type a question. The answer comes from research papers, or from a document you add |
| Monitor | Check the model's quality, its versions and the state of the services |

To try Cases, click "Add a project" and choose one of these real annual reports from `docs/fichiers-test/`. Type the name exactly: it is used to find the company's official figures.

| File | Name | Sector | Expected risk |
|---|---|---|---|
| `NVIDIA-10-K.pdf` | NVIDIA | Technology | 0.04%, low |
| `Big-Lots-10-K.pdf` | Big Lots | Retail | 10.8%, elevated |
| `Fisker-10-K.pdf` | Fisker | Manufacturing | 19.0%, high |

`docs/real-cases/` holds 17 more PDFs about well-known bankruptcies.

### Optional settings

Everything above works without this. Copy `.env.example` to `.env`, fill in what you want, and restart. Git ignores `.env`: never commit it.

- `AGARTHA_EDGAR_CONTACT`, your name and email, lets the app read more SEC filings, such as the bankruptcy notices on the Failures pages. The SEC asks for it.
- `ANTHROPIC_API_KEY` lets Claude write the answers in Ask. Without it, Ask shows the matching passages.

### If something goes wrong

| Problem | Fix |
|---|---|
| `Cannot connect to the Docker daemon` or `failed to connect to the docker API` | Docker Desktop is closed. Open it, wait until it is running, then try again |
| `port is already allocated`, or `Port 8000 is already in use` | Another program, or another copy of Agartha, uses that port. Close it, then try again |
| Docker Desktop shows "There was a problem with WSL" (Windows) | Restart the computer, then open Docker Desktop. If it comes back, run `wsl --update` |
| The page does not open | Wait a minute, then reload |
| Some news feeds are missing | Normal without `AGARTHA_EDGAR_CONTACT`: the SEC feeds need it |
| Prometheus shows one of its two targets as down | Normal: one is for Docker, the other for `run.ps1`. Only the one you use is up |

## Data

### Refresh the real data

`data/companies.sqlite3` holds 756 real companies, 491 of which filed a bankruptcy notice. The first start copies it to `.agartha/`. Companies come from SEC EDGAR: every bankruptcy notice (8-K Item 1.03) since 2011, and a sample of listed companies. The SEC requires every client to identify itself, so put your own contact in the git-ignored `.env` file as `AGARTHA_EDGAR_CONTACT`. Agartha never invents one.

```powershell
$env:PYTHONPATH="backend"
.\.venv\Scripts\python -m agartha.jobs ingest --active 600
```

Banks and insurers are left out, and so are companies with fewer than two usable annual reports. All failures are kept but survivors are sampled, so survivors are weighted back up when the usual failure rate is computed.

## DevOps tools

| Tool | Where | Command |
|---|---|---|
| Poetry, pytest | `backend/pyproject.toml` | `cd backend && poetry install && poetry run pytest` |
| Pandera | `schemas.py`, checked before every training | |
| GitHub Actions | `.github/workflows/ci.yml` | runs on push: tests, page build, image start, Kubernetes and Terraform checks |
| DVC, local storage | `dvc.yaml`, `.dvc/config` | `dvc repro`, then `dvc push` |
| Evidently | `pipeline.py` | writes `reports/drift.html` during `dvc repro` |
| Prefect | `flows.py` | `cd backend && python -m agartha.flows` |
| Feast | `feature_repo/` | `python feature_repo/run.py`, after `dvc repro` |
| Kubernetes, Terraform, kind | `deploy/k8s/`, `deploy/terraform/` | below |

Run the DVC, Prefect and Feast commands inside the Poetry environment (`cd backend && poetry env activate` prints how to enter it).

A local Kubernetes cluster with the same five services and the same addresses. Stop Docker Compose first. Needs Docker, [kind](https://kind.sigs.k8s.io), kubectl and [Terraform](https://developer.hashicorp.com/terraform/install).

```
docker build -t agartha:local .
cd deploy/terraform
terraform init
terraform apply
kubectl --kubeconfig kubeconfig -n agartha get pods
terraform destroy
```

After a code change, rebuild the image and run `terraform apply -replace=terraform_data.app`.

## Architecture

| Module | Job |
|---|---|
| `store.py` | SQLite: firms, annual filings (19 raw items), news, meta |
| `edgar.py` | Failed-firm cohort (8-K Item 1.03), active sample, XBRL financials, SIC to sector |
| `ratios.py` | 13 model ratios, Altman Z'', Beneish M |
| `risk.py` | Dataset, logistic model, walk-forward validation, explanations |
| `filings.py` | The bankruptcy notice and what management blamed, quoted from the filings |
| `peers.py` | Sector and size peer medians, similar failures, warning-sign patterns, post-mortem timelines |
| `actions.py` | Stress test, mitigation options re-scored through the model |
| `news.py` | Feed fetch, dedupe, tagging, SEC 8-K parsing |
| `impact.py` | Event type by sector shock table, exposure ranking |
| `rag.py` | Research library (PwC and peer papers), passage search, cited answers |
| `text.py` | Going-concern and liquidity language, year-over-year text diff |
| `security.py` | Tokens, API keys, rate limit, quota, audit log, headers |
| `api.py`, `main.py` | FastAPI under `/api/v1`, serves `frontend/dist` |
| `jobs.py` | CLI: `demo`, `ingest`, `news` |

Frontend: React 19, Vite, recharts, and the Glisse liquid-glass library. Glass is used only on the tab bar and the summary panel; all text sits on solid surfaces.

## Model

- **Target:** bankruptcy filing within 24 months after a 10-K is filed. Features are only what was known at the filing date, using first-reported values so restatements cannot leak hindsight.
- **Features:** current, cash and interest-cover ratios, working capital, leverage, cash flow to liabilities, ROA, margin, growth, year-over-year changes, log size.
- **Model:** L2 logistic regression (`C=0.3`, balanced class weights) on median-imputed ratios, each turned into its rank among all reports. Real filings have heavy tails; ranks raised walk-forward AUC from 0.79 to 0.82. The intercept is shifted by `logit(base_rate)` to restore the true prior.
- **Validation:** walk-forward by filing year. Training rows are only those whose 24-month outcome was known before the test year. Reported: AUC, AUC of Altman Z'' alone, PR-AUC, Brier score, recall in the top decile, per-year AUC.
- **Explanation:** per-feature contribution `coef * (rank - mean rank)`.
- **Bands:** probability against the base rate: low under 1x, watch 1 to 3x, elevated 3 to 8x, high over 8x.
- **Stress test:** 50% of costs vary with revenue, 50% of debt floats, tax 21%. Inputs are revenue %, cost %, rate bp and extra inventory days.

## News pipeline

Feeds: SEC 8-K Atom, SEC press, Fed, EIA, BBC Business, three Google News RSS queries. Conditional GET (ETag, Last-Modified), at most one request per second per host, retry with back-off on 429 and 5xx. A failed feed is skipped and shown in the UI. Items are deduplicated by a hash of the normalised title, timestamps are clamped to now, 60-day retention. Event types: supply chain, commodity, macro and rates, regulatory and legal, demand. SEC 8-K Items 1.03, 2.04, 3.01 and 4.02 are marked as distress.

Impact: each event type has an assumed shock per sector (`impact.SHOCKS`). A company is re-scored under that shock; the change in probability is the impact. The sizes are stated assumptions, not measured effects.

## Research library (RAG)

Papers from PwC, Allianz Trade and other firms that publish on insolvency and credit are stored as text, split into passages and searched with BM25 plus TF-IDF. The Ask page returns the best passages with their source, and a written answer with `[n]` citations when `ANTHROPIC_API_KEY` is set (only the question and retrieved passages are sent).

```powershell
python -m agartha.jobs docs                      # the built-in PwC and peer list
python -m agartha.jobs docs https://example.com/paper.pdf
```

On the Ask page you can also paste or choose one document; the answer then comes only from it, and it is not stored. Links must be public http(s) addresses; private and local addresses are refused. Scanned PDFs have no text layer and are rejected.

## Real cases (public bankruptcy data)

The Cases tab uses the UCI "Taiwanese Bankruptcy Prediction" data: 6,819 listed firms (1999 to 2009), 220 failed, 94 usable ratios, firms anonymous. `POST /api/v1/cases/start` (or the button) downloads it into `.agartha/` and trains three small neural networks (32-16) on quantile-normalised ratios, with failed firms oversampled and the probability shifted back to the true base rate. Every score shown is out-of-fold from 5-fold cross validation. A logistic model is reported beside it: the network does not beat it (AUC 0.93 for both).

- **Look-alikes:** firms that did not fail in the data but score closest to the ones that did.
- **What could have changed it:** a greedy search sets one ratio at a time to the median of healthy firms and keeps the change that lowers the score most, skipping near-duplicate ratios. It shows what the model associates with failure, not proof of cause.
- **Consultant:** `GET /api/v1/cases/{id}/consult` retrieves library passages for each change and, with `ANTHROPIC_API_KEY`, has Claude write the memo. Without a key it returns the passages. Memos are cached per firm.

## Live news

The server re-reads the free feeds every `AGARTHA_NEWS_MINUTES` minutes (default 15, 0 turns it off) while it runs, and the News page reloads the stored list every minute. `python -m agartha.jobs news --every 30` does the same without the server.

## Tests

```powershell
$env:PYTHONPATH="backend"
.\.venv\Scripts\python -W ignore -m unittest discover -s backend/tests
```

40 tests: ratios, case network and what-if, label leakage, walk-forward, calibration, stress, news parsing and dedupe, EDGAR parsing, library answers, API routes.

## Limits

- The synthetic demo cohort comes from a generator that shares assumptions with the model, so its validation scores are circular. They only prove the pipeline runs.
- The "with the fixes" lines show what the model links to lower risk. They are not proof that a company would have survived.
- A company counts as failed when it filed an SEC bankruptcy notice (8-K Item 1.03). Some notices are about a subsidiary only, so the parent company may still be running. Read the linked notice before drawing a conclusion about a company.
- Few firms fail, so probabilities are noisy; the ranking matters more than the exact figure.
- Keyword news tagging misses negation and non-English stories.
- Not investment advice.

## MVP roadmap

1. Add text features (going-concern language) to the model, not only the side panel.
2. Add a gradient-boosted challenger and calibration plots.
3. Alerts when a watched company's band changes.

## Architecture, MLflow and Grafana

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the diagram, data flow and design choices.

- **MLflow.** Each trained model is logged once per dataset version: parameters, walk-forward metrics, coefficients and the pipeline, registered as `agartha-distress`. `docker compose up mlflow` serves the UI on http://127.0.0.1:5001.
- **Prometheus and Grafana.** The app exposes `/metrics`. `docker compose up` starts Prometheus (9090) and Grafana (3000) with the dashboard "Agartha: service and model" already loaded. Grafana opens read-only without login; the admin password is `GRAFANA_ADMIN_PASSWORD` (default `agartha-local`, change it on a shared machine).
- **Projects.** Cases takes a company with a sector, a document and optional key figures, and returns failure and survive percentages. `docs/real-cases/` holds 17 real-bankruptcy PDFs across sectors to upload.
- **Sectors.** The demo cohort covers 15 sectors.
