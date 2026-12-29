"""Register the features, fill the online store, then read one company both ways: now, and as known on a past date.

Run from the repository root: python feature_repo/run.py [cik] [date]
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from feast import FeatureStore

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from features import RATIOS, company, company_ratios  # noqa: E402


def main(cik: str = "0000320193", day: str = "2020-06-30") -> None:
    store = FeatureStore(repo_path=str(HERE))
    store.apply([company, company_ratios])
    store.materialize(datetime(2009, 1, 1, tzinfo=timezone.utc), datetime.now(timezone.utc))
    names = [f"company_ratios:{name}" for name in RATIOS]
    now = store.get_online_features(features=names, entity_rows=[{"cik": cik}]).to_dict()
    past = store.get_historical_features(entity_df=pd.DataFrame({"cik": [cik], "event_timestamp": [pd.Timestamp(day, tz="UTC")]}), features=names).to_df()

    source = pd.read_parquet(HERE / "data" / "company_features.parquet")
    reports = source[source["cik"] == cik].sort_values("filed")
    if reports.empty:
        raise SystemExit(f"No company {cik} in the features.")
    known = reports[reports["filed"] <= day]
    for label, got, rows in (("now", now["log_assets"][0], reports), (day, past["log_assets"].iloc[0], known)):
        if len(rows):
            assert abs(got - rows["log_assets"].iloc[-1]) < 1e-9, f"{label}: Feast returned another report"
    print(pd.DataFrame({"now": {n: now[n][0] for n in RATIOS}, f"known on {day}": past[RATIOS].iloc[0]}).round(3).to_string())


if __name__ == "__main__":
    main(*sys.argv[1:3])
