"""Model 1: does a sentence explain why a financial figure changed? Trained on CR-COPEC (Apache 2.0, MD&A sentences of US 10-Ks).

The baseline is TF-IDF word and word-pair counts into a logistic regression.
"""
import io
import os
import re
import zipfile
from pathlib import Path
from urllib.request import Request, urlopen

import joblib
import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, f1_score, precision_score, recall_score

from . import store

URL = "https://raw.githubusercontent.com/CR-COPEC/CR-COPEC/main/data/cr-copec_total.zip"
THRESHOLD = 0.8
_cache: dict = {}


def _dir() -> Path:
    path = store.path().parent / "copec"
    path.mkdir(parents=True, exist_ok=True)
    return path


def load() -> dict[str, pd.DataFrame]:
    """The three CR-COPEC splits. Rows whose label is not yes or no are dropped."""
    file = _dir() / "cr-copec_total.zip"
    if not file.exists():
        with urlopen(Request(URL, headers={"User-Agent": "Agartha research"}), timeout=120) as response:
            file.write_bytes(response.read())
    out = {}
    with zipfile.ZipFile(file) as archive:
        for split in ("train", "val", "test"):
            frame = pd.read_csv(io.BytesIO(archive.read(f"cr-copec_total/cr-copec_total_{split}.csv")), low_memory=False)
            frame = frame[frame["true_label"].isin(["yes", "no"])]
            out[split] = pd.DataFrame({"text": frame["sentence"].astype(str), "y": (frame["true_label"] == "yes").astype(int)})
    return out


def _norm(sentence: str) -> str:
    """Amounts and percentages carry no cause, and every distinct number would be a new word. Replace them with one token."""
    return re.sub(r"\$?\d[\d,\.]*%?", " num ", sentence)


def _prep(sentence: str) -> str:
    return _norm(sentence).lower()


def _scores(y, p) -> dict:
    guess = p >= THRESHOLD
    return {"threshold": THRESHOLD, "precision": round(float(precision_score(y, guess)), 3), "recall": round(float(recall_score(y, guess)), 3),
            "f1": round(float(f1_score(y, guess)), 3), "pr_auc": round(float(average_precision_score(y, p)), 3), "rows": int(len(y)), "causal": int(np.sum(y))}


def train() -> dict:
    """Fit on the train split, choose C on the validation split, report on the untouched test split, keep the model."""
    data = load()
    vectorizer = TfidfVectorizer(preprocessor=_prep, ngram_range=(1, 2), min_df=3, max_features=300_000, sublinear_tf=True)
    x_train = vectorizer.fit_transform(data["train"]["text"])
    best = None
    for c in (1.0, 4.0, 16.0):
        clf = LogisticRegression(C=c, class_weight="balanced", max_iter=2000, solver="liblinear").fit(x_train, data["train"]["y"])
        score = average_precision_score(data["val"]["y"], clf.predict_proba(vectorizer.transform(data["val"]["text"]))[:, 1])
        if best is None or score > best[0]:
            best = (score, c, clf)
    score, c, clf = best
    p = clf.predict_proba(vectorizer.transform(data["test"]["text"]))[:, 1]
    report = {"model": "TF-IDF (word and word-pair counts) + logistic regression", "C": c, "trained_on": int(len(data["train"])),
              "validation_pr_auc": round(float(score), 3), "test": _scores(data["test"]["y"], p)}
    joblib.dump({"vectorizer": vectorizer, "clf": clf, "report": report}, _dir() / "causal.joblib")
    _cache.clear()
    return report


def _model():
    if "m" not in _cache:
        file = _dir() / "causal.joblib"
        _cache["m"] = joblib.load(file) if file.exists() else None
    return _cache["m"]


def _finbert():
    """The fine-tuned FinBERT, if one was trained and AGARTHA_CAUSAL is not set to baseline."""
    from . import finbert
    return finbert if os.getenv("AGARTHA_CAUSAL", "finbert") != "baseline" and finbert.ready() else None


def ready() -> bool:
    return _model() is not None or _finbert() is not None


def report() -> dict | None:
    fine = _finbert()
    if fine:
        return {**fine.report(), "baseline": _model()["report"] if _model() else None}
    m = _model()
    return m["report"] if m else None


def predict(sentences: list[str]) -> np.ndarray:
    """Probability that each sentence is a causal explanation. Raises if the model has not been trained."""
    if not sentences:
        return np.array([])
    fine = _finbert()
    if fine:
        return fine.predict(sentences)
    m = _model()
    if m is None:
        raise RuntimeError("The causal model is not trained. Run: python -m agartha.jobs causal")
    return m["clf"].predict_proba(m["vectorizer"].transform(sentences))[:, 1]
