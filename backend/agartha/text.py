"""Filing text analysis: dictionary tone, sentence-level diff between two filings, and hybrid passage search.

The word lists are a small hand-made set in the style of the Loughran-McDonald finance dictionary, not the full
dictionary, so absolute rates are only comparable between texts scored here. Search fuses BM25 with TF-IDF cosine
by reciprocal rank; there are no neural embeddings, and answers are the retrieved passages themselves.
"""
import math
import re
from collections import Counter

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

LEXICON = {
    "negative": "loss losses decline declined declines adverse impairment impaired weak weakness deteriorate deteriorated deterioration "
                "failure failed fail fails default defaults harm harmed damage damages unfavorable reduced reduction downturn shortfall "
                "restructuring terminate terminated termination write-down writedown writeoff bankruptcy insolvency delinquent decrease decreased".split(),
    "positive": "gain gains growth grew improve improved improvement improvements strong strength successful success favorable record "
                "increase increased increases opportunity opportunities efficient efficiency profitable profitability benefit benefits "
                "outperform exceeded exceed achieve achieved".split(),
    "uncertainty": "may might could uncertain uncertainty uncertainties approximately assume assumed assumption assumptions depend depends "
                   "risk risks risky volatile volatility unpredictable fluctuate fluctuations contingent possible possibly believe anticipate".split(),
    "litigious": "litigation lawsuit lawsuits plaintiff plaintiffs court claims claim allegations alleged subpoena investigation investigations "
                 "settlement penalties sanctions regulatory enforcement injunction arbitration".split(),
    "constraining": "require required requires requirement requirements covenant covenants restrict restricted restriction restrictions "
                    "limit limited limitation limitations prohibit prohibited obligation obligations comply compliance must".split(),
}
WORD = re.compile(r"[a-z][a-z'\-]*")
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"“(])")
MAX_SENTENCES = 4000
RISK_CATEGORIES = ("negative", "uncertainty", "litigious")


def words(text: str) -> list[str]:
    return WORD.findall(text.lower())


def sentences(text: str) -> list[str]:
    parts = (s.strip() for s in SENTENCE.split(re.sub(r"\s+", " ", text)))
    return [s for s in parts if len(s.split()) >= 6][:MAX_SENTENCES]


def tone(text: str) -> dict:
    tokens = words(text)
    total = max(len(tokens), 1)
    counts = Counter(tokens)
    rates = {c: 1000 * sum(counts[w] for w in set(vocab)) / total for c, vocab in LEXICON.items()}
    pos, neg = rates["positive"], rates["negative"]
    return {"words": len(tokens), "per_1000": rates, "net_tone": (pos - neg) / (pos + neg) if pos + neg else 0.0}


def risk_score(sentence: str) -> int:
    tokens = set(words(sentence))
    return sum(len(tokens & set(LEXICON[c])) for c in RISK_CATEGORIES)


def diff(old: str, new: str, threshold: float = 0.6, top: int = 12) -> dict:
    """Sentences with no close match in the other text are 'added' or 'removed'. Closeness is TF-IDF cosine."""
    a, b = sentences(old), sentences(new)
    if not a or not b:
        raise ValueError("Each text needs at least one full sentence of six or more words.")
    vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, stop_words="english").fit(a + b)
    sim = (vec.transform(b) @ vec.transform(a).T).tocsr()
    best_new = np.asarray(sim.max(axis=1).todense()).ravel()
    best_old = np.asarray(sim.max(axis=0).todense()).ravel()
    added = [{"text": s, "similarity": float(v), "risk": risk_score(s)} for s, v in zip(b, best_new) if v < threshold]
    removed = [{"text": s, "similarity": float(v), "risk": risk_score(s)} for s, v in zip(a, best_old) if v < threshold]
    rank = lambda items: sorted(items, key=lambda x: (-x["risk"], x["similarity"]))[:top]
    old_tone, new_tone = tone(old), tone(new)
    shift = {c: new_tone["per_1000"][c] - old_tone["per_1000"][c] for c in LEXICON}
    return {"old_tone": old_tone, "new_tone": new_tone, "shift": shift, "net_tone_change": new_tone["net_tone"] - old_tone["net_tone"],
            "sentences": {"old": len(a), "new": len(b), "added": len(added), "removed": len(removed)},
            "added": rank(added), "removed": rank(removed),
            "unchanged_share": float((best_new >= threshold).mean())}


def chunks(text: str, doc: str, size: int = 110) -> list[dict]:
    out, current, count = [], [], 0
    for s in sentences(text):
        n = len(s.split())
        if current and count + n > size:
            out.append({"doc": doc, "text": " ".join(current)})
            current, count = current[-1:], len(current[-1].split())  # One sentence of overlap.
        current.append(s)
        count += n
    if current:
        out.append({"doc": doc, "text": " ".join(current)})
    return out


def bm25(query: list[str], docs: list[list[str]], k1: float = 1.5, b: float = 0.75) -> np.ndarray:
    n, avg = len(docs), sum(map(len, docs)) / max(len(docs), 1)
    df = Counter(w for d in docs for w in set(d))
    scores = np.zeros(n)
    for i, d in enumerate(docs):
        tf = Counter(d)
        for w in set(query):
            if w in tf:
                idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
                scores[i] += idf * tf[w] * (k1 + 1) / (tf[w] + k1 * (1 - b + b * len(d) / avg))
    return scores


def search(question: str, passages: list[dict], top: int = 4, k: int = 60) -> list[dict]:
    """Reciprocal-rank fusion of BM25 and TF-IDF cosine. Passages with no lexical overlap are dropped."""
    if not passages:
        return []
    texts = [p["text"] for p in passages]
    lexical = bm25(words(question), [words(t) for t in texts])
    vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, stop_words="english")
    try:
        matrix = vec.fit_transform(texts)
        cosine = np.asarray((matrix @ vec.transform([question]).T).todense()).ravel()
    except ValueError:  # Question was all stop words.
        cosine = np.zeros(len(texts))
    ranks = lambda s: {int(i): r for r, i in enumerate(np.argsort(-s))}
    r1, r2 = ranks(lexical), ranks(cosine)
    fused = {i: 1 / (k + r1[i] + 1) + 1 / (k + r2[i] + 1) for i in range(len(texts)) if lexical[i] > 0 or cosine[i] > 0}
    return [{"id": f"[{n + 1}]", **passages[i], "score": fused[i], "bm25_rank": r1[i] + 1, "tfidf_rank": r2[i] + 1}
            for n, i in enumerate(sorted(fused, key=fused.get, reverse=True)[:top])]


DISTRESS_PHRASES = {
    "Going-concern doubt": r"substantial doubt|going concern",
    "Covenant breach or waiver": r"covenant (?:breach|violation|waiver)|waiver|forbearance|event of default",
    "Liquidity strain": r"insufficient (?:cash|liquidity)|liquidity (?:constraints?|needs|shortfall)|limited liquidity|(?:cash|liquidity) (?:may|will) not be sufficient",
    "Restructuring or sale process": r"restructuring support|strategic alternatives|chapter 11|reorgani[sz]ation|debt exchange",
    "Refinancing risk": r"refinanc\w+|mature within|maturit(?:y|ies) (?:in|within|of)",
    "Customer concentration": r"significant portion of our (?:revenue|sales)|largest customers?|customer concentration",
    "Material weakness": r"material weakness",
}


def signals(text: str, prior: str | None = None) -> dict:
    """Distress phrases found in a filing (counts, per 10,000 words, and example sentences), plus tone and,
    when an earlier filing is given, the sentences that are new in this one."""
    parts = sentences(text)
    total = max(len(words(text)), 1)
    found = []
    for name, pattern in DISTRESS_PHRASES.items():
        hits = [s for s in parts if re.search(pattern, s, re.IGNORECASE)]
        before = None if prior is None else sum(1 for s in sentences(prior) if re.search(pattern, s, re.IGNORECASE))
        if hits or before:
            found.append({"signal": name, "sentences": len(hits), "per_10k_words": round(10_000 * len(hits) / total, 1),
                          "previous": before, "examples": [h[:300] for h in hits[:2]]})
    out = {"words": total, "tone": tone(text), "signals": found}
    if prior is not None:
        try:
            out["new_language"] = diff(prior, text)
        except ValueError:
            pass  # No full sentences to compare; the phrase counts above still stand.
    return out
