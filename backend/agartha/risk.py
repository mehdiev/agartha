"""Distress model: dataset, time-aware validation, scoring and per-firm explanation.

Target: the firm files for bankruptcy within 24 months after its annual report is filed. Features are known on the filing
date, so nothing later leaks in. Model: L2 logistic regression on each ratio's rank among all reports (class-balanced, then the intercept is
shifted back to the real base rate so probabilities mean what they say). Validation walks forward year by year: a test year
is scored by a model trained only on rows whose 24-month outcome was already known before that year started.
"""
import math
from threading import Lock

import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import QuantileTransformer

from . import registry, schemas, store
from .ratios import LABELS, MODEL_FEATURES, features_from, zone

HORIZON = 24  # months
GAP_DAYS = 400  # A prior year more than this far back is not "the previous year".
HOLDOUT_YEARS = 2  # The last filing years: a test set reported apart from the walk-forward validation.
_cache: dict = {}
_lock = Lock()


def _records(frame: pd.DataFrame) -> list[dict]:
    return frame.astype(object).where(frame.notna(), None).to_dict("records")


def dataset() -> pd.DataFrame:
    """One row per firm-year: raw items, ratios, label y, and the cohort fields used for peer groups."""
    firms = store.read("SELECT * FROM firms")
    annual = store.read("SELECT * FROM annual")
    if annual.empty:
        return pd.DataFrame()
    annual = annual.merge(firms[["cik", "name", "ticker", "sector", "bankrupt_date"]], on="cik").sort_values(["cik", "period"])
    rows = []
    for cik, group in annual.groupby("cik"):
        recs = _records(group)
        for i, rec in enumerate(recs):
            prev = recs[i - 1] if i and (pd.Timestamp(rec["period"]) - pd.Timestamp(recs[i - 1]["period"])).days < GAP_DAYS else None
            rows.append({**rec, **features_from(rec, prev)})
    df = pd.DataFrame(rows)
    for column in ("period", "filed", "bankrupt_date"):
        df[column] = pd.to_datetime(df[column])
    months = (df["bankrupt_date"] - df["filed"]).dt.days / 30.44
    df = df[~(df["bankrupt_date"].notna() & (months <= 0))].copy()
    months = (df["bankrupt_date"] - df["filed"]).dt.days / 30.44
    df["y"] = (df["bankrupt_date"].notna() & (months <= HORIZON)).astype(int)
    df["months_to_failure"] = months.where(df["bankrupt_date"].notna())
    df["size"] = df.groupby("sector")["assets"].transform(lambda s: pd.qcut(s.rank(method="first"), 3, labels=["small", "mid", "large"]).astype(str))
    return schemas.check_training(df.reset_index(drop=True))


def _fit(frame: pd.DataFrame):
    # Ranks instead of raw ratios: real filings have heavy tails, and walk-forward AUC on SEC data rose from 0.79 to 0.82.
    pipe = make_pipeline(SimpleImputer(strategy="median"), QuantileTransformer(n_quantiles=min(200, len(frame))),
                         LogisticRegression(C=0.3, class_weight="balanced", max_iter=1000))
    pipe.fit(frame[MODEL_FEATURES], frame["y"])
    return pipe


def _logit(pipe, frame: pd.DataFrame, shift: float) -> np.ndarray:
    return pipe.decision_function(frame[MODEL_FEATURES]) + shift


def _sigmoid(x):
    return 1 / (1 + np.exp(-x))


def _shift(base: float) -> float:
    return math.log(base / (1 - base))  # Balanced class weights imply a 50% prior; this restores the true one.


class Model:
    def __init__(self, df: pd.DataFrame, stored: dict | None = None):
        self.df = df
        self.version: str | None = None  # Set by get_model: the registry version this model is served as.
        data_end = df["filed"].max()
        self.resolved = df[df["filed"] + pd.Timedelta(days=int(HORIZON * 30.44)) <= data_end]
        self.weight = float(store.get_meta("survivor_weight", "1"))
        self._asof: dict = {}
        if stored:  # A version kept earlier: its fitted pipeline and metrics, scored on the current data.
            self.base, self.pipe, self.metrics = stored["base"], stored["pipe"], stored["metrics"]
        else:
            self.base = self._base(self.resolved)
            self.pipe = _fit(self.resolved)
            self.metrics = self._validate() | {"test": self._holdout()}
        self.shift = _shift(self.base)
        self.coef = dict(zip(MODEL_FEATURES, self.pipe.named_steps["logisticregression"].coef_[0]))
        self.mean = self.ranks(self.resolved).mean()

    def ranks(self, frame: pd.DataFrame) -> pd.DataFrame:
        """Each ratio as its rank from 0 to 1 among all reports, the space the model works in. Missing values sit at the median."""
        return pd.DataFrame(self.pipe[:-1].transform(frame[MODEL_FEATURES].astype(float)), index=frame.index, columns=MODEL_FEATURES)

    def _weights(self, frame: pd.DataFrame) -> np.ndarray:
        return np.where(frame["bankrupt_date"].isna(), self.weight, 1.0)

    def _base(self, frame: pd.DataFrame) -> float:
        """Share of reports followed by a bankruptcy, with sampled survivors weighted back up to the real population."""
        return min(float(np.average(frame["y"], weights=self._weights(frame))), 0.5) or 0.01

    def _known_by(self, year: int) -> pd.DataFrame:
        """Reports whose 24-month outcome was already known when `year` began."""
        return self.resolved[self.resolved["filed"] + pd.Timedelta(days=int(HORIZON * 30.44)) <= pd.Timestamp(year=year, month=1, day=1)]

    def asof(self, rows: pd.DataFrame) -> list[float | None]:
        """What a model trained only on outcomes known at the start of each report's filing year would have said. None when too little was known."""
        out = []
        for i in range(len(rows)):
            row = rows.iloc[[i]]
            year = int(row["filed"].iloc[0].year)
            if year not in self._asof:
                train = self._known_by(year)
                self._asof[year] = (_fit(train), _shift(self._base(train))) if train["y"].sum() >= 10 else None
            fitted = self._asof[year]
            out.append(float(_sigmoid(_logit(fitted[0], row, fitted[1]))[0]) if fitted else None)
        return out

    def _validate(self) -> dict:
        r = self.resolved
        years = sorted(r["filed"].dt.year.unique())
        scores, truth, base_scores, weights, per_year = [], [], [], [], []
        for year in years[3:]:
            train = self._known_by(year)
            test = r[r["filed"].dt.year == year]
            if train["y"].sum() < 5 or test["y"].sum() < 1 or test["y"].nunique() < 2:
                continue
            pipe = _fit(train)
            p = _sigmoid(_logit(pipe, test, _shift(self._base(train))))
            weights.extend(self._weights(test)); scores.extend(p); truth.extend(test["y"]); base_scores.extend(-test["altman_z"].fillna(test["altman_z"].median()))
            per_year.append({"year": int(year), "auc": round(float(roc_auc_score(test["y"], p)), 3), "failures": int(test["y"].sum())})
        if not truth or len(set(truth)) < 2:
            return {"available": False}
        scores, truth, weights = np.array(scores), np.array(truth), np.array(weights)
        order = np.argsort(-scores)
        top = np.zeros(len(scores), bool)
        top[order] = np.cumsum(weights[order]) <= 0.1 * weights.sum()  # Top tenth of the real population, not of the sample.
        return {"available": True, "auc": round(float(roc_auc_score(truth, scores)), 3),
                "auc_altman_only": round(float(roc_auc_score(truth, base_scores)), 3),
                "pr_auc": round(float(average_precision_score(truth, scores, sample_weight=weights)), 3), "base_rate": round(float(np.average(truth, weights=weights)), 4),
                "brier": round(float(brier_score_loss(truth, scores, sample_weight=weights)), 4),
                "recall_top_decile": round(float(truth[top].sum() / truth.sum()), 3), "per_year": per_year,
                "test_rows": int(len(truth)), "test_failures": int(truth.sum())}

    def _holdout(self) -> dict:
        """Test set: the last HOLDOUT_YEARS filing years. Trained only on filings whose outcome was known before they began,
        so no year in the test set helped fit it. Reported beside the walk-forward validation, not instead of it."""
        r = self.resolved
        years = sorted(int(y) for y in r["filed"].dt.year.unique())
        if len(years) <= HOLDOUT_YEARS:
            return {"available": False}
        start = years[-HOLDOUT_YEARS]
        train, test = self._known_by(start), r[r["filed"].dt.year >= start]
        if train["y"].sum() < 5 or test["y"].sum() < 1 or test["y"].nunique() < 2:
            return {"available": False}
        p = _sigmoid(_logit(_fit(train), test, _shift(self._base(train))))
        reference = -test["altman_z"].fillna(test["altman_z"].median())  # The textbook score alone, same rows.
        return {"available": True, "from_year": start, "to_year": years[-1], "train_rows": int(len(train)),
                "rows": int(len(test)), "failures": int(test["y"].sum()), "auc": round(float(roc_auc_score(test["y"], p)), 3),
                "auc_altman_only": round(float(roc_auc_score(test["y"], reference)), 3),
                "brier": round(float(brier_score_loss(test["y"], p)), 4)}

    def probability(self, frame: pd.DataFrame) -> np.ndarray:
        return _sigmoid(_logit(self.pipe, frame, self.shift))

    def contributions(self, row: dict) -> list[dict]:
        ranked = self.ranks(pd.DataFrame([{key: row.get(key) for key in MODEL_FEATURES}])).iloc[0]
        out = []
        for key in MODEL_FEATURES:
            value = row.get(key)
            filled = value is None or value != value
            out.append({"key": key, "label": LABELS[key], "value": None if filled else float(value),
                        "contribution": float(self.coef[key] * (ranked[key] - self.mean[key]))})
        return sorted(out, key=lambda d: -abs(d["contribution"]))

    def band(self, p: float) -> str:
        x = p / self.base
        return "low" if x < 1 else "watch" if x < 3 else "elevated" if x < 8 else "high"


def get_model() -> Model | None:
    with _lock:
        stamp = store.version()
        if _cache.get("stamp") != stamp:
            df = dataset()
            _cache.clear()
            _cache.update(stamp=stamp, df=df, candidate=None, model=None)
            if len(df) and df["y"].sum() >= 5:
                candidate = Model(df)
                candidate.version = stamp
                registry.save(stamp, candidate)
                registry.ensure_champion(stamp)
                _track(candidate, stamp)
                _cache.update(candidate=candidate, model=_serving(df, candidate))
        return _cache.get("model")


def _serving(df: pd.DataFrame, candidate: Model) -> Model:
    """The model the app answers with: the champion. It changes only by an explicit promotion or rollback."""
    champion = registry.champion_id()
    if champion in (None, candidate.version):
        return candidate
    stored = registry.load(champion)
    if stored is None:
        return candidate  # The champion's file is gone: serve the newest model rather than nothing.
    served = Model(df, stored=stored)
    served.version = champion
    return served


def reload_served() -> None:
    """Switch the served model after a promotion or rollback. Nothing is retrained."""
    with _lock:
        if _cache.get("candidate") is not None:
            _cache["model"] = _serving(_cache["df"], _cache["candidate"])


def _track(model: Model, stamp) -> None:
    """Log the freshly trained model to MLflow, once per dataset version."""
    from . import tracking
    m, clf = model.metrics, model.pipe.named_steps["logisticregression"]
    tracking.in_background(
        "agartha-distress", f"distress-{store.get_meta('source', 'data')}", f"distress-{stamp}",
        params={"model": "logistic regression, L2, balanced classes, intercept shifted to base rate", "C": clf.C, "horizon_months": HORIZON,
                "features": len(MODEL_FEATURES), "validation": "walk-forward by filing year", "source": store.get_meta("source", "unknown")},
        metrics={"base_rate": model.base, "firms": model.df["cik"].nunique(), "filings": len(model.df),
                 **{k: m.get(k) for k in ("auc", "auc_altman_only", "pr_auc", "brier", "recall_top_decile", "test_rows", "test_failures")}},
        series={"auc_by_year": [(y["year"], y["auc"]) for y in m.get("per_year", [])]},
        documents={"coefficients.json": {k: float(v) for k, v in model.coef.items()}, "validation.json": m},
        model=model.pipe, register="agartha-distress")


def peek() -> Model | None:
    """The loaded model, or None. Never trains."""
    return _cache.get("model")


def history(model: Model, cik: str) -> pd.DataFrame:
    rows = model.df[model.df["cik"] == cik].sort_values("period").copy()
    rows["probability"] = model.probability(rows) if len(rows) else []
    return rows


def firm_score(model: Model, cik: str) -> dict | None:
    rows = history(model, cik)
    if rows.empty:
        return None
    last = rows.iloc[-1].to_dict()
    p = float(last["probability"])
    return {"asof": {"period": last["period"].date().isoformat(), "filed": last["filed"].date().isoformat()},
            "probability": p, "base_rate": model.base, "band": model.band(p), "horizon_months": HORIZON,
            "altman": {"z": None if last["altman_z"] != last["altman_z"] else float(last["altman_z"]), "zone": zone(last["altman_z"])},
            "beneish": {"m": None if last["beneish_m"] != last["beneish_m"] else float(last["beneish_m"]),
                        "flag": bool(last["beneish_m"] == last["beneish_m"] and last["beneish_m"] > -1.78)},
            "drivers": model.contributions(last)[:7],
            "history": [{"year": int(r.period.year), "probability": float(r.probability),
                         "z": None if r.altman_z != r.altman_z else float(r.altman_z)} for r in rows.itertuples()]}
