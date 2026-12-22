"""News-to-company impact: an event type means different shocks to different sectors, and the same shock moves a firm's
distress risk by how much buffer it has. Impact is the change in modelled distress probability, never a price forecast.

The shock sizes below are illustrative assumptions (a typical bad week for that channel), kept in one table so a reader can
change them. They are not estimated from data.
"""
from . import actions
from .risk import Model

# event -> sector -> (revenue %, cost %, rate bp, extra inventory days, channel)
SHOCKS: dict[str, dict[str, tuple]] = {
    "supply_chain": {
        "Retail": (-0.02, 0.04, 0, 30, "longer lead times tie up inventory and raise freight costs"),
        "Manufacturing": (-0.02, 0.03, 0, 30, "input delays tie up inventory and raise freight costs"),
        "Technology": (-0.02, 0.02, 0, 20, "component delays hold back shipments"),
        "Transportation": (-0.04, 0.03, 0, 0, "disruption cuts volumes and forces costly rerouting"),
        "Construction": (-0.02, 0.04, 0, 20, "material delays raise costs and slow billing"),
        "Healthcare": (0.0, 0.02, 0, 15, "supply delays raise input costs"),
        "Food and agriculture": (-0.02, 0.03, 0, 20, "spoilage and rerouting raise costs"),
        "Hospitality and leisure": (-0.02, 0.02, 0, 0, "supply delays raise food and goods costs"),
    },
    "commodity": {
        "Manufacturing": (0.0, 0.05, 0, 10, "higher input prices squeeze margins"),
        "Transportation": (0.0, 0.08, 0, 0, "fuel is a large share of costs"),
        "Utilities": (0.0, 0.04, 0, 0, "fuel and purchased-power costs rise"),
        "Retail": (0.0, 0.02, 0, 0, "freight and goods costs rise"),
        "Construction": (0.0, 0.04, 0, 0, "materials and fuel cost more"),
        "Services": (0.0, 0.01, 0, 0, "operating costs rise a little"),
        "Food and agriculture": (0.0, 0.05, 0, 0, "feed, fertiliser and fuel cost more"),
        "Hospitality and leisure": (0.0, 0.03, 0, 0, "food, energy and fuel cost more"),
        "Mining and materials": (0.0, 0.03, 0, 0, "energy is a large share of costs"),
    },
    "macro_rates": {s: (-0.01, 0.0, 100, 0, "higher rates raise interest cost and soften demand")
                    for s in ("Retail", "Manufacturing", "Technology", "Energy", "Healthcare", "Transportation", "Services", "Financial services",
                     "Hospitality and leisure", "Telecom and media", "Mining and materials", "Food and agriculture")}
    | {"Real estate": (-0.03, 0.0, 150, 0, "financing cost and property values are rate-sensitive"),
       "Utilities": (0.0, 0.0, 100, 0, "capital-heavy balance sheets reprice with rates"),
       "Construction": (-0.04, 0.0, 100, 0, "projects and buyers depend on financing")},
    "regulatory_legal": {
        "Healthcare": (-0.02, 0.03, 0, 0, "compliance cost and reimbursement risk"),
        "Technology": (-0.01, 0.03, 0, 0, "compliance and legal costs"),
        "Energy": (-0.02, 0.03, 0, 0, "permitting and compliance costs"),
        "Services": (0.0, 0.02, 0, 0, "compliance costs"),
    },
    "demand": {s: (-0.05, 0.01, 0, 0, "weaker orders and sales") for s in
               ("Retail", "Manufacturing", "Technology", "Services", "Construction", "Transportation", "Real estate", "Energy",
                "Hospitality and leisure", "Telecom and media", "Mining and materials", "Food and agriculture")},
    "credit_event": {s: (0.0, 0.0, 150, 0, "tighter credit raises the cost of refinancing") for s in
                     ("Retail", "Manufacturing", "Technology", "Energy", "Healthcare", "Transportation", "Utilities",
                      "Real estate", "Services", "Construction", "Financial services", "Hospitality and leisure", "Telecom and media",
                      "Mining and materials", "Food and agriculture")},
}
for _event in ("supply_chain", "commodity", "macro_rates", "demand", "credit_event"):
    SHOCKS[_event]["Wholesale"] = SHOCKS[_event]["Retail"]  # Distributors buy, stock and resell, so they take the same shocks.
EVENT_LABELS = {"supply_chain": "Supply chain or logistics shock", "commodity": "Commodity or input price shift",
                "macro_rates": "Rates, inflation or macro pressure", "regulatory_legal": "Regulatory or legal event",
                "demand": "Demand shift", "credit_event": "Credit or distress event"}


def shock_for(event: str, sector: str) -> tuple | None:
    return SHOCKS.get(event, {}).get(sector)


def firm_impact(model: Model, cik: str, event: str, sector: str) -> dict | None:
    shock = shock_for(event, sector)
    result = shock and actions.stress(model, cik, *shock[:4])
    if not result:
        return None
    before, after = result["before"]["probability"], result["after"]["probability"]
    return {"event": event, "channel": shock[4], "probability_before": before, "probability_after": after, "delta": after - before,
            "breaches": result["breaches"], "shock": {"revenue_pct": shock[0], "cost_pct": shock[1], "rate_bp": shock[2], "supply_days": shock[3]}}


def exposed(model: Model, event: str, sectors: list[str], limit: int = 5) -> list[dict]:
    """Firms in the affected sectors ranked by how far this event would move their distress probability."""
    cohort = [(cik, row["sector"]) for cik, (row, _) in actions.pairs(model).items()
              if row["sector"] in sectors and shock_for(event, row["sector"])]
    if not cohort:
        return []
    rows, meta = [], []
    for cik, sector in cohort:
        shock = shock_for(event, sector)
        cur, prev = actions.pairs(model)[cik]
        rows.append((cur, prev)); rows.append((actions.shocked(cur, *shock[:4]), prev)); meta.append((cik, sector, cur))
    out = actions.score(model, rows)
    ranked = []
    for i, (cik, sector, cur) in enumerate(meta):
        a, b = float(out["probability"].iloc[2 * i]), float(out["probability"].iloc[2 * i + 1])
        ranked.append({"cik": cik, "name": cur["name"], "sector": sector, "probability_before": a, "probability_after": b, "delta": b - a,
                       "channel": shock_for(event, sector)[4]})
    return sorted(ranked, key=lambda r: -r["delta"])[:limit]
