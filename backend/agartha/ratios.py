"""Financial ratios and the two classic scores, computed from raw annual items.

Altman Z'' (1995 variant for non-manufacturers and private firms) needs only book values:
Z'' = 6.56 WC/TA + 3.26 RE/TA + 6.72 EBIT/TA + 1.05 BookEquity/TL.  Below 1.1 is the distress zone, above 2.6 the safe zone.
Beneish M (8 variables, -1.78 cut-off) flags earnings that look manipulated; it needs two consecutive years.
Every ratio is None-safe: a missing input gives NaN, never a guess.
"""
import math

from .store import RAW

NAN = float("nan")

# Clipping stops one extreme filing (a tiny denominator) from dominating the model.
CLIP = {"current_ratio": (0, 5), "cash_ratio": (0, 3), "wc_assets": (-1, 1), "liab_assets": (0, 3), "equity_ratio": (-2, 1),
        "int_cov": (-20, 20), "cfo_liab": (-1, 1), "roa": (-1, 0.5), "op_margin": (-2, 1), "rev_growth": (-0.8, 2),
        "d_liab_assets": (-1, 1), "d_op_margin": (-1, 1), "altman_z": (-10, 20), "beneish_m": (-10, 10)}
LABELS = {
    "current_ratio": "Current ratio", "cash_ratio": "Cash vs short-term debts", "wc_assets": "Working capital / assets",
    "liab_assets": "Liabilities / assets", "equity_ratio": "Equity / assets", "int_cov": "Interest cover (EBIT / interest)",
    "cfo_liab": "Operating cash flow / liabilities", "roa": "Return on assets", "op_margin": "Operating margin",
    "rev_growth": "Revenue growth", "d_liab_assets": "Change in leverage", "d_op_margin": "Change in operating margin",
    "log_assets": "Size (log assets)", "altman_z": "Altman Z''", "beneish_m": "Beneish M",
}
MODEL_FEATURES = ["current_ratio", "cash_ratio", "wc_assets", "liab_assets", "equity_ratio", "int_cov", "cfo_liab", "roa",
                  "op_margin", "rev_growth", "d_liab_assets", "d_op_margin", "log_assets"]


def _num(value) -> float:
    return NAN if value is None else float(value)


def div(a, b) -> float:
    a, b = _num(a), _num(b)
    return a / b if b == b and a == a and abs(b) > 1e-9 else NAN


def clip(name: str, value: float) -> float:
    if value != value:
        return value
    low, high = CLIP[name]
    return min(max(value, low), high)


def altman(cur: dict) -> float:
    ta, tl = _num(cur.get("assets")), _num(cur.get("liab"))
    wc = _num(cur.get("cur_assets")) - _num(cur.get("cur_liab"))
    ebit = _num(cur.get("op_income"))
    parts = [6.56 * div(wc, ta), 3.26 * div(cur.get("retained"), ta), 6.72 * div(ebit, ta), 1.05 * div(cur.get("equity"), tl)]
    return sum(parts) if all(p == p for p in parts) else NAN


def beneish(cur: dict, prev: dict | None) -> float:
    if not prev:
        return NAN
    c = {k: _num(cur.get(k)) for k in RAW}
    p = {k: _num(prev.get(k)) for k in RAW}
    try:
        gm = lambda d: div(d["gross_profit"], d["revenue"])
        dsri = div(div(c["receivables"], c["revenue"]), div(p["receivables"], p["revenue"]))
        gmi = div(gm(p), gm(c))
        aqi = div(1 - div(c["cur_assets"] + c["ppe"], c["assets"]), 1 - div(p["cur_assets"] + p["ppe"], p["assets"]))
        sgi = div(c["revenue"], p["revenue"])
        depi = div(div(p["dep"], p["dep"] + p["ppe"]), div(c["dep"], c["dep"] + c["ppe"]))
        sgai = div(div(c["sga"], c["revenue"]), div(p["sga"], p["revenue"]))
        lvgi = div(div(c["cur_liab"] + c["debt"], c["assets"]), div(p["cur_liab"] + p["debt"], p["assets"]))
        tata = div(c["net_income"] - c["cfo"], c["assets"])
    except KeyError:
        return NAN
    parts = [dsri, gmi, aqi, sgi, depi, sgai, lvgi, tata]
    if any(x != x for x in parts):
        return NAN
    return -4.84 + 0.920 * dsri + 0.528 * gmi + 0.404 * aqi + 0.892 * sgi + 0.115 * depi - 0.172 * sgai + 4.679 * tata - 0.327 * lvgi


def zone(z: float) -> str:
    return "unknown" if z != z else "distress" if z < 1.1 else "grey" if z < 2.6 else "safe"


def features_from(cur: dict, prev: dict | None = None) -> dict:
    """All ratios for one firm-year. `prev` is the prior fiscal year, used for changes and the Beneish M-score."""
    ta = _num(cur.get("assets"))
    op_cov = NAN
    interest = _num(cur.get("interest_exp"))
    ebit = _num(cur.get("op_income"))
    if interest == interest and interest > 0:
        op_cov = div(ebit, interest)
    elif ebit == ebit and (interest == interest or not _num(cur.get("debt")) > 0):
        op_cov = 20.0 if ebit > 0 else 0.0  # No interest bill: cover is at the cap if profitable. Debt without a reported bill stays unknown.
    f = {
        "current_ratio": div(cur.get("cur_assets"), cur.get("cur_liab")),
        "cash_ratio": div(cur.get("cash"), cur.get("cur_liab")),
        "wc_assets": div(_num(cur.get("cur_assets")) - _num(cur.get("cur_liab")), ta),
        "liab_assets": div(cur.get("liab"), ta),
        "equity_ratio": div(cur.get("equity"), ta),
        "int_cov": op_cov,
        "cfo_liab": div(cur.get("cfo"), cur.get("liab")),
        "roa": div(cur.get("net_income"), ta),
        "op_margin": div(cur.get("op_income"), cur.get("revenue")),
        "log_assets": math.log(ta) if ta == ta and ta > 0 else NAN,
        "rev_growth": NAN, "d_liab_assets": NAN, "d_op_margin": NAN,
    }
    if prev:
        f["rev_growth"] = div(cur.get("revenue"), prev.get("revenue")) - 1
        f["d_liab_assets"] = f["liab_assets"] - div(prev.get("liab"), prev.get("assets"))
        f["d_op_margin"] = f["op_margin"] - div(prev.get("op_income"), prev.get("revenue"))
    f["altman_z"] = altman(cur)
    f["beneish_m"] = beneish(cur, prev)
    return {k: clip(k, v) if k in CLIP else v for k, v in f.items()}
