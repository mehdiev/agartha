"""Synthetic demo cohort, so every screen and test runs without network access or an SEC contact string.

These are NOT real companies. Each firm follows a hidden health path; failing firms decline over their last 3 years.
Because the generator and the model share assumptions, the validation numbers on this data prove only that the pipeline
runs. The app marks the data source as synthetic everywhere. Run `python -m agartha.jobs ingest` for real SEC filings.
"""
import numpy as np

from . import store

SECTORS = {"Retail": 1.3, "Manufacturing": 1.0, "Technology": 0.8, "Energy": 1.6, "Healthcare": 0.9,
           "Transportation": 1.4, "Utilities": 0.6, "Real estate": 1.1, "Services": 1.0, "Construction": 1.5,
           "Financial services": 0.9, "Hospitality and leisure": 1.4, "Telecom and media": 1.1, "Mining and materials": 1.5,
           "Food and agriculture": 0.8}
FIRST, LAST = 2012, 2024
WORDS = ("Northwind Harbor Granite Summit Cobalt Meridian Lantern Sterling Vector Ironbark Juniper Kestrel Maple Onyx Pioneer "
         "Quarry Ridge Silverline Tidewater Upland Verdant Westbrook Zenith Alder Beacon Copperfield Drift Evergreen Foxglove").split()
KINDS = {"Retail": "Stores", "Manufacturing": "Industries", "Technology": "Systems", "Energy": "Resources", "Healthcare": "Health",
         "Transportation": "Freight", "Utilities": "Power", "Real estate": "Properties", "Services": "Group", "Construction": "Builders",
         "Financial services": "Capital", "Hospitality and leisure": "Resorts", "Telecom and media": "Networks", "Mining and materials": "Minerals",
         "Food and agriculture": "Farms"}


def generate(firms: int = 520, seed: int = 7) -> int:
    rng = np.random.default_rng(seed)
    store.clear_firms()
    firm_rows, annual_rows = [], []
    sectors = list(SECTORS)
    for n in range(firms):
        sector = sectors[n % len(sectors)]
        stress = SECTORS[sector]
        cik = f"9{n:09d}"
        name = f"{WORDS[n % len(WORDS)]} {KINDS[sector]} {n // len(WORDS) + 1}"
        fails = rng.random() < 0.035 * stress * 2.2
        fail_year = int(rng.integers(FIRST + 4, LAST + 1)) if fails else None
        first = int(rng.integers(FIRST, FIRST + 3))
        health = float(rng.beta(5, 2))
        assets = float(np.exp(rng.normal(19.5, 1.6)))
        prev_rev = None
        last_year = (fail_year - 1) if fails else LAST
        for year in range(first, last_year + 1):
            drift = 0.0
            if fails and year >= fail_year - 4:
                drift = -0.17 * (year - (fail_year - 4) + 1) / 4 - 0.03
            health = float(np.clip(0.8 * health + 0.2 * 0.68 + rng.normal(0, 0.09) + drift, 0.02, 0.98))
            s = health
            assets *= float(np.exp(rng.normal(0.04 + 0.2 * (s - 0.5), 0.08)))
            liab = assets * float(np.clip(0.78 - 0.5 * s + rng.normal(0, 0.09), 0.1, 1.6))
            cur_liab = liab * float(np.clip(rng.normal(0.42 + 0.25 * (1 - s), 0.08), 0.15, 0.9))
            cur_assets = cur_liab * float(np.clip(0.45 + 2.0 * s + rng.normal(0, 0.4), 0.15, 5))
            cash = cur_assets * float(np.clip(0.12 + 0.35 * s + rng.normal(0, 0.09), 0.01, 0.8))
            revenue = assets * float(np.clip(rng.normal(0.9, 0.12), 0.3, 1.8))
            margin = -0.16 + 0.34 * s + float(rng.normal(0, 0.06))
            op_income = revenue * margin
            debt = liab * 0.5
            interest = debt * float(rng.uniform(0.035, 0.07))
            net_income = (op_income - interest) * (0.79 if op_income > interest else 1.0)
            dep = assets * 0.03
            cfo = net_income + dep - revenue * float(np.clip(rng.normal(0.01 + 0.05 * (1 - s), 0.012), -0.02, 0.12))
            row = dict(assets=assets, cur_assets=cur_assets, cur_liab=cur_liab, liab=liab, equity=assets - liab,
                       retained=(assets - liab) * 0.55, revenue=revenue, gross_profit=revenue * (0.18 + 0.2 * s),
                       op_income=op_income, net_income=net_income, interest_exp=interest, cfo=cfo, cash=cash, debt=debt,
                       receivables=revenue * (0.09 + 0.05 * (1 - s)), inventory=revenue * 0.1, ppe=assets * 0.34,
                       sga=revenue * 0.17, dep=dep)
            annual_rows.append((cik, f"{year}-12-31", f"{year + 1}-03-01", *[row[c] for c in store.RAW]))
            prev_rev = revenue
        bankrupt = f"{fail_year}-{int(rng.integers(3, 12)):02d}-15" if fails else None
        firm_rows.append((cik, name, f"S{n:03d}", None, sector, bankrupt))
    store.write("INSERT OR REPLACE INTO firms VALUES (?,?,?,?,?,?)", firm_rows)
    marks = ",".join("?" * (3 + len(store.RAW)))
    store.write(f"INSERT OR REPLACE INTO annual VALUES ({marks})", annual_rows)
    store.set_meta("source", "synthetic")
    store.set_meta("survivor_weight", "1")
    store.set_meta("data_end", f"{LAST + 1}-03-01")
    return len(firm_rows)
