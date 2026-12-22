"""The words behind a failure: the company's own bankruptcy notice (8-K Item 1.03) and the reasons management gave in its last annual report.

Both are read from SEC EDGAR the first time a failed company is opened, then kept in the database. Every line is quoted from the filing.
"""
import json
import re

from . import causal, edgar, rag, reasons, store, text

NOTICE = re.compile(r"item\s*1\.03\.?[\s.]*bankruptcy\s+or\s+receivership[\s.]*", re.I)
NEXT_ITEM = re.compile(r"\bitem\s*\d\.\d\d\b", re.I)
BOILERPLATE = re.compile(r"incorporated (?:herein )?by reference|forward-looking|jointly administer|under the caption|first.day|debtors?.in.possession|\bmotions?\b|available online|duly caused|hereunto|/s/|introductory note|^the information (?:set forth |contained )?in item", re.I)
DEFINED = re.compile(r"\s*\((?:(?:the|each|collectively|together|such|as|or)\b[^()]*)?[“\"][^()]*\)", re.I)
ABBREVIATED = re.compile(r"(?:\b(?:Inc|Corp|Co|Ltd|No|Mr|Ms|v|[A-Z])|U\.S|et al)\.$")


def _tidy(body: str) -> str:
    return re.sub(r"(?:\s*\.){2,}", ".", re.sub(r"\s+", " ", body)).strip()


def _sentences(body: str) -> list[str]:
    """Sentences without the legal definitions in brackets, and not cut at "Inc." or "U.S."."""
    out = []
    for s in text.sentences(DEFINED.sub("", body)):
        if out and ABBREVIATED.search(out[-1]):
            out[-1] += " " + s
        else:
            out.append(s)
    return out


def notice(url: str) -> dict:
    """The first plain sentences of the bankruptcy notice."""
    body = _tidy(rag._html_text(edgar.get(url).decode("utf-8", errors="replace")))
    found = NOTICE.search(body)
    section = body[found.end(): found.end() + 12_000] if found else ""
    stop = NEXT_ITEM.search(section, 40)
    section = section[: stop.start()] if stop else section
    keep = [s for s in _sentences(section) if len(s) > 40 and not BOILERPLATE.search(s)]
    if not keep:  # Some notices only point to another item of the same filing.
        keep = [s for s in _sentences(body) if re.search(r"chapter (?:7|11)|voluntary petition|receivership", s, re.I) and not BOILERPLATE.search(s)]
    return {"url": url, "sentences": [s for i, s in enumerate(keep) if i == 0 or len(s) < 400][:2]}


def last_10k(cik: str, before: str | None) -> dict | None:
    """The latest annual report filed before a date, looking through the older index files when needed."""
    sub = edgar.get_json(f"{edgar.DATA}/submissions/CIK{cik}.json").get("filings", {})
    pages = [sub.get("recent", {})]
    older = [f["name"] for f in sub.get("files", []) if not before or f.get("filingFrom", "") <= before]
    while pages:
        page = pages.pop(0)
        for form, filed, period, accession, document in zip(*(page.get(k, []) for k in ("form", "filingDate", "reportDate", "accessionNumber", "primaryDocument"))):
            if form in ("10-K", "10-KT", "10-K405") and document and (not before or filed < before):
                return {"filed": filed, "period": period, "url": f"{edgar.WWW}/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/{document}"}
        if older:
            pages.append(edgar.get_json(f"{edgar.DATA}/submissions/{older.pop(0)}"))
    return None


def explained(cik: str, before: str | None) -> dict | None:
    """What management said drove the figures in that report, most confident first."""
    report = last_10k(cik, before)
    if not report:
        return None
    body = rag._html_text(edgar.get(report["url"]).decode("utf-8", errors="replace"))
    lines = [s for s in text.sentences(_tidy(reasons.item7(body))) if reasons.usable(s)]
    chances = causal.predict(lines) if causal.ready() else []
    ranked = sorted(((float(p), s) for p, s in zip(chances, lines) if p >= reasons.KEEP), reverse=True)[:40]
    rated = reasons._rate([s for _, s in ranked]) or [(None, None)] * len(ranked)
    told = [{"text": s, "sentiment": label} for (_, s), (label, _) in zip(ranked, rated)]
    bad = [t for t in told if t["sentiment"] == "negative"]
    return report | {"reasons": (bad or told)[:5], "read": len(lines), "causal": len(ranked), "negative": len(bad)}


def words(cik: str, failed: str | None) -> dict:
    """Both parts, cached. A part that could not be read is None and is tried again next time."""
    key = f"words:{cik}"
    saved = store.get_meta(key)
    if saved:
        return json.loads(saved)
    out = {"notice": None, "report": None}
    link = store.get_meta("bankruptcy:" + cik)
    for part, read in (("notice", (lambda: notice(link)) if link else None), ("report", lambda: explained(cik, failed))):
        try:
            out[part] = read() if read else None
        except (OSError, ValueError, KeyError, edgar.ContactMissing):
            out[part] = None
    if out["report"]:
        store.set_meta(key, json.dumps(out))
    return out
