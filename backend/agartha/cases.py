"""Real failed-company library: public bankruptcy data, a neural network, look-alikes and what-if changes.

Data: UCI "Taiwanese Bankruptcy Prediction", 6819 listed firms 1999-2009, 220 failed, 95 financial ratios. Firms are anonymous.
Scores shown to the user are out-of-fold: each firm is scored by a model that never saw it.
"""
import io
import threading
import zipfile
from pathlib import Path

import httpx
import joblib
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.model_selection import StratifiedKFold
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import QuantileTransformer

from . import store, tracking

URL = "https://archive.ics.uci.edu/static/public/572/taiwanese+bankruptcy+prediction.zip"
SOURCE = "UCI Machine Learning Repository, Taiwanese Bankruptcy Prediction (Taiwan Stock Exchange, 1999-2009)"
OVERSAMPLE = 8  # Failed firms are repeated until they are 1 in 8 of a training set, then the probability is shifted back.
SEEDS = 3
STEPS = 5
LEVERS = [("roa", "Raise returns on assets"), ("interest", "Lower the interest burden"), ("debt", "Cut leverage: repay or refinance debt"), ("cash", "Build cash and liquidity"),
          ("turnover", "Turn receivables, inventory and assets faster"), ("margin", "Restore margins: pricing and cost control"),
          ("growth", "Rebuild growth"), ("equity", "Rebuild equity"), ("net worth", "Rebuild equity"),
          ("liabilit", "Reduce liabilities against assets"), ("profit", "Restore profitability"), ("expense", "Cut operating expenses"),
          ("tax", "Improve earnings quality"), ("per share", "Improve per-share earnings")]

_lock = threading.Lock()
_state: dict = {}
_busy = False


def _dir() -> Path:
    return store.path().parent


def _name(column: str) -> str:
    return " ".join(column.replace("?", "").split())


def download() -> Path:
    reply = httpx.get(URL, timeout=90, follow_redirects=True)
    reply.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(reply.content)) as z:
        frame = pd.read_csv(z.open("data.csv"))
    frame.columns = [_name(c) for c in frame.columns]
    file = _dir() / "cases.csv"
    file.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(file, index=False)
    return file


class Ensemble:
    """Average of several small networks, each behind its own quantile normaliser."""

    def __init__(self, nets):
        self.nets = nets

    def predict_proba(self, x):
        return np.mean([n.predict_proba(x) for n in self.nets], axis=0)

    def normalise(self, x):
        return self.nets[0][0].transform(x)


def _fit(x: pd.DataFrame, y: np.ndarray):
    """Small networks on quantile-normalised ratios, failed firms oversampled. Returns (ensemble, logit shift back to the true base rate)."""
    pos = np.flatnonzero(y == 1)
    neg = np.flatnonzero(y == 0)
    want = int(len(neg) / (OVERSAMPLE - 1))
    nets = []
    for seed in range(SEEDS):
        extra = np.random.default_rng(seed).choice(pos, size=max(want - len(pos), 0), replace=True)
        idx = np.concatenate([neg, pos, extra])
        net = make_pipeline(QuantileTransformer(n_quantiles=200, output_distribution="normal", random_state=seed),
                            MLPClassifier(hidden_layer_sizes=(32, 16), alpha=1.0, early_stopping=True, n_iter_no_change=12,
                                          max_iter=300, random_state=seed))
        nets.append(net.fit(x.iloc[idx], y[idx]))
    odds_true = len(pos) / len(neg)
    odds_train = (len(pos) + len(extra)) / len(neg)
    return Ensemble(nets), float(np.log(odds_true / odds_train))


def _prob(net, shift: float, x: pd.DataFrame) -> np.ndarray:
    p = np.clip(net.predict_proba(x)[:, 1], 1e-6, 1 - 1e-6)
    return 1 / (1 + np.exp(-(np.log(p / (1 - p)) + shift)))


def train() -> dict:
    """Download once, fit with 5-fold cross validation, keep the out-of-fold scores, then fit the final model."""
    file = _dir() / "cases.csv"
    if not file.is_file():
        download()
    frame = pd.read_csv(file)
    y = frame.pop("Bankrupt").to_numpy()
    x = frame.loc[:, frame.nunique() > 1].astype(float)
    oof = np.zeros(len(x))
    base = np.zeros(len(x))
    for train_idx, test_idx in StratifiedKFold(5, shuffle=True, random_state=7).split(x, y):
        net, shift = _fit(x.iloc[train_idx], y[train_idx])
        oof[test_idx] = _prob(net, shift, x.iloc[test_idx])
        linear = make_pipeline(QuantileTransformer(n_quantiles=200, output_distribution="normal", random_state=0),
                               LogisticRegression(C=0.05, class_weight="balanced", max_iter=2000))
        linear.fit(x.iloc[train_idx], y[train_idx])
        base[test_idx] = linear.predict_proba(x.iloc[test_idx])[:, 1]
    net, shift = _fit(x, y)
    top = int(0.05 * len(y))
    flagged = np.argsort(-oof)[:top]
    healthy = x[y == 0]
    qt = net.normalise(x)
    corr = np.corrcoef(qt, rowvar=False)
    state = {"x": x, "y": y, "oof": oof, "net": net, "shift": shift, "median": healthy.median(), "corr": np.nan_to_num(corr), "levers": (x.quantile(0.99) <= 1.5).to_numpy(),
             "metrics": {"firms": int(len(y)), "failed": int(y.sum()), "ratios": int(x.shape[1]), "base_rate": float(y.mean()),
                         "network_auc": float(roc_auc_score(y, oof)), "network_pr_auc": float(average_precision_score(y, oof)),
                         "linear_auc": float(roc_auc_score(y, base)), "linear_pr_auc": float(average_precision_score(y, base)),
                         "top5_failed_share": float(y[flagged].sum() / y.sum()), "source": SOURCE,
                         "method": "Three small neural networks (32-16) averaged, quantile-normalised ratios, 5-fold cross validation, scores are out-of-fold."}}
    joblib.dump(state, _dir() / "cases.joblib")
    m = state["metrics"]
    tracking.in_background(
        "agartha-cases", "taiwan-benchmark", f"cases-{m['firms']}-{m['failed']}",
        params={"model": "3 averaged MLPs (32-16), quantile-normalised ratios", "alpha": 1.0, "seeds": SEEDS, "oversample": OVERSAMPLE,
                "validation": "5-fold stratified cross validation", "source": SOURCE},
        metrics={k: v for k, v in m.items() if isinstance(v, float) or k in ("firms", "failed", "ratios")}, documents={"metrics.json": m})
    return state


def _boot():
    global _state, _busy
    try:
        saved = _dir() / "cases.joblib"
        _state = joblib.load(saved) if saved.is_file() else train()
    except Exception:  # Leave a marker so status reports the failure; start() retries.
        _state = {"error": True}
    finally:
        _busy = False


def status() -> dict:
    with _lock:
        if _state.get("x") is not None:
            return {"state": "ready", "metrics": _state["metrics"]}
        if _state.get("error"):
            return {"state": "failed"}
        return {"state": "training" if _busy else "none"}


def start() -> dict:
    """Begin loading or training in the background. Safe to call repeatedly."""
    global _busy, _state
    with _lock:
        if _state.get("x") is None and not _busy:
            _busy, _state = True, {}
            threading.Thread(target=_boot, daemon=True).start()
    return status()


def ready() -> dict | None:
    return _state if _state.get("x") is not None else None


def _lever(feature: str) -> str:
    low = feature.lower()
    for key, text in LEVERS:
        if key in low:
            return text
    return f"Improve {feature.lower()}"


def _row(i: int) -> dict:
    return {"id": int(i), "failed": bool(_state["y"][i]), "score": float(_state["oof"][i])}


def listing(kind: str, limit: int = 30) -> dict:
    y, oof = _state["y"], _state["oof"]
    order = np.flatnonzero(y == (1 if kind == "failed" else 0))
    order = order[np.argsort(-oof[order])][:limit]
    return {"firms": [_row(i) for i in order], "metrics": _state["metrics"]}


def what_if(i: int) -> dict:
    """Greedy search: one ratio at a time, set it to the healthy median, keep the change that lowers the score most."""
    s = _state
    x, med, corr = s["x"], s["median"], s["corr"]
    cols = list(x.columns)
    row = x.iloc[[i]].copy()
    start = float(_prob(s["net"], s["shift"], row)[0])
    target = max(s["metrics"]["base_rate"], 0.01)
    now, used, steps = start, [], []
    for _ in range(STEPS):
        if now <= target:
            break
        trial = pd.concat([row] * len(cols), ignore_index=True)
        for j, c in enumerate(cols):
            trial.loc[j, c] = med[c]
        p = _prob(s["net"], s["shift"], trial)
        for j in range(len(cols)):
            if not s["levers"][j] or any(abs(corr[j, k]) > 0.9 for k in used):
                p[j] = np.inf
        j = int(np.argmin(p))
        if not np.isfinite(p[j]) or p[j] >= now - 1e-4:
            break
        c = cols[j]
        steps.append({"ratio": c, "lever": _lever(c), "from": float(row.iloc[0][c]), "to": float(med[c]), "score_after": float(p[j]), "effect": float(now - p[j])})
        row.loc[row.index[0], c] = med[c]
        used.append(j)
        now = float(p[j])
    return {"start": start, "end": now, "target": target, "steps": steps}


def neighbours(i: int, k: int = 3) -> list[dict]:
    """Nearest failed firms in the network's normalised ratio space."""
    qt = _state["net"].normalise(_state["x"])
    failed = np.flatnonzero(_state["y"] == 1)
    failed = failed[failed != i]
    d = np.linalg.norm(qt[failed] - qt[i], axis=1)
    return [{"id": int(failed[j]), "distance": float(d[j])} for j in np.argsort(d)[:k]]


def detail(i: int) -> dict:
    return _row(i) | {"base_rate": _state["metrics"]["base_rate"], "neighbours": neighbours(i), "what_if": what_if(i),
                      "percentile": float((_state["oof"] < _state["oof"][i]).mean())}
