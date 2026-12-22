"""SEC EDGAR ingestion: bankruptcy cohort, active-company sample, and annual financials from XBRL "company facts".

All endpoints are free and public. EDGAR's fair-access rules require a User-Agent that identifies you, so a contact string
is read from AGARTHA_EDGAR_CONTACT (for example "Jane Doe jane@example.com"); without it nothing is fetched. Requests stay
under 7 a second, are retried with back-off, and responses are cached on disk.

Labels: a firm is "failed" when it filed an 8-K with Item 1.03 (Bankruptcy or Receivership). Financials are taken from 10-K
filings and the value first reported for each period is kept, so later restatements cannot leak hindsight into a feature.
Financial-sector firms (SIC 6000-6299) are excluded: their balance sheets break ratios built for operating companies.
"""
import gzip
import hashlib
import json
import os
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from . import store

DATA, WWW = "https://data.sec.gov", "https://www.sec.gov"
FTS = "https://efts.sec.gov/LATEST/search-index"
MIN_GAP = 0.15
CACHE_DAYS = 7
_last = 0.0
_pace = Lock()

TAGS = {
    "assets": ["Assets"], "cur_assets": ["AssetsCurrent"], "cur_liab": ["LiabilitiesCurrent"], "liab": ["Liabilities"],
    "equity": ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
    "retained": ["RetainedEarningsAccumulatedDeficit"],
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueGoodsNet", "SalesRevenueServicesNet",
                "OilAndGasRevenue", "HealthCareOrganizationRevenue", "RealEstateRevenueNet"],
    "gross_profit": ["GrossProfit"], "op_income": ["OperatingIncomeLoss"],
    "pretax": ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
               "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"], "net_income": ["NetIncomeLoss", "ProfitLoss"],
    "interest_exp": ["InterestExpense", "InterestExpenseDebt", "InterestAndDebtExpense"],
    "cfo": ["NetCashProvidedByUsedInOperatingActivities"],
    "cash": ["CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],
    "debt": ["LongTermDebt", "DebtLongtermAndShorttermCombinedAmount", "LongTermDebtNoncurrent"],
    "receivables": ["AccountsReceivableNetCurrent", "ReceivablesNetCurrent"], "inventory": ["InventoryNet"],
    "ppe": ["PropertyPlantAndEquipmentNet"], "sga": ["SellingGeneralAndAdministrativeExpense"],
    "dep": ["DepreciationDepletionAndAmortization", "DepreciationAndAmortization", "Depreciation"],
}
FLOWS = {"revenue", "gross_profit", "op_income", "pretax", "net_income", "interest_exp", "cfo", "sga", "dep"}
NEEDED = ("assets", "liab", "cash", "revenue", "op_income", "net_income")
FORMS = {"10-K", "10-K/A", "10-KT"}


class ContactMissing(RuntimeError):
    pass


def user_agent() -> str:
    contact = os.getenv("AGARTHA_EDGAR_CONTACT", "").strip()
    if not contact:
        raise ContactMissing("Set AGARTHA_EDGAR_CONTACT to your own name and email (SEC fair-access policy), then retry.")
    return f"Agartha research {contact}"


def get_json(url: str, params: dict | None = None, tries: int = 4) -> dict:
    body = get(url + ("?" + urlencode(params) if params else ""), tries)
    return json.loads(body) if body else {}


def get(full: str, tries: int = 4) -> bytes:
    """One EDGAR page, cached on disk. Empty when it does not exist. The lock keeps all threads together under the rate limit."""
    global _last
    cache = store.path().parent / "edgar" / (hashlib.sha1(full.encode()).hexdigest() + ".gz")
    if cache.exists() and time.time() - cache.stat().st_mtime < CACHE_DAYS * 86400:
        return gzip.decompress(cache.read_bytes())
    for attempt in range(tries):
        with _pace:
            time.sleep(max(0, MIN_GAP - (time.monotonic() - _last)))
            _last = time.monotonic()
        try:
            with urlopen(Request(full, headers={"User-Agent": user_agent(), "Accept-Encoding": "identity"}), timeout=30) as response:
                body = response.read()
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_bytes(gzip.compress(body, 5))
            return body
        except HTTPError as error:
            if error.code == 404:
                return b""
            if error.code in (403, 429, 500, 502, 503) and attempt < tries - 1:
                time.sleep(min(float(error.headers.get("Retry-After", 2 ** (attempt + 1))), 60))
                continue
            raise
        except (URLError, TimeoutError):
            if attempt == tries - 1:
                raise
            time.sleep(2 ** attempt)
    return b""


def cik10(cik) -> str:
    return str(int(cik)).zfill(10)


def sector_for(sic: int | None) -> str | None:
    if sic is None:
        return None
    for low, high, name in ((6000, 6299, None), (100, 999, "Food and agriculture"), (2000, 2099, "Food and agriculture"),
                            (1000, 1099, "Mining and materials"), (1400, 1499, "Mining and materials"), (3300, 3399, "Mining and materials"),
                            (4800, 4899, "Telecom and media"), (2700, 2799, "Telecom and media"), (7800, 7899, "Telecom and media"),
                            (5800, 5899, "Hospitality and leisure"), (7000, 7099, "Hospitality and leisure"), (7900, 7999, "Hospitality and leisure"),
                            (5000, 5199, "Wholesale"), (1200, 1399, "Energy"), (2900, 2999, "Energy"), (4900, 4999, "Utilities"),
                            (1500, 1799, "Construction"), (4000, 4799, "Transportation"), (5200, 5999, "Retail"),
                            (6500, 6799, "Real estate"), (2830, 2836, "Healthcare"), (3840, 3851, "Healthcare"), (8000, 8099, "Healthcare"),
                            (3570, 3579, "Technology"), (3660, 3679, "Technology"), (7370, 7379, "Technology"),
                            (2000, 3999, "Manufacturing"), (7000, 8999, "Services")):
        if low <= sic <= high:
            return name
    return None


def annual_rows(facts: dict) -> list[dict]:
    """Turn companyfacts JSON into one dict per annual report (10-K only), dated when its balance sheet was first filed.

    Only figures filed with that report, or in an amendment within 120 days, are used. Later restatements would leak hindsight,
    and prior-year columns that first appear a year late are not reports of their own."""
    us = facts.get("facts", {}).get("us-gaap", {})
    reported: dict[str, date] = {}
    for e in us.get("Assets", {}).get("units", {}).get("USD", []):
        if e.get("form") in FORMS and "end" in e and "filed" in e:
            filed = date.fromisoformat(e["filed"])
            if (filed - date.fromisoformat(e["end"])).days <= 365:
                reported[e["end"]] = min(filed, reported.get(e["end"], filed))
    periods: dict[str, dict] = {}
    for item, tags in TAGS.items():
        for tag in tags:
            first: dict[str, dict] = {}
            for e in us.get(tag, {}).get("units", {}).get("USD", []):
                if e.get("form") not in FORMS or "end" not in e or "filed" not in e:
                    continue
                if e["end"] not in reported or (date.fromisoformat(e["filed"]) - reported[e["end"]]).days > 120:
                    continue
                if item in FLOWS:
                    if "start" not in e or not 350 <= (date.fromisoformat(e["end"]) - date.fromisoformat(e["start"])).days <= 380:
                        continue
                if e["end"] not in first or e["filed"] < first[e["end"]]["filed"]:
                    first[e["end"]] = e
            for end, e in first.items():
                periods.setdefault(end, {}).setdefault(item, (e["val"], e["filed"]))  # earlier aliases win
    rows = []
    for end, items in sorted(periods.items()):
        if "assets" not in items or not ("liab" in items or "equity" in items) or not ("revenue" in items or "net_income" in items):
            continue
        row = {k: v[0] for k, v in items.items()}
        if "liab" not in row:
            row["liab"] = row["assets"] - row["equity"]
        row.setdefault("equity", row["assets"] - row["liab"])
        if "op_income" not in row and "pretax" in row:
            row["op_income"] = row["pretax"] + row.get("interest_exp", 0)  # EBIT rebuilt when no operating line is tagged.
        row.update(period=end, filed=reported[end].isoformat())
        rows.append(row)
    return rows


def bankruptcies(year: int) -> dict[str, dict]:
    """Firms that filed an 8-K Item 1.03 in `year`: {cik: {name, date, sic}}, earliest filing per firm."""
    found: dict[str, dict] = {}
    start = 0
    while True:
        data = get_json(FTS, {"q": '"Item 1.03"', "forms": "8-K", "dateRange": "custom", "startdt": f"{year}-01-01",
                              "enddt": f"{year}-12-31", "from": start})
        hits = data.get("hits", {}).get("hits", [])
        for h in hits:
            s = h.get("_source", {})
            items = s.get("items") or []
            if (items and "1.03" not in items) or not s.get("ciks"):
                continue
            cik = cik10(s["ciks"][0])
            name = re.sub(r"\s*\(.*$", "", (s.get("display_names") or [""])[0]).strip()
            sic = next((int(x) for x in s.get("sics") or [] if str(x).isdigit()), None)
            if cik not in found or s["file_date"] < found[cik]["date"]:
                accession, _, document = h.get("_id", "").partition(":")
                found[cik] = {"name": name, "date": s["file_date"], "sic": sic,
                              "url": f"{WWW}/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/{document}"}
        start += len(hits)
        if not hits or start >= min(int(data.get("hits", {}).get("total", {}).get("value", 0)), 1000):
            return found


def save_firm(cik: str, name: str, ticker: str | None, sic: int | None, bankrupt: str | None, rows: list[dict]) -> bool:
    """Keep operating companies with usable statements: a balance sheet, sales, and at least $5M of assets."""
    sector = sector_for(sic)
    rows = [r for r in rows if all(r.get(k) is not None for k in NEEDED) and r["revenue"] > 0]
    if sector is None or len(rows) < 2 or rows[-1]["assets"] < 5e6:
        return False
    if bankrupt:
        rows = [r for r in rows if r["filed"] < bankrupt]
        if len(rows) < 2:
            return False
    store.write("INSERT OR REPLACE INTO firms VALUES (?,?,?,?,?,?)", [(cik, name, ticker, sic, sector, bankrupt)])
    marks = ",".join("?" * (3 + len(store.RAW)))
    store.write(f"INSERT OR REPLACE INTO annual VALUES ({marks})", [(cik, r["period"], r["filed"], *[r.get(c) for c in store.RAW]) for r in rows])
    return True


def _fetch(cik: str, sic: int | None) -> tuple[dict, dict]:
    sub = get_json(f"{DATA}/submissions/CIK{cik}.json")
    code = int(sub["sic"]) if str(sub.get("sic", "")).isdigit() else sic
    return sub, get_json(f"{DATA}/api/xbrl/companyfacts/CIK{cik}.json") if sector_for(code) else {}


def ingest(active: int = 400, from_year: int = 2011, to_year: int | None = None, say=print) -> dict:
    """Replace the loaded companies with real ones. Survivors are the 100 largest listed companies plus a random sample."""
    user_agent()  # Fail early and clearly if no contact is configured.
    to_year = to_year or date.today().year
    failed: dict[str, dict] = {}
    for year in range(from_year, to_year + 1):
        got = bankruptcies(year)
        failed.update({c: v for c, v in got.items() if c not in failed})
        say(f"bankruptcy filings {year}: {len(got)}", flush=True)
    tickers = get_json(f"{WWW}/files/company_tickers.json")
    pool = list(dict.fromkeys(c for c in (cik10(v["cik_str"]) for v in tickers.values()) if c not in failed))  # Largest first.
    sample = pool[:100] + random.Random(11).sample(pool[100:], min(max(active - 100, 0), len(pool[100:])))
    kept, cleared = {"failed": 0, "active": 0}, False
    for group, ciks in (("failed", sorted(failed)), ("active", sample)):
        with ThreadPoolExecutor(6) as threads:
            jobs = [(cik, threads.submit(_fetch, cik, failed.get(cik, {}).get("sic"))) for cik in ciks]
            for i, (cik, job) in enumerate(jobs, 1):
                try:
                    sub, facts = job.result()
                except (HTTPError, URLError, TimeoutError, ValueError) as error:
                    say(f"skip {cik}: {error}", flush=True)
                    continue
                if not cleared:
                    store.clear_firms()  # Only once real data is arriving, so a failed import leaves the old data in place.
                    cleared = True
                past = failed.get(cik, {}) if group == "failed" else {}
                sic = int(sub["sic"]) if str(sub.get("sic", "")).isdigit() else past.get("sic")
                if save_firm(cik, past.get("name") or sub.get("name") or cik, (sub.get("tickers") or [None])[0], sic, past.get("date"), annual_rows(facts)):
                    kept[group] += 1
                    if past:
                        store.set_meta("bankruptcy:" + cik, past["url"])
                if i % 50 == 0:
                    say(f"{group}: {i}/{len(ciks)} (kept {kept[group]})", flush=True)
    # Failures are all kept but survivors are sampled, so each survivor stands for this many when the real base rate is computed.
    store.set_meta("survivor_weight", str(len(pool) / max(len(sample), 1)))
    store.set_meta("source", "sec")
    store.set_meta("data_end", datetime.now().date().isoformat())
    return kept
