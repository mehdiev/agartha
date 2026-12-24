"""Model governance: every trained model is kept as a version. One version (the champion) answers the app.
Promotion and rollback are explicit. Every served score is logged with its version. Drift and outcomes are measured afterwards.

Versions are stored in the app database (model_versions) with the fitted pipeline in <data folder>/models/<version>.joblib.
"""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.metrics import brier_score_loss, roc_auc_score

from . import store
from .ratios import MODEL_FEATURES

MIN_OUTCOMES = 20  # Predictions with a closed outcome needed before they are scored.


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()  # Microseconds keep the promotion order exact.


def _folder() -> Path:
    folder = store.path().parent / "models"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _file(version: str) -> Path:
    return _folder() / f"{version}.joblib"


def champion_id() -> str | None:
    return store.get_meta("champion") or None


def save(version: str, model) -> None:
    """Keep a trained model as a candidate. Saving the same version again changes nothing in the table."""
    joblib.dump({"pipe": model.pipe, "base": model.base, "metrics": model.metrics}, _file(version))
    test = model.metrics.get("test") or {}
    store.write("INSERT OR IGNORE INTO model_versions VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(version, _now(), model.metrics.get("auc"), test.get("auc"), model.base, "candidate", None)])


def load(version: str) -> dict | None:
    return joblib.load(_file(version)) if _file(version).is_file() else None


def ensure_champion(version: str) -> None:
    """The first model ever trained serves the app; later ones wait for an explicit promotion."""
    if champion_id() is None:
        promote(version)


def promote(version: str) -> None:
    known = store.read("SELECT id FROM model_versions WHERE id = ?", (version,))
    if known.empty or not _file(version).is_file():
        raise KeyError(version)
    current = champion_id()
    with closing(store.connect()) as connection, connection:
        if current and current != version:
            connection.execute("UPDATE model_versions SET status = 'retired' WHERE id = ?", (current,))
        connection.execute("UPDATE model_versions SET status = 'champion', promoted = ? WHERE id = ?", (_now(), version))
        connection.execute("INSERT OR REPLACE INTO meta VALUES ('champion', ?)", (version,))


def rollback() -> str:
    """Serve the champion that was served before the current one."""
    earlier = store.read("SELECT id FROM model_versions WHERE status = 'retired' AND promoted IS NOT NULL ORDER BY promoted DESC")
    for version in earlier["id"]:
        if _file(version).is_file():
            promote(version)
            return version
    raise LookupError("No earlier champion to roll back to.")


def versions() -> list[dict]:
    frame = store.read("SELECT * FROM model_versions ORDER BY rowid DESC")
    champion = champion_id()
    rows = frame.astype(object).where(frame.notna(), None).to_dict("records")
    return [{**row, "champion": row["id"] == champion, "file": _file(row["id"]).is_file()} for row in rows]


def log_prediction(version: str | None, cik: str, period: str, probability: float, band: str) -> None:
    """One row per firm, filing and model version: the score that was shown, not a recomputation."""
    if version:
        store.write("INSERT OR IGNORE INTO predictions VALUES (?, ?, ?, ?, ?, ?)", [(cik, period, version, float(probability), band, _now())])


def outcomes(model) -> dict:
    """Logged predictions whose 24-month window has closed, scored against what happened."""
    logged = store.read("SELECT cik, period, model, probability FROM predictions")
    out = {"logged": int(len(logged))}
    if logged.empty:
        return out | {"note": "No predictions logged yet. Each company page logs its score."}
    closed = model.resolved[["cik", "period", "y"]].assign(period=lambda d: d["period"].dt.date.astype(str))
    joined = logged.merge(closed, on=["cik", "period"])
    out["closed"] = int(len(joined))
    if len(joined) < MIN_OUTCOMES or joined["y"].nunique() < 2:
        return out | {"note": f"Need {MIN_OUTCOMES} predictions with a closed outcome, with both outcomes present, to score them."}
    y, p = joined["y"].to_numpy(), joined["probability"].to_numpy()
    return out | {"failures": int(y.sum()), "auc": round(float(roc_auc_score(y, p)), 3), "brier": round(float(brier_score_loss(y, p)), 4)}


def psi(expected, actual, bins: int = 10) -> float | None:
    """Population stability index: how far the recent values sit from the training values. Above 0.25 is a real shift."""
    expected, actual = np.asarray(expected, float), np.asarray(actual, float)
    if len(expected) < 30 or len(actual) < 30:
        return None
    inner = np.unique(np.quantile(expected, np.linspace(0, 1, bins + 1)))[1:-1]

    def share(values):
        return np.bincount(np.searchsorted(inner, values, side="right"), minlength=len(inner) + 1) / len(values)

    e, a = np.clip(share(expected), 1e-4, None), np.clip(share(actual), 1e-4, None)
    return round(float(np.sum((a - e) * np.log(a / e))), 4)


def _status(value: float | None) -> str:
    if value is None:
        return "not enough data"
    return "stable" if value < 0.1 else "watch" if value < 0.25 else "shifted"


def recent_filings(model) -> pd.DataFrame:
    latest = model.df["filed"].dt.year.max()
    return model.df[model.df["filed"].dt.year == latest]


def drift(model) -> dict:
    """Each ratio in the latest filing year against the training data."""
    recent = recent_filings(model)
    rows = []
    for name in MODEL_FEATURES:
        value = psi(model.resolved[name].astype(float).dropna(), recent[name].astype(float).dropna())
        rows.append({"feature": name, "psi": value, "status": _status(value)})
    return {"training_rows": int(len(model.resolved)), "recent_rows": int(len(recent)),
            "features": sorted(rows, key=lambda r: -(r["psi"] or 0))}


def simulate(model, feature: str, shift_sd: float) -> dict:
    """What-if for drift: move one ratio by `shift_sd` training standard deviations on the latest filings and rescore them."""
    recent = recent_filings(model)
    if recent.empty:
        return {"feature": feature, "shift_sd": shift_sd, "rows": 0}
    before = model.probability(recent)
    moved = recent.copy()
    moved[feature] = moved[feature].astype(float) + shift_sd * float(model.resolved[feature].astype(float).std())
    after = model.probability(moved)
    return {"feature": feature, "shift_sd": shift_sd, "rows": int(len(recent)),
            "mean_before": round(float(before.mean()), 4), "mean_after": round(float(after.mean()), 4),
            "band_changes": sum(model.band(float(a)) != model.band(float(b)) for a, b in zip(before, after))}
