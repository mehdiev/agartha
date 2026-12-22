"""Reasons from MD&A text: read Item 7 of a 10-K (or Item 2 of a 10-Q), keep the sentences where management explains why a figure
changed (Model 1, causal.py), rate each as positive, neutral or negative (Model 2, finbert-tone), then answer fixed questions
about them per year and search them. Every result is a real sentence from the filing. Nothing is generated.
"""
import hashlib
import io
import os
import re
import threading
import time
from datetime import datetime, timezone
from urllib.request import Request, urlopen

import numpy as np

from . import causal, edgar, store, text

KEEP = 0.5          # stored; the app shows only sentences at or above causal.THRESHOLD
MAX_BYTES = 30_000_000
PRESETS = {
    "What drove revenue?": r"revenue|net sales|\bsales\b|volume|pricing|\bprices?\b|demand|customers?",
    "What drove margins?": r"gross (?:margin|profit)|cost of (?:sales|goods|revenue)|input costs?|freight|commodity|product mix|\bmix\b",
    "What drove operating costs?": r"sg&a|selling, general|wages?|payroll|labou?r|\brent\b|marketing|advertising|store closures?|headcount",
    "What about debt and interest?": r"interest expense|borrowings?|refinanc\w+|covenants?|indebtedness|notes? (?:due|payable)|term loan",
    "What about cash and liquidity?": r"cash flows?|working capital|liquidity|credit (?:facility|agreement)|revolv\w+|capital expenditures?",
    "Any one-off charges?": r"impairment|restructuring|write-?downs?|write-?offs?|goodwill|severance|litigation settlement",
}
_sentiment_model: dict = {}
_lock = threading.Lock()


def _item_bounds(form: str) -> tuple[re.Pattern, re.Pattern]:
    dash = r"[\.\:\-–—]?"
    if form.upper().startswith("10-Q"):
        return (re.compile(rf"item\s*2\s*{dash}\s*management", re.I), re.compile(r"item\s*(?:3|4)\s*[\.\:\-–—]?\s*(?:quantitative|controls)", re.I))
    return (re.compile(rf"item\s*7\s*{dash}\s*management", re.I), re.compile(r"item\s*(?:7a|8)\s*[\.\:\-–—]?\s*(?:quantitative|financial\s+statements)", re.I))


def item7(body: str, form: str = "10-K") -> str:
    """The MD&A section. The table of contents also mentions Item 7, so take the longest span between a start and an end heading.
    Text with no such heading is treated as MD&A already."""
    start, end = _item_bounds(form)
    best = ""
    for found in start.finditer(body):
        stop = end.search(body, found.end())
        part = body[found.start(): stop.start() if stop else found.start() + 400_000]
        if len(part) > len(best):
            best = part
    return best if len(best.split()) >= 150 else body


def usable(sentence: str) -> bool:
    n = len(sentence.split())
    digits = sum(c.isdigit() for c in sentence)
    return 6 <= n <= 120 and digits / max(len(sentence), 1) < 0.25


def _rate(sentences: list[str]) -> list[tuple[str, float]] | None:
    """Positive, neutral or negative for each sentence, or None if the sentiment model is unavailable here."""
    if os.getenv("AGARTHA_SENTIMENT", "1") == "0" or not sentences:
        return None
    with _lock:
        if "m" not in _sentiment_model:
            try:
                import torch
                from transformers import BertForSequenceClassification, BertTokenizer
                name = "yiyanghkust/finbert-tone"  # Its config has no model_type, so name the BERT classes.
                _sentiment_model["m"] = (torch, BertTokenizer.from_pretrained(name), BertForSequenceClassification.from_pretrained(name).eval())
            except Exception:
                _sentiment_model["m"] = False
        loaded = _sentiment_model["m"]
    if not loaded:
        return None
    torch, tokenizer, model = loaded
    labels = {int(k): v.lower() for k, v in model.config.id2label.items()}
    out = []
    with torch.no_grad():
        for i in range(0, len(sentences), 32):
            batch = tokenizer(sentences[i:i + 32], padding=True, truncation=True, max_length=128, return_tensors="pt")
            probs = torch.softmax(model(**batch).logits, -1)
            out += [(labels[int(p.argmax())], float(p.max())) for p in probs]
    return out


def _ident(company: str, year: int, form: str) -> str:
    return hashlib.sha1(f"{company.strip().lower()}|{year}|{form.upper()}".encode()).hexdigest()[:16]


def _run(fid: str, body: str, form: str) -> None:
    try:
        sentences = [s for s in text.sentences(item7(body, form)) if usable(s)]
        p = causal.predict(sentences)
        kept = [(i, s, float(q)) for i, (s, q) in enumerate(zip(sentences, p)) if q >= KEEP]
        shown = [k for k in kept if k[2] >= causal.THRESHOLD]
        rated = _rate([s for _, s, _ in shown])
        rating = {k[0]: r for k, r in zip(shown, rated)} if rated else {}
        store.write("DELETE FROM reasons WHERE filing = ?", [(fid,)])
        store.write("INSERT INTO reasons VALUES(?,?,?,?,?,?)",
                    [(fid, i, s, q, rating[i][0] if i in rating else None, rating[i][1] if i in rating else None) for i, s, q in kept])
        store.write("UPDATE reason_filings SET status='done', error='', sentences=?, causal=?, rated=? WHERE id=?",
                    [(len(sentences), len(shown), int(bool(rated)), fid)])
    except Exception as error:
        store.write("UPDATE reason_filings SET status='failed', error=? WHERE id=?", [(str(error)[:300], fid)])


def submit(company: str, year: int, form: str, body: str, ticker: str = "", url: str = "") -> str:
    """Queue one filing. Processing runs in a background thread; poll filings() for the status."""
    if len(body.split()) < 200:
        raise ValueError("Not enough readable text (under 200 words). Scanned PDFs need OCR first.")
    if not causal.ready():
        raise ValueError("The causal model is not trained yet. Run: python -m agartha.jobs causal")
    fid = _ident(company, year, form)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    store.write("INSERT OR REPLACE INTO reason_filings VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                [(fid, company.strip()[:120], ticker.upper()[:12], year, form.upper(), url, "processing", "", 0, 0, 0, now)])
    threading.Thread(target=_run, args=(fid, body, form), daemon=True).start()
    return fid


def read_upload(name: str, raw: bytes) -> str:
    if len(raw) > MAX_BYTES:
        raise ValueError("That file is larger than 30 MB.")
    from . import rag
    if raw[:5] == b"%PDF-" or name.lower().endswith(".pdf"):
        return rag._pdf_text(raw)
    markup = raw.decode("utf-8", errors="replace")
    return rag._html_text(markup) if re.search(r"(?i)<(html|body|p|div)\b", markup) else markup


def _page(url: str) -> str:
    time.sleep(0.2)  # SEC fair access: at most 10 requests a second.
    with urlopen(Request(url, headers={"User-Agent": edgar.user_agent()}), timeout=40) as response:
        raw = response.read(MAX_BYTES + 1)
    from . import rag
    return rag._html_text(raw.decode("utf-8", errors="replace"))


def from_edgar(ticker: str, years: int = 3) -> list[str]:
    """Queue the latest 10-Ks of a US-listed company. Needs AGARTHA_EDGAR_CONTACT."""
    ticker = ticker.strip().upper()
    listing = edgar.get_json("https://www.sec.gov/files/company_tickers.json")
    match = next((v for v in listing.values() if v["ticker"].upper() == ticker), None)
    if not match:
        raise ValueError(f"No US-listed company with the ticker {ticker}.")
    cik = int(match["cik_str"])
    recent = edgar.get_json(f"https://data.sec.gov/submissions/CIK{edgar.cik10(cik)}.json").get("filings", {}).get("recent", {})
    rows = [r for r in zip(recent.get("form", []), recent.get("reportDate", []), recent.get("accessionNumber", []), recent.get("primaryDocument", []))
            if r[0] == "10-K" and r[1]][:max(1, min(years, 5))]
    ids = []
    for form, period, accession, document in rows:
        url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{document}"
        ids.append(submit(match["title"], int(period[:4]), form, _page(url), ticker, url))
    if not ids:
        raise ValueError(f"No 10-K filings found for {ticker}.")
    return ids


def filings() -> list[dict]:
    return store.read("SELECT id, company, ticker, year, form, status, error, sentences, causal, rated FROM reason_filings ORDER BY company, year").to_dict("records")


def remove(fid: str) -> None:
    store.write("DELETE FROM reasons WHERE filing = ?", [(fid,)])
    store.write("DELETE FROM reason_filings WHERE id = ?", [(fid,)])


def _shown(company: str = "") -> "pd.DataFrame":
    sql = ("SELECT r.filing, r.sentence, r.causal, r.sentiment, f.company, f.ticker, f.year, f.form, f.url FROM reasons r JOIN reason_filings f ON f.id = r.filing "
           "WHERE f.status = 'done' AND r.causal >= ?" + (" AND f.company = ?" if company else ""))
    return store.read(sql, (causal.THRESHOLD, company) if company else (causal.THRESHOLD,))


def indexes(company: str) -> dict:
    """For each preset question and year: the share of that year's causal sentences that match it, split by sentiment."""
    frame = _shown(company)
    if frame.empty:
        return {"company": company, "years": [], "questions": []}
    years = sorted(int(y) for y in frame["year"].unique())
    questions = []
    for question, pattern in PRESETS.items():
        rx, series = re.compile(pattern, re.I), []
        for year in years:
            rows = frame[frame["year"] == year]
            hit = rows[rows["sentence"].map(lambda s: bool(rx.search(s)))]
            counts = hit["sentiment"].value_counts()
            series.append({"year": year, "share": round(len(hit) / len(rows), 3), "matches": int(len(hit)), "causal": int(len(rows)),
                           "positive": int(counts.get("positive", 0)), "neutral": int(counts.get("neutral", 0)), "negative": int(counts.get("negative", 0)),
                           "rated": bool(rows["sentiment"].notna().any())})
        questions.append({"question": question, "series": series})
    return {"company": company, "years": years, "questions": questions}


def sentences_for(company: str, year: int, question: str) -> list[dict]:
    """The sentences behind one index point."""
    rx = re.compile(PRESETS[question], re.I)
    frame = _shown(company)
    frame = frame[(frame["year"] == year) & frame["sentence"].map(lambda s: bool(rx.search(s)))].sort_values("causal", ascending=False)
    return frame[["sentence", "causal", "sentiment", "company", "year", "form", "url"]].to_dict("records")


def search(query: str, company: str = "", top: int = 10) -> list[dict]:
    frame = _shown(company)
    passages = [{"text": r.sentence, "company": r.company, "year": int(r.year), "form": r.form, "sentiment": r.sentiment, "causal": float(r.causal), "url": r.url}
                for r in frame.itertuples()]
    return [{k: v for k, v in hit.items() if k not in ("id", "bm25_rank", "tfidf_rank")} for hit in text.search(query, passages, top=top)]
