"""HTTP routes. Everything is read-only except loading data and refreshing news; the two POST computations change no state."""
import base64
import functools
import os
from typing import Annotated, Literal

import httpx
import pandas as pd
from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import actions, cases, causal, demo, edgar, filings, impact, news, peers, projects, rag, reasons, registry, risk, store, text
from .ratios import LABELS, zone

router = APIRouter(prefix="/api/v1")
Cik = Annotated[str, StringConstraints(pattern=r"^\d{6,10}$")]
DISCLAIMER = ("Statistical risk estimates from public filings and headlines, not investment advice and not a price forecast. "
              "News impact uses stated sector assumptions, not measured effects.")


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StressRequest(Body):
    cik: Cik
    revenue_pct: Annotated[float, Field(ge=-0.6, le=0.6)] = 0.0
    cost_pct: Annotated[float, Field(ge=-0.3, le=0.6)] = 0.0
    rate_bp: Annotated[float, Field(ge=-200, le=600)] = 0.0
    supply_days: Annotated[float, Field(ge=0, le=120)] = 0.0


class SignalsRequest(Body):
    text: Annotated[str, StringConstraints(min_length=40, max_length=600_000)]
    prior_text: Annotated[str, StringConstraints(max_length=600_000)] | None = None


class AskRequest(Body):
    question: Annotated[str, StringConstraints(min_length=3, max_length=500, strip_whitespace=True)]
    name: Annotated[str, StringConstraints(max_length=200)] | None = None
    data: Annotated[str, StringConstraints(max_length=41_000_000)] | None = None
    text: Annotated[str, StringConstraints(max_length=3_000_000)] | None = None


class AddDocRequest(Body):
    url: Annotated[str, StringConstraints(max_length=500)] | None = None
    title: Annotated[str, StringConstraints(max_length=200)] | None = None
    text: Annotated[str, StringConstraints(max_length=2_000_000)] | None = None
    publisher: Annotated[str, StringConstraints(max_length=60)] | None = None


def model():
    m = risk.get_model()
    if m is None:
        raise HTTPException(409, "No data loaded yet. Load the demo cohort or run the SEC ingest.")
    return m


def board(m: risk.Model) -> pd.DataFrame:
    """Latest score for every active firm, built once per model."""
    if not hasattr(m, "_board"):
        items = list(actions.pairs(m).items())
        scored = actions.score(m, [pair for _, pair in items])
        m._board = pd.DataFrame([{"cik": cik, "name": cur["name"], "ticker": cur["ticker"], "sector": cur["sector"], "size": cur["size"],
                                  "period": cur["period"].date().isoformat(), "probability": float(p), "band": m.band(float(p)),
                                  "altman_z": None if z != z else float(z), "zone": zone(z)}
                                 for (cik, (cur, _)), p, z in zip(items, scored["probability"], scored["altman_z"])])
        # Change since the previous annual report: each filing is scored as it was filed, so this is a real before and after.
        allp = m.df.assign(_p=m.probability(m.df)).sort_values("period").groupby("cik")["_p"].apply(lambda s: list(s)[-2:])
        m._board["change"] = [float(v[-1] - v[-2]) if len(v) == 2 else None for v in (allp.get(c, []) for c in m._board["cik"])]
    return m._board


@router.get("/meta")
def meta():
    m = risk.get_model()
    source = store.get_meta("source", "empty")
    out = {"source": source, "synthetic": source == "synthetic", "disclaimer": DISCLAIMER,
           "edgar_contact_set": bool(os.getenv("AGARTHA_EDGAR_CONTACT", "").strip()), "news_last_run": store.get_meta("news_last_run") or None,
           "feeds": news.feed_status(), "events": impact.EVENT_LABELS, "sectors": sorted(demo.SECTORS) if m is None else sorted(m.df["sector"].unique()), "ready": m is not None}
    if m:
        out |= {"firms": int(m.df["cik"].nunique()), "failed": int(m.df.loc[m.df["bankrupt_date"].notna(), "cik"].nunique()),
                "filings": int(len(m.df)), "base_rate": m.base, "horizon_months": risk.HORIZON, "validation": m.metrics,
                "labels": LABELS}
    return out


@router.post("/demo/load")
def load_demo():
    return {"firms": demo.generate()}


BANDS = ("high", "elevated", "watch", "low")
SORTS = {"risk": ("probability", False), "change": ("change", False), "z": ("altman_z", True), "name": ("name", True)}


@router.get("/companies")
def companies(q: Annotated[str, Query(max_length=60)] = "", sector: Annotated[str, Query(max_length=30)] = "",
              band: Annotated[str, Query(pattern="^(high|elevated|watch|low)?$")] = "",
              sort: Annotated[str, Query(pattern="^(risk|change|z|name)$")] = "risk",
              limit: Annotated[int, Query(ge=1, le=200)] = 40):
    b = board(model())
    if q:
        needle = q.lower()
        b = b[b["name"].str.lower().str.contains(needle, regex=False) | b["ticker"].fillna("").str.lower().str.startswith(needle)]
    if sector:
        b = b[b["sector"] == sector]
    counts = {k: int((b["band"] == k).sum()) for k in BANDS}  # Counts ignore the band filter so the chips stay stable.
    if band:
        b = b[b["band"] == band]
    column, ascending = SORTS[sort]
    rows = b.sort_values(column, ascending=ascending, na_position="last").head(limit)
    return {"total": int(len(b)), "bands": counts, "companies": rows.astype(object).where(rows.notna(), None).to_dict("records")}


@router.get("/overview")
def overview():
    """What changed and where the risk sits: biggest rises since the last report, and each sector's mix."""
    b = board(model())
    risers = b.dropna(subset=["change"]).sort_values("change", ascending=False).head(5)
    sectors = (b.groupby("sector").agg(firms=("cik", "size"), high=("band", lambda s: int((s == "high").sum())),
                                       elevated=("band", lambda s: int((s == "elevated").sum())), average=("probability", "mean"))
               .reset_index().sort_values("average", ascending=False))
    return {"risers": risers[["cik", "name", "sector", "probability", "change", "band"]].to_dict("records"),
            "sectors": sectors.to_dict("records")}


@router.get("/companies/{cik}")
def company(cik: Cik):
    m = model()
    score = risk.firm_score(m, cik)
    if score is None:
        raise HTTPException(404, "Unknown company.")
    registry.log_prediction(m.version, cik, score["asof"]["period"], score["probability"], score["band"])
    rows = m.df[m.df["cik"] == cik].iloc[-1]
    failed = None if pd.isna(rows["bankrupt_date"]) else rows["bankrupt_date"].date().isoformat()
    sector = rows["sector"]
    recent = news.recent(60, days=7)
    events = sorted({n["event"] for n in recent if sector in n["sectors"] or cik in n["ciks"] or n["event"] in ("macro_rates", "credit_event")})
    effects = [i for i in (impact.firm_impact(m, cik, e, sector) for e in events) if i] if not failed else []
    related = [n for n in recent if cik in n["ciks"] or (sector in n["sectors"] and n["event"] in events)][:6]
    return {"firm": {"cik": cik, "name": rows["name"], "ticker": rows["ticker"], "sector": sector, "size": rows["size"], "failed": failed},
            **score, "labels": LABELS,
            "ratios": {k: (None if rows[k] != rows[k] else float(rows[k])) for k in LABELS if k in rows},
            "peers": peers.cohort(m, cik), "similar_failures": peers.similar_failures(m, cik),
            "actions": [] if failed else actions.plan(m, cik),
            "news": {"items": related, "effects": sorted(effects, key=lambda e: -e["delta"])}}


@router.post("/stress")
def stress(request: StressRequest):
    result = actions.stress(model(), request.cik, request.revenue_pct, request.cost_pct, request.rate_bp, request.supply_days)
    if result is None:
        raise HTTPException(404, "No current filing for that company.")
    return result


@router.get("/failures")
def failures():
    return peers.failures(model())


@router.get("/failures/{cik}")
def failure(cik: Cik):
    result = peers.post_mortem(model(), cik)
    if result is None:
        raise HTTPException(404, "That company has no recorded failure.")
    return result


@router.get("/failures/{cik}/words")
def failure_words(cik: Cik):
    """The bankruptcy notice and what management blamed, quoted from the SEC filings. Slow the first time, then stored."""
    found = store.read("SELECT bankrupt_date FROM firms WHERE cik = ? AND bankrupt_date IS NOT NULL", (cik,))
    if found.empty:
        raise HTTPException(404, "That company has no recorded failure.")
    if store.get_meta("source") != "sec":
        raise HTTPException(409, "Filings are only read for real companies.")
    return filings.words(cik, found.iloc[0]["bankrupt_date"])


@router.get("/news")
def news_list(event: Annotated[str, Query(max_length=30)] = "", sector: Annotated[str, Query(max_length=30)] = "",
              limit: Annotated[int, Query(ge=1, le=200)] = 60):
    return {"items": news.recent(limit, event or None, sector or None), "last_run": store.get_meta("news_last_run") or None,
            "feeds": news.feed_status()}


@router.post("/news/refresh")
def news_refresh():
    return {"feeds": news.refresh()}


@router.get("/impact")
def impact_ranking(event: Annotated[str, Query(max_length=30)], sectors: Annotated[str, Query(max_length=200)] = "",
                   limit: Annotated[int, Query(ge=1, le=20)] = 6):
    if event not in impact.EVENT_LABELS:
        raise HTTPException(422, "Unknown event type.")
    wanted = [s for s in sectors.split(",") if s] or sorted(demo.SECTORS)
    return {"event": event, "firms": impact.exposed(model(), event, wanted, limit)}


@router.post("/filings/signals")
def filing_signals(request: SignalsRequest):
    return text.signals(request.text, request.prior_text)


@router.get("/library")
def library():
    return {"docs": rag.library(), "generative": bool(os.getenv("ANTHROPIC_API_KEY", "").strip()), "seed": rag.SEED}


@router.post("/library/add")
def library_add(request: AddDocRequest):
    try:
        if request.url:
            return rag.add_url(request.url)
        if request.text and request.title:
            return rag.add(request.title, request.text, publisher=request.publisher or "Uploaded")
    except (ValueError, OSError) as error:
        raise HTTPException(422, str(error))
    raise HTTPException(422, "Give a link, or a title and the text.")


@router.delete("/library/{ident}")
def library_remove(ident: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")]):
    rag.remove(ident)
    return {"removed": ident}


@router.get("/research")
def research(q: Annotated[str, Query(min_length=3, max_length=300)]):
    """Best library passages for a query, without writing an answer, so page views never cost an API call."""
    return rag.ask(q, top=3, write=False)


def case_state():
    if cases.ready() is None:
        raise HTTPException(409, "Case library not ready. Start it first.")


@router.get("/cases/status")
def cases_status():
    return cases.status()


@router.post("/cases/start")
def cases_start():
    """Download the public bankruptcy data if needed and train in the background."""
    return cases.start()


class ProjectRequest(Body):
    title: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    sector: Annotated[str, StringConstraints(max_length=40)] = ""
    unit: Literal["units", "thousands", "millions", "billions"] = "millions"
    figures: dict[str, float | None] | None = None
    name: Annotated[str, StringConstraints(max_length=200)] | None = None
    data: Annotated[str, StringConstraints(max_length=41_000_000)] | None = None
    url: Annotated[str, StringConstraints(max_length=500)] | None = None
    text: Annotated[str, StringConstraints(max_length=2_000_000)] | None = None


@router.post("/cases/file")
def project_add(request: ProjectRequest):
    """Add a project: a company case with a sector, and a document, key figures or both."""
    try:
        file = (request.name or "upload", base64.b64decode(request.data, validate=True)) if request.data else None
        return projects.create(request.title, request.sector, request.unit, request.figures, file, request.url, request.text)
    except (ValueError, OSError) as error:
        raise HTTPException(422, str(error))


class ReasonRequest(Body):
    company: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    year: Annotated[int, Field(ge=1990, le=2100)]
    form: Literal["10-K", "10-Q"] = "10-K"
    name: Annotated[str, StringConstraints(max_length=200)] | None = None
    data: Annotated[str, StringConstraints(max_length=41_000_000)] | None = None
    text: Annotated[str, StringConstraints(max_length=3_000_000)] | None = None


class EdgarRequest(Body):
    ticker: Annotated[str, StringConstraints(pattern=r"^[A-Za-z.\-]{1,10}$")]
    years: Annotated[int, Field(ge=1, le=5)] = 3


@router.get("/reasons/status")
def reasons_status():
    import importlib.util
    return {"causal": causal.report(), "sentiment_available": importlib.util.find_spec("transformers") is not None}


@router.post("/reasons/file")
def reasons_add(request: ReasonRequest):
    """Queue an MD&A (10-K Item 7 or 10-Q Item 2) from an upload or pasted text."""
    try:
        body = reasons.read_upload(request.name or "upload", base64.b64decode(request.data, validate=True)) if request.data else (request.text or "")
        return {"id": reasons.submit(request.company, request.year, request.form, body)}
    except (ValueError, OSError) as error:
        raise HTTPException(422, str(error))


@router.post("/reasons/edgar")
def reasons_edgar(request: EdgarRequest):
    try:
        return {"ids": reasons.from_edgar(request.ticker, request.years)}
    except edgar.ContactMissing as error:
        raise HTTPException(422, str(error))
    except (ValueError, OSError) as error:
        raise HTTPException(422, str(error))


@router.get("/reasons/filings")
def reasons_filings():
    return {"filings": reasons.filings()}


@router.post("/reasons/filings/{ident}/remove")
def reasons_remove(ident: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")]):
    reasons.remove(ident)
    return {"removed": ident}


@router.get("/reasons/indexes")
def reasons_indexes(company: Annotated[str, Query(min_length=1, max_length=120)]):
    return reasons.indexes(company)


@router.get("/reasons/sentences")
def reasons_sentences(company: Annotated[str, Query(min_length=1, max_length=120)], year: Annotated[int, Query(ge=1990, le=2100)],
                      question: Annotated[str, Query(max_length=80)]):
    if question not in reasons.PRESETS:
        raise HTTPException(422, "Unknown question.")
    return {"sentences": reasons.sentences_for(company, year, question)}


@router.get("/reasons/search")
def reasons_search(q: Annotated[str, Query(min_length=2, max_length=200)], company: Annotated[str, Query(max_length=120)] = ""):
    return {"results": reasons.search(q, company)}


@router.get("/cases/files")
def project_list():
    return {"files": projects.list_all()}


@router.post("/cases/files/{ident}/remove")
def project_remove(ident: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")]):
    projects.remove(ident)
    return {"removed": ident}


@router.get("/cases/files/{ident}")
def project_detail(ident: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")]):
    out = projects.analysis(ident)
    if out is None:
        raise HTTPException(404, "No such project.")
    return out


@router.get("/cases")
def cases_list(kind: Annotated[str, Query(pattern="^(failed|lookalike)$")] = "failed", limit: Annotated[int, Query(ge=1, le=100)] = 30):
    case_state()
    return cases.listing(kind, limit)


@router.get("/cases/{ident}")
def case_detail(ident: Annotated[int, Path(ge=0, le=100000)]):
    case_state()
    if ident >= len(cases.ready()["y"]):
        raise HTTPException(404, "No such firm.")
    return cases.detail(ident)


@functools.lru_cache(maxsize=256)  # A memo is written once per firm, so repeat views never spend more API calls.
def consult(ident: int) -> dict:
    d = cases.detail(ident)
    steps = d["what_if"]["steps"]
    brief = (f"Firm {ident} ({'went bankrupt' if d['failed'] else 'did not go bankrupt in the data'}). Modelled bankruptcy chance {d['score']:.1%} "
             f"against a base rate of {d['base_rate']:.1%}. Changes that cut the modelled chance to {d['what_if']['end']:.1%}: "
             + "; ".join(f"{s['lever']} ({s['ratio']} {s['from']:.3g} to {s['to']:.3g}, chance {s['score_after']:.1%})" for s in steps))
    query = " ".join(s["lever"] for s in steps) + " financial distress restructuring liquidity early warning"
    return d | {"brief": brief, "memo": rag.ask(query, top=5, write=True, brief=brief)}


@router.get("/cases/{ident}/consult")
def case_consult(ident: Annotated[int, Path(ge=0, le=100000)]):
    case_state()
    if ident >= len(cases.ready()["y"]):
        raise HTTPException(404, "No such firm.")
    return consult(ident)


@router.post("/ask")
def ask(request: AskRequest):
    """Ask the library, or ask about one pasted or uploaded document. The document is read for this answer and not stored."""
    try:
        name = request.name or "Pasted text"
        body = reasons.read_upload(name, base64.b64decode(request.data, validate=True)) if request.data else request.text
        return rag.ask(request.question, document=(name, body) if body and body.strip() else None)
    except (ValueError, OSError) as error:
        raise HTTPException(422, str(error))


@router.get("/monitor")
def monitor():
    """Whether the MLflow and Grafana servers answer on this machine."""
    def up(url: str) -> bool:
        try:
            return httpx.get(url, timeout=1.5).status_code < 500
        except httpx.HTTPError:
            return False
    return {"grafana": {"url": "http://localhost:3000", "up": up(os.getenv("GRAFANA_CHECK_URL", "http://127.0.0.1:3000") + "/api/health")},
            "mlflow": {"url": "http://localhost:5001", "up": up(os.getenv("MLFLOW_CHECK_URL", "http://127.0.0.1:5001") + "/health")}}
