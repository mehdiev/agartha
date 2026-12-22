"""What-if engine: stress shocks, and mitigation actions measured by re-scoring the firm after the change.

Shocks edit the raw filing items and everything is recomputed through the same ratios and model, so a stress test and
an action are directly comparable. Assumptions are stated in the code: half of operating costs are variable, half of debt
reprices with rates, tax is 21% on any change in profit.
"""
import pandas as pd

from .ratios import features_from, zone
from .risk import GAP_DAYS, Model

VARIABLE_COST_SHARE = 0.5
FLOATING_DEBT_SHARE = 0.5
TAX = 0.21
BREACHES = {"current_ratio": (1.0, "Current ratio falls below 1"), "int_cov": (1.5, "Interest cover falls below 1.5"),
            "cfo_liab": (0.0, "Operating cash flow turns negative"), "equity_ratio": (0.0, "Book equity turns negative")}


def clean(row: dict) -> dict:
    """Real filings leave out lines that are zero: no debt, stock or receivables line means none. Other gaps stay NaN, as in the model."""
    return row | {key: 0.0 if row.get(key) is None or row[key] != row[key] else row[key] for key in ("debt", "receivables", "inventory")}


def before(cur: dict, prev: dict | None) -> dict | None:
    """The prior row, only if it really is the year before. Same rule as the model's dataset."""
    return prev if prev and (cur["period"] - prev["period"]).days < GAP_DAYS else None


def pairs(model: Model) -> dict:
    """Latest and prior raw rows for every active firm, built once per model. Firms that stopped reporting two years ago are left out."""
    if not hasattr(model, "_pairs"):
        out = {}
        recent = model.df["filed"].max() - pd.DateOffset(months=24)
        for cik, g in model.df[model.df["bankrupt_date"].isna()].sort_values("period").groupby("cik"):
            if g["filed"].iloc[-1] < recent:
                continue
            recs = [clean(r) for r in g.tail(2).to_dict("records")]
            out[cik] = (recs[-1], before(recs[-1], recs[-2] if len(recs) == 2 else None))
        model._pairs = out
    return model._pairs


def shocked(cur: dict, revenue_pct=0.0, cost_pct=0.0, rate_bp=0.0, supply_days=0.0) -> dict:
    """Return the raw row after the shocks. Percentages are fractions (0.05 = 5%)."""
    r = dict(cur)
    revenue = r["revenue"] * (1 + revenue_pct)
    costs = r["revenue"] - r["op_income"]
    costs_new = costs * (1 + cost_pct) * ((1 - VARIABLE_COST_SHARE) + VARIABLE_COST_SHARE * (1 + revenue_pct))
    op_new = revenue - costs_new
    extra = (r["debt"] or 0) * FLOATING_DEBT_SHARE * rate_bp / 10_000
    swing = (op_new - r["op_income"]) - extra
    after_tax = swing * (1 - TAX)
    r.update(revenue=revenue, op_income=op_new, interest_exp=r["interest_exp"] + extra, net_income=r["net_income"] + after_tax,
             cfo=r["cfo"] + after_tax, equity=r["equity"] + after_tax, retained=r["retained"] + after_tax)
    tied = costs_new / 365 * supply_days  # Cash tied up in extra inventory.
    if tied:
        r["inventory"] = (r["inventory"] or 0) + tied
        r["cfo"] -= tied
        short = tied - max(r["cash"], 0)
        r["cash"] = max(r["cash"] - tied, 0)
        if short > 0:
            r["cur_liab"] += short; r["liab"] += short; r["debt"] = (r["debt"] or 0) + short  # Borrowed to cover the gap.
            r["cur_assets"] += short; r["assets"] += short
    return r


def score(model: Model, rows: list[tuple[dict, dict | None]]) -> pd.DataFrame:
    """Ratios and probability for many (current, prior) raw pairs in one model call."""
    frame = pd.DataFrame([features_from(c, p) for c, p in rows])
    frame["probability"] = model.probability(frame)
    return frame


def stress(model: Model, cik: str, revenue_pct=0.0, cost_pct=0.0, rate_bp=0.0, supply_days=0.0) -> dict | None:
    pair = pairs(model).get(cik)
    if not pair:
        return None
    cur, prev = pair
    out = score(model, [(cur, prev), (shocked(cur, revenue_pct, cost_pct, rate_bp, supply_days), prev)])
    before, after = out.iloc[0], out.iloc[1]
    keys = ("probability", "altman_z", "current_ratio", "int_cov", "op_margin", "cfo_liab", "liab_assets", "cash_ratio")
    breaches = [text for key, (limit, text) in BREACHES.items() if before[key] >= limit > after[key]]
    cfo_after = shocked(cur, revenue_pct, cost_pct, rate_bp, supply_days)
    runway = None
    if cfo_after["cfo"] < 0:
        runway = max(cfo_after["cash"], 0) / (-cfo_after["cfo"] / 12)
    return {"before": {k: _f(before[k]) for k in keys}, "after": {k: _f(after[k]) for k in keys},
            "band_after": model.band(float(after["probability"])), "zone_after": zone(float(after["altman_z"])),
            "breaches": breaches, "cash_runway_months": runway}


def _f(value):
    return None if value != value else float(value)


def usd(value: float) -> str:
    sign = "-" if value < 0 else ""
    value = abs(value)
    return sign + ("$%.1fB" % (value / 1e9) if value >= 1e9 else "$%.0fM" % (value / 1e6) if value >= 1e6 else "$%.0fK" % (value / 1e3))


def _liquidity(r: dict, f: dict):
    need = max(1.3 * r["cur_liab"] - r["cur_assets"], 0.3 * r["cur_liab"] - r["cash"], 0)
    if f["current_ratio"] >= 1.2 and f["cash_ratio"] >= 0.25 or not need > 0:
        return None
    r.update(cash=r["cash"] + need, cur_assets=r["cur_assets"] + need, assets=r["assets"] + need, liab=r["liab"] + need, debt=(r["debt"] or 0) + need)
    return ("Build a liquidity buffer", f"Arrange about {usd(need)} of committed long-term funding (a credit line or term loan) and hold it as cash. "
            "Current ratio and cash cover both rise; leverage rises a little because it is borrowed.")


def _refinance(r: dict, f: dict):
    if r["liab"] <= 0 or not r["cur_liab"] / r["liab"] > 0.5 or f["current_ratio"] >= 1.0:
        return None
    moved = 0.4 * r["cur_liab"]
    r["cur_liab"] -= moved
    return ("Refinance short-term debt", f"Term out about {usd(moved)} (40%) of obligations due within a year into maturities beyond 12 months. "
            "Total debt is unchanged; the near-term cash call shrinks.")


def _working_capital(r: dict, f: dict):
    tied = (r["receivables"] or 0) + (r["inventory"] or 0)
    if tied <= 0 or not (f["cfo_liab"] < 0 or f["cash_ratio"] < 0.3):
        return None
    freed = 0.15 * tied
    r["receivables"] = (r["receivables"] or 0) * 0.85; r["inventory"] = (r["inventory"] or 0) * 0.85
    r["cash"] += freed; r["cfo"] += freed
    return ("Tighten working capital", f"Collect faster and carry less stock: a 15% cut in receivables and inventory frees about {usd(freed)} of cash once.")


def _interest(r: dict, f: dict):
    if f["int_cov"] >= 2 or not r["interest_exp"] > 0:
        return None
    saved = 0.25 * r["interest_exp"]
    r["interest_exp"] -= saved; r["net_income"] += saved * (1 - TAX); r["cfo"] += saved
    return ("Cut the interest bill", f"Repay or reprice expensive debt to save about {usd(saved)} a year (25% of interest). Interest cover improves directly.")


def _margin(r: dict, f: dict):
    if r["revenue"] <= 0 or not (f["op_margin"] < 0.03 or f["d_op_margin"] < -0.02):
        return None
    gain = 0.02 * r["revenue"]
    r["op_income"] += gain; r["net_income"] += gain * (1 - TAX); r["cfo"] += gain * (1 - TAX)
    return ("Rebuild operating margin", f"Recover 2 points of margin through pricing or cost cuts, worth about {usd(gain)} of operating income a year.")


def _leverage(r: dict, f: dict):
    cut = r["liab"] - 0.7 * r["assets"]
    if f["liab_assets"] <= 0.8 or cut <= 0:
        return None
    r["liab"] -= cut; r["equity"] += cut; r["debt"] = max((r["debt"] or 0) - cut, 0)
    return ("Reduce leverage with equity", f"Raise about {usd(cut)} of equity (or sell assets) and repay debt to bring liabilities to 70% of assets.")


RULES = (_liquidity, _refinance, _working_capital, _interest, _margin, _leverage)


def plan(model: Model, cik: str) -> list[dict]:
    pair = pairs(model).get(cik)
    return plan_for(model, *pair) if pair else []


def plan_for(model: Model, cur: dict, prev: dict | None = None) -> list[dict]:
    base = features_from(cur, prev)
    items, rows = [], []
    for rule in RULES:
        changed = dict(cur)
        done = rule(changed, base)
        if done:
            items.append(done); rows.append((changed, prev))
    if not rows:
        return []
    p0 = float(score(model, [(cur, prev)])["probability"].iloc[0])
    after = score(model, rows)["probability"].tolist()
    out = [{"title": t, "why": why, "probability_before": p0, "probability_after": float(p)} for (t, why), p in zip(items, after)]
    return sorted(out, key=lambda a: a["probability_after"] - a["probability_before"])


def fixed(model: Model, rows: list[tuple[dict, dict | None]]) -> tuple[list[dict], list[float]]:
    """Each report with the fixes made one after another, keeping only those that lower its risk. Returns the rows and their risk."""
    best = [dict(cur) for cur, _ in rows]
    risk = score(model, rows)["probability"].tolist()
    for rule in RULES:
        tried = [dict(r) for r in best]
        done = [rule(r, features_from(r, prev)) for r, (_, prev) in zip(tried, rows)]
        after = score(model, [(r, prev) for r, (_, prev) in zip(tried, rows)])["probability"]
        for i, p in enumerate(after):
            if done[i] and p < risk[i]:
                best[i], risk[i] = tried[i], float(p)
    return best, risk


SCENARIOS = (("Sales fall 10%", {"revenue_pct": -0.10}), ("Costs rise 5%", {"cost_pct": 0.05}), ("Interest rates rise 2 points", {"rate_bp": 200}),
             ("Sales fall 10% and rates rise 2 points", {"revenue_pct": -0.10, "rate_bp": 200}), ("Sales grow 10%", {"revenue_pct": 0.10}))


def scenarios(model: Model, cur: dict, prev: dict | None = None) -> list[dict]:
    """What could happen next: the chance of failing as things stand, under a few shocks, and with the fixes made."""
    rows = [("As it stands", cur, "now")] + [(name, shocked(cur, **shock), "shock") for name, shock in SCENARIOS] + [("With the fixes", fixed(model, [(cur, prev)])[0][0], "fix")]
    probs = score(model, [(row, prev) for _, row, _ in rows])["probability"]
    return [{"name": name, "kind": kind, "probability": float(p)} for (name, _, kind), p in zip(rows, probs)]
