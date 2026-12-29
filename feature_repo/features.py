"""The 13 model ratios as shared Feast features. The source file is written by `python -m agartha.pipeline`.
The timestamp is the filing date, so a point-in-time join never returns a report that was not public yet."""
from datetime import timedelta

from feast import Entity, FeatureView, Field, FileSource, ValueType
from feast.types import Float64

RATIOS = ["current_ratio", "cash_ratio", "wc_assets", "liab_assets", "equity_ratio", "int_cov", "cfo_liab", "roa",
          "op_margin", "rev_growth", "d_liab_assets", "d_op_margin", "log_assets"]

company = Entity(name="company", join_keys=["cik"], value_type=ValueType.STRING)
company_ratios = FeatureView(
    name="company_ratios",
    entities=[company],
    ttl=timedelta(days=0),  # No expiry: a company's last report stays its last report.
    schema=[Field(name=name, dtype=Float64) for name in RATIOS],
    source=FileSource(path="data/company_features.parquet", timestamp_field="filed"),
)
