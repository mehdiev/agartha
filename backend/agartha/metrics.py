"""Prometheus metrics for Grafana: request rate and latency, plus gauges for the model, the data and the news pipeline.

Scraping never trains a model: it only reads what is already loaded and cheap counts from SQLite.
"""
import time
from datetime import datetime, timezone

from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest
from prometheus_client.core import GaugeMetricFamily

from . import risk, store

REGISTRY = CollectorRegistry()
REQUESTS = Counter("agartha_http_requests_total", "HTTP requests", ["method", "route", "status"], registry=REGISTRY)
LATENCY = Histogram("agartha_http_request_seconds", "HTTP request latency in seconds", ["route"], registry=REGISTRY,
                    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10))


def _count(sql: str) -> int:
    try:
        return int(store.read(sql).iloc[0, 0] or 0)
    except Exception:
        return 0


class State:
    """Gauges read at scrape time."""

    def collect(self):
        def gauge(name, doc, value, labels=None, label_values=None):
            g = GaugeMetricFamily(name, doc, labels=labels or [])
            g.add_metric(label_values or [], value)
            return g

        model = risk.peek()
        yield gauge("agartha_model_loaded", "1 when the distress model is trained and loaded", 1 if model else 0)
        if model:
            m = model.metrics
            firms = int(model.df["cik"].nunique())
            failed = int(model.df.loc[model.df["bankrupt_date"].notna(), "cik"].nunique())
            split = GaugeMetricFamily("agartha_firms", "Firms in the model", labels=["status"])
            split.add_metric(["active"], firms - failed)
            split.add_metric(["failed"], failed)
            yield split
            yield gauge("agartha_model_base_rate", "Share of reports followed by bankruptcy within the horizon", model.base)
            if m.get("available"):
                for name in ("auc", "auc_altman_only", "pr_auc", "brier", "recall_top_decile"):
                    yield gauge(f"agartha_model_{name}", f"Walk-forward validation: {name}", m[name])
        yield gauge("agartha_news_items", "Headlines stored", _count("SELECT COUNT(*) FROM news"))
        last = store.get_meta("news_last_run")
        if last:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds()
            yield gauge("agartha_news_age_seconds", "Seconds since the feeds were last read", age)
        yield gauge("agartha_library_docs", "Research documents in the library", _count("SELECT COUNT(*) FROM docs WHERE publisher <> 'Case file'"))
        yield gauge("agartha_library_words", "Words in the research library", _count("SELECT COALESCE(SUM(words), 0) FROM docs WHERE publisher <> 'Case file'"))
        yield gauge("agartha_projects", "Projects added on the Cases tab", _count("SELECT COUNT(*) FROM meta WHERE key LIKE 'case:%'"))


REGISTRY.register(State())


def observe(request, response, started: float):
    route = getattr(request.scope.get("route"), "path", None) or "unmatched"
    REQUESTS.labels(request.method, route, str(response.status_code)).inc()
    LATENCY.labels(route).observe(time.perf_counter() - started)


def render() -> bytes:
    return generate_latest(REGISTRY)
