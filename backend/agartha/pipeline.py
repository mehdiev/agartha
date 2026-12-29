"""Evaluate the distress model, write drift report and metrics, export features for Feast.

Run by the DVC stage (dvc repro) and by the Prefect flow (agartha.flows). It never promotes a
model: promotion stays an explicit analyst action through POST /api/v1/model/promote.
"""

import json
from pathlib import Path

from evidently import Report
from evidently.presets import DataDriftPreset

from . import registry, risk
from .ratios import MODEL_FEATURES

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
FEATURES = ROOT / "feature_repo" / "data" / "company_features.parquet"


def drift_report(model: risk.Model, out: Path) -> dict:
    last = int(model.df["filed"].dt.year.max())
    reference = model.resolved[MODEL_FEATURES]
    current = model.df[model.df["filed"].dt.year == last][MODEL_FEATURES]
    Report([DataDriftPreset()]).run(current, reference).save_html(str(out))
    return {"file": str(out.relative_to(ROOT)), "current_year": last, "current_rows": len(current), "reference_rows": len(reference)}


def export_features(model: risk.Model) -> str:
    FEATURES.parent.mkdir(parents=True, exist_ok=True)
    model.df[["cik", "filed", *MODEL_FEATURES]].to_parquet(FEATURES, index=False)
    return str(FEATURES.relative_to(ROOT))


def run() -> dict:
    model = risk.get_model()
    if model is None:
        raise RuntimeError("no filings in the database; load data first")
    REPORTS.mkdir(exist_ok=True)
    result = {
        "version": model.version,
        "champion": registry.champion_id(),
        "rows": len(model.df),
        "metrics": model.metrics,
        "drift": drift_report(model, REPORTS / "drift.html"),
        "features": export_features(model),
    }
    (REPORTS / "metrics.json").write_text(json.dumps(result, indent=2, default=str))
    return result


if __name__ == "__main__":
    print(json.dumps(run(), indent=2, default=str))
