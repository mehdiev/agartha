"""Automated news ingestion from free public feeds: fetch politely, parse, deduplicate, timestamp, tag, store.

No scraping and no paid API. Each feed is fetched with a conditional GET (ETag / Last-Modified), at most one request a
second per host, with retry and back-off on 429 and 5xx. A feed that fails is skipped and reported; the others still run.
SEC feeds need a descriptive User-Agent with a contact; set AGARTHA_EDGAR_CONTACT, otherwise they are skipped.
Run on a schedule with `python -m agartha.jobs news --every 30`, or once from cron or Task Scheduler.
"""
import hashlib
import html
import json
import os
import re
import sqlite3
import time
import xml.etree.ElementTree as ET
from contextlib import closing
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from . import store

GOOGLE = "https://news.google.com/rss/search?hl=en-US&gl=US&ceid=US:en&q="
FEEDS = [  # (name, url, needs SEC contact)
    ("SEC 8-K filings", "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&count=100&output=atom", True),
    ("SEC press releases", "https://www.sec.gov/news/pressreleases.rss", True),
    ("Federal Reserve", "https://www.federalreserve.gov/feeds/press_all.xml", False),
    ("EIA Today in Energy", "https://www.eia.gov/rss/todayinenergy.xml", False),
    ("BBC Business", "https://feeds.bbci.co.uk/news/business/rss.xml", False),
    ("News: supply chain", GOOGLE + "supply+chain+OR+shipping+OR+%22port+strike%22+OR+freight+when:2d", False),
    ("News: credit and defaults", GOOGLE + "%22chapter+11%22+OR+bankruptcy+OR+%22going+concern%22+OR+%22debt+default%22+when:2d", False),
    ("News: rates and inflation", GOOGLE + "inflation+OR+%22interest+rates%22+OR+%22central+bank%22+when:2d", False),
]
KEEP_DAYS = 60
MIN_GAP = 1.0  # seconds between requests to one host
_last_hit: dict[str, float] = {}

EVENTS = {  # first match wins ties; checked by keyword count
    "credit_event": r"bankruptcy|chapter 11|chapter 7|going concern|default(?:s|ed)?\b|downgrad|covenant|insolven|restructuring|forbearance|delist",
    "supply_chain": r"supply chain|shipping|freight|\bport\b|ports\b|strike|shortage|logistics|container|tanker|rerout|canal|strait|tariff|embargo",
    "commodity": r"\boil\b|crude|brent|natural gas|\blng\b|copper|steel|aluminum|wheat|corn|fertili[sz]er|lithium|commodit|fuel prices?|gasoline|diesel",
    "macro_rates": r"inflation|\bcpi\b|interest rates?|rate (?:cut|hike|decision)|federal reserve|\bfed\b|\becb\b|central bank|treasury yield|recession|\bgdp\b",
    "regulatory_legal": r"\bsec\b|lawsuit|antitrust|\bfine[sd]?\b|sanction|regulator|investigation|subpoena|settlement|ban(?:s|ned)?\b|recall|\bfda\b|compliance",
    "demand": r"consumer spending|retail sales|demand|orders|layoffs?|job cuts|slowdown|weak sales|guidance cut|profit warning|bookings",
}
SECTORS = {
    "Energy": r"\boil\b|crude|natural gas|\blng\b|refiner|pipeline|opec|drilling|petroleum",
    "Transportation": r"shipping|freight|airline|\bport\b|ports\b|trucking|railroad|tanker|container|logistics|cargo",
    "Retail": r"retail|retailer|consumer spending|e-commerce|store closures?|shoppers|restaurant",
    "Manufacturing": r"manufactur|factory|steel|aluminum|chemical|auto(?:maker|motive)|machinery|industrial",
    "Technology": r"semiconductor|\bchips?\b|software|cloud|\bai\b|data center|hardware",
    "Healthcare": r"pharma|drug|hospital|biotech|medical|health(?:care| insurer)|\bfda\b",
    "Utilities": r"utility|utilities|power grid|electricity|nuclear|renewable",
    "Real estate": r"real estate|mortgage|housing|property|\breit\b|commercial property|office vacanc",
    "Construction": r"construction|homebuilder|building materials|infrastructure|contractor",
    "Services": r"staffing|consulting|education",
    "Financial services": r"\bbank(?:s|ing)?\b|lender|insurer|credit union|asset manager|private credit|brokerage",
    "Hospitality and leisure": r"hotel|travel|leisure|casino|cruise|tourism|resort",
    "Telecom and media": r"telecom|broadband|wireless|streaming|broadcast|publisher|advertis",
    "Mining and materials": r"\bmining\b|\bminer\b|lithium|copper|iron ore|coal|gold price|fertili[sz]er",
    "Food and agriculture": r"agricultur|farm|crop|grain|wheat|food (?:prices|makers?)|grocery",
}
SEC_ITEMS = {"1.02": "termination of a material agreement", "1.03": "bankruptcy or receivership", "2.04": "obligation accelerated",
             "2.06": "material impairment", "3.01": "delisting notice", "4.02": "non-reliance on prior financials"}
DISTRESS_ITEMS = {"1.03", "2.04", "3.01", "4.02"}


def agent(needs_contact: bool) -> str | None:
    if not needs_contact:
        return "Agartha-FeedReader/1.0 (+public RSS reader)"
    contact = os.getenv("AGARTHA_EDGAR_CONTACT", "").strip()
    return f"Agartha research {contact}" if contact else None


def clean(text: str, limit: int = 400) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()[:limit]


def parse(body: bytes) -> list[dict]:
    """Parse RSS 2.0 or Atom into title, link, summary, published (ISO UTC)."""
    root = ET.fromstring(body)
    out = []
    for node in root.iter():
        tag = node.tag.rsplit("}", 1)[-1]
        if tag not in ("item", "entry"):
            continue
        field = {c.tag.rsplit("}", 1)[-1]: c for c in node}
        link = field["link"].get("href") or field["link"].text or "" if "link" in field else ""
        out.append({"title": clean(pick(field, "title"), 300), "link": link.strip(),
                    "summary": clean(pick(field, "description", "summary", "content")),
                    "published": iso(pick(field, "pubDate", "updated", "published") or None)})
    return [i for i in out if i["title"]]


def pick(field: dict, *names: str) -> str:
    return next((field[n].text for n in names if n in field and field[n].text), "")


def iso(text: str | None) -> str:
    now = datetime.now(timezone.utc)
    if not text:
        return now.isoformat(timespec="seconds")
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        try:
            when = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return now.isoformat(timespec="seconds")
    when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
    return min(when.astimezone(timezone.utc), now).isoformat(timespec="seconds")


def item_id(title: str) -> str:
    """Same story from two feeds hashes alike: case, punctuation and a trailing ' - Source' are ignored."""
    core = re.sub(r"\s+-\s+[^-]{2,40}$", "", title.lower())
    return hashlib.sha1(re.sub(r"[^a-z0-9]+", " ", core).strip().encode()).hexdigest()[:20]


def classify(title: str, summary: str) -> tuple[str, list[str]]:
    text = f"{title} {summary}".lower()
    counts = {event: len(re.findall(rx, text)) for event, rx in EVENTS.items()}
    best = max(counts, key=lambda e: counts[e])
    event = best if counts[best] else "other"
    return event, [s for s, rx in SECTORS.items() if re.search(rx, text)]


def sec_tags(item: dict) -> tuple[str | None, str | None]:
    """For an EDGAR 8-K atom entry: the filer's CIK and the most serious item number, if any."""
    match = re.search(r"\((\d{10})\)", item["title"])
    items = re.findall(r"Item (\d\.\d\d)", item["summary"])
    return (match.group(1) if match else None), (next((i for i in items if i in DISTRESS_ITEMS), None))


def name_core(name: str) -> str:
    return re.sub(r"\b(inc|corp|corporation|co|ltd|plc|holdings|group|company)\b\.?", "", name.lower()).strip(" ,.")


def throttle(url: str):
    host = urlsplit(url).netloc
    wait = MIN_GAP - (time.monotonic() - _last_hit.get(host, 0))
    if wait > 0:
        time.sleep(wait)
    _last_hit[host] = time.monotonic()


def fetch(name: str, url: str, user_agent: str, tries: int = 3) -> tuple[str, bytes | None]:
    saved = json.loads(store.get_meta("feed:" + name, "{}"))
    headers = {"User-Agent": user_agent, "Accept-Encoding": "identity"}
    for key, header in (("etag", "If-None-Match"), ("modified", "If-Modified-Since")):
        if saved.get(key):
            headers[header] = saved[key]
    for attempt in range(tries):
        throttle(url)
        try:
            with urlopen(Request(url, headers=headers), timeout=15) as response:
                store.set_meta("feed:" + name, json.dumps({"etag": response.headers.get("ETag"), "modified": response.headers.get("Last-Modified")}))
                return "ok", response.read(3_000_000)
        except HTTPError as error:
            if error.code == 304:
                return "unchanged", None
            if error.code in (429, 500, 502, 503, 504) and attempt < tries - 1:
                time.sleep(min(float(error.headers.get("Retry-After", 2 ** attempt * 2)), 30))
                continue
            return f"http {error.code}", None
        except (URLError, TimeoutError, OSError) as error:
            if attempt < tries - 1:
                time.sleep(2 ** attempt)
                continue
            return f"network error: {getattr(error, 'reason', error)}", None
    return "failed", None


def refresh(feeds=None) -> list[dict]:
    """Fetch every feed once, store new items, drop old ones. Returns one status row per feed."""
    firms = store.read("SELECT cik, name FROM firms")
    cores = [(c, name_core(n)) for c, n in zip(firms["cik"], firms["name"]) if len(name_core(n)) >= 5]
    report = []
    for name, url, needs_contact in feeds or FEEDS:
        ua = agent(needs_contact)
        if ua is None:
            report.append({"feed": name, "status": "skipped: set AGARTHA_EDGAR_CONTACT", "new": 0})
            continue
        status, body = fetch(name, url, ua)
        added = 0
        if body:
            try:
                items = parse(body)
            except ET.ParseError:
                status, items = "unreadable feed", []
            rows = []
            for item in items[:200]:
                event, sectors = classify(item["title"], item["summary"])
                cik, distress = sec_tags(item) if needs_contact and "8-K" in name else (None, None)
                if distress:
                    event = "credit_event"
                text = f"{item['title']} {item['summary']}".lower()
                ciks = sorted({c for c, core in cores if re.search(rf"\b{re.escape(core)}\b", text)} | ({cik} if cik else set()))
                rows.append((item_id(item["title"]), item["published"], datetime.now(timezone.utc).isoformat(timespec="seconds"), name,
                             item["title"], item["link"], item["summary"], event, json.dumps(sectors), json.dumps(ciks)))
            with closing(store.connect()) as connection, connection:
                before = connection.total_changes
                connection.executemany("INSERT OR IGNORE INTO news VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
                added = connection.total_changes - before
        report.append({"feed": name, "status": status, "new": added})
        store.set_meta("feed_status:" + name, json.dumps({"status": status, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
    with closing(store.connect()) as connection, connection:
        connection.execute("DELETE FROM news WHERE published < ?", (cutoff,))
    store.set_meta("news_last_run", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return report


def recent(limit: int = 60, event: str | None = None, sector: str | None = None, days: int = 14) -> list[dict]:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    sql, params = "SELECT * FROM news WHERE published >= ? AND event != 'other'", [since]
    if event:
        sql += " AND event = ?"; params.append(event)
    if sector:
        sql += " AND sectors LIKE ?"; params.append(f'%"{sector}"%')
    frame = store.read(sql + " ORDER BY published DESC LIMIT ?", (*params, limit))
    rows = frame.to_dict("records")
    for row in rows:
        row["sectors"], row["ciks"] = json.loads(row["sectors"] or "[]"), json.loads(row["ciks"] or "[]")
    return rows


def feed_status() -> list[dict]:
    out = []
    for name, _, needs in FEEDS:
        saved = json.loads(store.get_meta("feed_status:" + name, "{}"))
        out.append({"feed": name, "status": saved.get("status", "not run yet"), "at": saved.get("at"), "needs_contact": needs})
    return out
