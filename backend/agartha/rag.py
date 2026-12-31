"""Research library and question answering. Papers from PwC and other firms that publish on insolvency, credit and
markets are stored as text, split into passages, and searched with BM25 plus TF-IDF (text.search).

Answers cite passages as [1], [2]. With ANTHROPIC_API_KEY set, Claude writes the answer from the retrieved passages
only; without it, the best passages are returned as they are. Nothing leaves the machine except the question and
the retrieved passages, and only when the key is set."""
import hashlib
import io
import ipaddress
import os
import re
import socket
from datetime import datetime, timezone
from html import unescape
from urllib.parse import urljoin, urlparse

import httpx

from . import store, text

MAX_BYTES = 30_000_000
AGENT = "Mozilla/5.0 (compatible; AgarthaResearch/3.0)"
MODEL = "claude-sonnet-5-5"

PUBLISHERS = {"pwc": "PwC", "deloitte": "Deloitte", "ey.com": "EY", "kpmg": "KPMG", "mckinsey": "McKinsey",
              "allianz": "Allianz Trade", "coface": "Coface", "atradius": "Atradius", "bis.org": "BIS", "imf.org": "IMF",
              "federalreserve": "Federal Reserve", "sec.gov": "SEC"}

# Public papers, fetched on request by `python -m agartha.jobs docs`. All are freely distributed by their publishers.
SEED = [
    "https://www.pwc.com/gx/en/services/deals/global-insolvency-report-2025-26.html",
    "https://www.pwc.com/gx/en/deals/pdf/global-insolvency-report-2025-26-united-states.pdf",
    "https://www.pwc.com/gx/en/deals/pdf/global-insolvency-report-2025-26-united-kingdom.pdf",
    "https://www.pwc.com/gx/en/deals/pdf/global-insolvency-report-2025-26-real-estate.pdf",
    "https://www.pwc.com/us/en/services/consulting/deals/assets/pwc-board-guide-to-financial-distress.pdf",
    "https://pwc.co.uk/business-recovery/assets/pdf/restructuring-trends-a-global-view.pdf",
    "https://www.pwc.ie/reports/restructuring-update-q1-2026.html",
    "https://www.pwc.ie/reports/restructuring-update-q4-2025.html",
    "https://pwc.com/us/en/services/deals/library/bankruptcy-outlook.html",
    "https://www.pwc.co.uk/services/business-restructuring/cash-improvement-and-liquidity-management.html",
    "https://www.pwc.com/gx/en/services/deals/trends/2026/financial-services.html",
    "https://www.pwc.com/gx/en/services/deals/trends/2026/private-equity.html",
    "https://www.pwc.com/us/en/library/economist/annual-outlook-2026.html",
    "https://www.pwc.com/gx/en/research-insights/global-economy-watch-projections.html",
    "https://www.pwc.co.uk/economic-services/assets/2026-economic-predictions.pdf",
    "https://www.pwc.ro/en/survey/pwc-global-crisis-resilience-survey-2023.pdf",
    "https://www.pwc.com/gx/en/crisis/pwc-global-crisis-survey-2021.pdf",
    "https://www.allianz-trade.com/en_global/news-insights/economic-insights/global-insolvency-report-2026.html",
]

_cache: dict = {}


def publisher_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return next((name for key, name in PUBLISHERS.items() if key in host), host.removeprefix("www.") or "Uploaded")


def _check_public(url: str) -> None:
    """Refuse anything but http(s) to a public address, so the fetch cannot reach the user's own network."""
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Only http and https links can be added.")
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(parts.hostname, parts.port or 443)}
    except socket.gaierror:
        raise ValueError("That address does not resolve.")
    if any(not ipaddress.ip_address(a).is_global for a in addresses):
        raise ValueError("That address is not on the public internet.")


def _html_text(markup: str) -> str:
    markup = re.sub(r"(?is)<(script|style|nav|footer|header|noscript|svg)\b.*?</\1>", " ", markup)
    markup = re.sub(r"(?i)</(p|div|li|h[1-6]|tr|br)\s*>", ".\n", markup)
    return re.sub(r"[ \t\r\f]+", " ", unescape(re.sub(r"<[^>]+>", " ", markup)))


def _pdf_text(raw: bytes) -> str:
    from pypdf import PdfReader
    return "\n".join((page.extract_text() or "") for page in PdfReader(io.BytesIO(raw)).pages)


def fetch(url: str) -> dict:
    """Download one public page or PDF and return {title, text}. Follows at most three redirects, re-checking each."""
    with httpx.Client(timeout=40, headers={"User-Agent": AGENT}, follow_redirects=False) as client:
        for _ in range(4):
            _check_public(url)
            with client.stream("GET", url) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers.get("location", ""))
                    continue
                response.raise_for_status()
                raw = b""
                for part in response.iter_bytes():
                    raw += part
                    if len(raw) > MAX_BYTES:
                        raise ValueError("That file is larger than 30 MB.")
                kind, encoding = response.headers.get("content-type", "").lower(), response.encoding or "utf-8"
            break
        else:
            raise ValueError("Too many redirects.")
    if "pdf" in kind or raw[:5] == b"%PDF-":
        body, title = _pdf_text(raw), urlparse(url).path.rsplit("/", 1)[-1].removesuffix(".pdf").replace("-", " ")
    else:
        markup = raw.decode(encoding, errors="replace")
        found = re.search(r"(?is)<title[^>]*>(.*?)</title>", markup)
        body, title = _html_text(markup), re.sub(r"\s+", " ", unescape(found.group(1))).strip() if found else urlparse(url).path
    return {"title": title[:200] or url, "text": body}


def add(title: str, body: str, url: str = "", publisher: str = "") -> dict:
    body = re.sub(r"\s+", " ", body).strip()
    if len(body.split()) < 60:
        raise ValueError("Not enough readable text (under 60 words). Scanned PDFs need OCR first.")
    ident = hashlib.sha1((url or title).encode()).hexdigest()[:16]
    now = datetime.now(timezone.utc).isoformat()  # Microseconds: a document replaced in the same second must look new.
    store.write("INSERT OR REPLACE INTO docs(id, title, publisher, url, added, words, body) VALUES(?,?,?,?,?,?,?)",
                [(ident, title.strip()[:200], (publisher or publisher_of(url))[:60], url, now, len(body.split()), body)])
    return {"id": ident, "title": title, "words": len(body.split())}


def add_file(name: str, raw: bytes, title: str = "", publisher: str = "") -> dict:
    """Add an uploaded PDF, HTML or text file."""
    if len(raw) > MAX_BYTES:
        raise ValueError("That file is larger than 30 MB.")
    if raw[:5] == b"%PDF-" or name.lower().endswith(".pdf"):
        body = _pdf_text(raw)
    else:
        body = raw.decode("utf-8", errors="replace")
        body = _html_text(body) if re.search(r"(?i)<(html|body|p|div)\b", body) else body
    return add(title or name.rsplit(".", 1)[0].replace("_", " ").replace("-", " "), body, url=f"upload:{name}:{len(raw)}", publisher=publisher)


def add_url(url: str) -> dict:
    page = fetch(url.strip())
    return add(page["title"], page["text"], url.strip())


def library() -> list[dict]:
    return store.read("SELECT id, title, publisher, url, added, words FROM docs ORDER BY publisher, title").to_dict("records")


def remove(ident: str) -> None:
    store.write("DELETE FROM docs WHERE id = ?", [(ident,)])


def _passages() -> list[dict]:
    # Every document counts: with only a count and a date, swapping two documents in the same second went unnoticed.
    key = tuple(store.read("SELECT id, added FROM docs ORDER BY id").itertuples(index=False, name=None))
    passages = _cache.get("passages")
    if passages is None or _cache.get("key") != key:
        passages = []
        for row in store.read("SELECT id, title, publisher, url, body FROM docs").itertuples():
            for chunk in text.chunks(row.body, row.title):
                passages.append({**chunk, "doc_id": row.id, "publisher": row.publisher, "url": row.url})
        _cache.update(key=key, passages=passages)
    return passages


def _generate(question: str, found: list[dict], brief: str = "") -> str | None:
    key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not key:
        return None
    context = "\n\n".join(f"{p['id']} ({p['publisher']}, {p['doc']}): {p['text']}" for p in found)
    if brief:
        prompt = ("You are a restructuring consultant. Use the company facts and the numbered passages. Write: what went wrong, then 3 to 5 "
                  "prioritised actions, each tied to a fact or a passage cited as [n]. The what-if figures come from a statistical model and show "
                  "association, not proven cause; say so in one sentence. Do not invent numbers.\n\n"
                  f"Company facts:\n{brief}\n\nPassages:\n{context}\n\nTask: {question}")
    else:
        prompt = ("Answer the question using only the numbered passages. Cite each claim as [n]. If the passages do not "
              "answer it, say so in one sentence. Be concise and concrete; give figures when the passages do.\n\n"
                  f"Passages:\n{context}\n\nQuestion: {question}")
    try:
        reply = httpx.post("https://api.anthropic.com/v1/messages", timeout=60,
                           headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
                           json={"model": MODEL, "max_tokens": 700, "messages": [{"role": "user", "content": prompt}]})
        reply.raise_for_status()
        return "".join(b.get("text", "") for b in reply.json()["content"]).strip() or None
    except (httpx.HTTPError, KeyError, ValueError):
        return None


def _quote(question: str, passages: list[dict], n: int = 3) -> str:
    """Without an API key the answer is the sentences that match best, word for word."""
    lines = [{"text": s, "from": p["id"]} for p in passages for s in text.sentences(p["text"])]
    best, seen = [], set()
    for hit in text.search(question, [{"text": line["text"], "from": line["from"]} for line in lines], top=n * 2):
        if hit["text"] not in seen and len(best) < n:
            seen.add(hit["text"])
            best.append(f"{hit['text']} {hit['from']}")
    return "\n\n".join(best)


GENERAL = "bankruptcy debt losses decline sales competition restructuring liquidity because due to"


def ask(question: str, top: int = 5, write: bool = True, brief: str = "", skip: str = "", document: tuple[str, str] | None = None) -> dict:
    """Answer from the library, or only from `document` (its name and text) when one is given."""
    if document:
        passages = [{**c, "doc_id": "", "publisher": "Your document", "url": ""} for c in text.chunks(re.sub(r"\s+", " ", document[1]), document[0])]
        if not passages:
            raise ValueError("No readable text in that document. Scanned PDFs need OCR first.")
    else:
        passages = [p for p in _passages() if not skip or p["publisher"] != skip]
    if not passages:
        return {"answer": None, "mode": "empty", "sources": []}
    found = text.search(question, passages, top=top)
    if document and not found:  # "What happened?" shares no words with the document, so look for the story of trouble instead.
        question = f"{question} {GENERAL}"
        found = text.search(question, passages, top=top) or [{**p, "id": f"[{i + 1}]"} for i, p in enumerate(passages[:2])]
    if not found:
        return {"answer": "Nothing I have read covers that. Try other words, or paste a document that does.", "mode": "none", "sources": []}
    sources = [{"id": p["id"], "doc": p["doc"], "publisher": p["publisher"], "url": p["url"], "text": p["text"]} for p in found]
    answer = _generate(question, found, brief) if write else None
    if answer:
        return {"answer": answer, "mode": "claude", "sources": sources}
    return {"answer": _quote(question, found) if write and not brief else None, "mode": "extract", "sources": sources}
