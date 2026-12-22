"""Peer comparison and failure post-mortems: how a firm sits against survivors and failed firms, and which warning signs came first."""
import numpy as np
import pandas as pd

from . import actions
from .ratios import LABELS, MODEL_FEATURES
from .risk import Model, history

# metric key -> (label, higher is better)
PEER_METRICS = {"current_ratio": True, "cash_ratio": True, "liab_assets": False, "int_cov": True, "roa": True,
                "op_margin": True, "cfo_liab": True, "rev_growth": True}
# Warning signs: simple, auditable tests on a single filing.
SIGNS = {
    "Current ratio below 1": ("current_ratio", lambda v: v < 1),
    "Interest cover below 1.5": ("int_cov", lambda v: v < 1.5),
    "Operating cash flow negative": ("cfo_liab", lambda v: v < 0),
    "Liabilities above 80% of assets": ("liab_assets", lambda v: v > 0.8),
    "Equity negative": ("equity_ratio", lambda v: v < 0),
    "Operating margin falling over 3 points": ("d_op_margin", lambda v: v < -0.03),
    "Altman Z'' in distress zone": ("altman_z", lambda v: v < 1.1),
}


def _latest(df: pd.DataFrame) -> pd.DataFrame:
    return df.sort_values("period").groupby("cik").tail(1)


def _fallback(frame: pd.DataFrame, filters: list, minimum: int) -> pd.DataFrame:
    for mask in filters:
        picked = frame[mask(frame)]
        if len(picked) >= minimum:
            return picked
    return frame


def cohort(model: Model, cik: str) -> dict | None:
    rows = history(model, cik)
    if rows.empty:
        return None
    me = rows.iloc[-1]
    df = model.df
    survivors = _latest(df[df["bankrupt_date"].isna()])
    failed = df[df["bankrupt_date"].notna() & (df["months_to_failure"] <= 24)]
    failed = failed.sort_values("period").groupby("cik").tail(1)
    surv = _fallback(survivors, [lambda f: (f["sector"] == me["sector"]) & (f["size"] == me["size"]),
                                 lambda f: f["sector"] == me["sector"]], 8)
    fail = _fallback(failed, [lambda f: f["sector"] == me["sector"]], 5)
    metrics = []
    for key, high in PEER_METRICS.items():
        value = me[key]
        s = surv[key].dropna()
        pct = None if value != value or s.empty else float((s < value).mean() * 100)
        metrics.append({"key": key, "label": LABELS[key], "higher_is_better": high, "value": None if value != value else float(value),
                        "survivor_median": float(s.median()) if len(s) else None,
                        "failed_median": float(fail[key].median()) if fail[key].notna().any() else None, "percentile": pct})
    return {"sector": me["sector"], "size": me["size"], "survivors": int(len(surv)), "failed": int(len(fail)), "metrics": metrics}


def similar_failures(model: Model, cik: str, k: int = 3) -> list[dict]:
    rows = history(model, cik)
    if rows.empty:
        return []
    df = model.df
    pre = df[df["bankrupt_date"].notna() & (df["months_to_failure"] <= 36)]
    pre = pre[pre["cik"] != cik].sort_values("period").groupby("cik").tail(1)
    if pre.empty:
        return []

    def z(frame):
        return model.ranks(frame) - model.mean  # Above or below the average report.

    a, b = z(rows.tail(1)).iloc[0], z(pre)
    dist = np.sqrt(((b - a) ** 2).sum(axis=1)).sort_values().head(k)
    out = []
    for idx, d in dist.items():
        other = b.loc[idx]
        shared = (np.minimum(a.abs(), other.abs()) * (np.sign(a) == np.sign(other))).sort_values(ascending=False)
        row = pre.loc[idx]
        out.append({"cik": row["cik"], "name": row["name"], "sector": row["sector"], "failed": row["bankrupt_date"].date().isoformat(),
                    "distance": round(float(d), 2), "matched": [LABELS[f] for f in shared.index[:3] if shared[f] > 0.2]})
    return out


def _signs(row) -> list[str]:
    return [name for name, (column, test) in SIGNS.items() if row[column] == row[column] and test(row[column])]


def failures(model: Model) -> dict:
    df = model.df
    failed_rows = df[df["bankrupt_date"].notna()]
    window = failed_rows[(failed_rows["months_to_failure"] >= 12) & (failed_rows["months_to_failure"] <= 36)]
    survivors = df[df["bankrupt_date"].isna()]
    patterns = []
    for name, (column, test) in SIGNS.items():
        def share(frame):
            ok = frame[column].dropna()
            return float(ok.map(test).mean()) if len(ok) else None
        before, base = share(window), share(survivors)
        patterns.append({"sign": name, "failed_share": before, "survivor_share": base,
                         "lift": None if not before or not base else before / base})
    patterns.sort(key=lambda p: -(p["lift"] or 0))
    out = []
    scored = failed_rows.assign(probability=model.probability(failed_rows)).sort_values("period")  # Scored in one call: one per firm took seconds.
    for cik, g in scored.groupby("cik"):
        flagged = g[g["probability"] >= 3 * model.base]
        first = None if flagged.empty else float(flagged["months_to_failure"].max())
        out.append({"cik": cik, "name": g["name"].iloc[0], "sector": g["sector"].iloc[0],
                    "failed": g["bankrupt_date"].iloc[0].date().isoformat(), "filings": int(len(g)),
                    "months_early_warning": first, "last_probability": float(g["probability"].iloc[-1])})
    out.sort(key=lambda r: r["failed"], reverse=True)
    return {"count": len(out), "patterns": patterns, "firms": out,
            "warned": int(sum(1 for r in out if r["months_early_warning"] and r["months_early_warning"] >= 12))}


MONEY = ("revenue", "op_income", "net_income", "cash", "debt", "cfo", "liab", "assets")


def _n(value):
    return None if value is None or value != value else float(value)


def story(model: Model, cik: str) -> dict | None:
    """A company's reports in order: the risk then, the risk with fixes, the money, the warning signs, and what could be done."""
    g = history(model, cik)
    if g.empty:
        return None
    recs = [actions.clean(r) for r in g.to_dict("records")]
    before = [actions.before(r, p) for r, p in zip(recs, [None] + recs[:-1])]
    fixed = actions.fixed(model, list(zip(recs, before)))[1]
    then = model.asof(g)
    timeline = []
    for r, raw, fix, past in zip(recs, g.to_dict("records"), fixed, then):
        failed = raw["bankrupt_date"] == raw["bankrupt_date"]
        timeline.append({"label": str(r["period"].year), "period": r["period"].date().isoformat(), "year": int(r["period"].year), "filed": r["filed"].date().isoformat(),
                         "months_before": round(float(r["months_to_failure"]), 1) if failed else None,
                         "probability": float(r["probability"]), "fixed": float(fix), "then": past,
                         "z": _n(r["altman_z"]), "current_ratio": _n(r["current_ratio"]), "liab_assets": _n(r["liab_assets"]),
                         "op_margin": _n(r["op_margin"]), "signs": _signs(raw), **{k: _n(raw[k]) for k in MONEY}})
    # Decide at the first report the model of that time would have flagged; otherwise at the last report.
    flagged = next((i for i, t in enumerate(timeline) if t["then"] is not None and t["then"] >= 3 * model.base), None)
    at = len(recs) - 1 if flagged is None else flagged
    last = g.iloc[-1]
    return {"cik": cik, "name": last["name"], "sector": last["sector"], "failed": None if pd.isna(last["bankrupt_date"]) else last["bankrupt_date"].date().isoformat(),
            "base_rate": model.base, "timeline": timeline, "flag": None if flagged is None else timeline[flagged], "decision": timeline[at]["period"],
            "plan": actions.plan_for(model, recs[at], before[at]), "scenarios": actions.scenarios(model, recs[-1], before[-1]),
            "drivers": [d for d in model.contributions(g.iloc[-1].to_dict()) if d["contribution"] > 0 and d["value"] is not None][:5]}


def tell(model: Model, rows: list[dict], labels: list[str]) -> dict:
    """The same story for a company that is not in the data: one or two years of figures, oldest first."""
    before = [None] + rows[:-1]
    now = actions.score(model, list(zip(rows, before)))
    fixed = actions.fixed(model, list(zip(rows, before)))[1]
    timeline = [{"label": label, "probability": float(f["probability"]), "fixed": float(fix), "then": None, "months_before": None, "z": _n(f["altman_z"]),
                 "current_ratio": _n(f["current_ratio"]), "liab_assets": _n(f["liab_assets"]), "op_margin": _n(f["op_margin"]), "signs": _signs(f),
                 **{k: _n(r.get(k)) for k in MONEY}} for label, r, f, fix in zip(labels, rows, now.to_dict("records"), fixed)]
    return {"base_rate": model.base, "timeline": timeline, "flag": None, "decision": None, "plan": actions.plan_for(model, rows[-1], before[-1]),
            "scenarios": actions.scenarios(model, rows[-1], before[-1]),
            "drivers": [d for d in model.contributions(now.iloc[-1].to_dict()) if d["contribution"] > 0 and d["value"] is not None][:5]}


def post_mortem(model: Model, cik: str) -> dict | None:
    found = story(model, cik)
    return found if found and found["failed"] else None
