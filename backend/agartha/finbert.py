"""Model 1, the FinBERT version: yiyanghkust/finbert-pretrain (BERT pre-trained on financial text) fine-tuned on CR-COPEC.

Training on a CPU is slow, so it uses every causal sentence plus a sample of the others, and one pass. Because the sample has more
causal sentences than real MD&A text, scores are shifted back to the true base rate before the 0.8 threshold is applied.
Run: python -m agartha.jobs finbert
"""
import json
import math
import random
import time
from pathlib import Path

import numpy as np

from . import causal

BASE = "yiyanghkust/finbert-pretrain"
MAX_LEN = 96
_loaded: dict = {}


def folder() -> Path:
    return causal._dir() / "finbert-causal"


def ready() -> bool:
    return (folder() / "report.json").exists()


def report() -> dict | None:
    return json.loads((folder() / "report.json").read_text()) if ready() else None


def _scores(texts: list[str], model, tokenizer, torch, batch: int = 64) -> np.ndarray:
    """Logit of 'causal' for each text, longest batches last so padding stays small."""
    order = np.argsort([len(t) for t in texts])
    out = np.zeros(len(texts))
    with torch.no_grad():
        for i in range(0, len(texts), batch):
            idx = order[i:i + batch]
            x = tokenizer([causal._norm(texts[j]) for j in idx], padding=True, truncation=True, max_length=MAX_LEN, return_tensors="pt")
            logits = model(**x).logits
            out[idx] = (logits[:, 1] - logits[:, 0]).numpy()
    return out


def predict(sentences: list[str]) -> np.ndarray:
    """Probability of 'causal' at the true base rate."""
    if "m" not in _loaded:
        import torch
        from transformers import BertForSequenceClassification, BertTokenizer
        _loaded["m"] = (torch, BertTokenizer.from_pretrained(folder()), BertForSequenceClassification.from_pretrained(folder()).eval(),
                        json.loads((folder() / "report.json").read_text())["prior_shift"])
    torch, tokenizer, model, shift = _loaded["m"]
    logit = _scores(sentences, model, tokenizer, torch) - shift
    return 1 / (1 + np.exp(-logit))


def train(negatives_per_positive: int = 4, epochs: int = 1, batch: int = 32, lr: float = 3e-5, say=print) -> dict:
    import torch
    from transformers import BertForSequenceClassification, BertTokenizer, get_linear_schedule_with_warmup
    torch.manual_seed(0)
    random.seed(0)
    torch.set_num_threads(max(1, (torch.get_num_threads() or 4)))
    data = causal.load()
    train = data["train"]
    pos = train[train["y"] == 1]
    neg = train[train["y"] == 0].sample(min(len(pos) * negatives_per_positive, int((train["y"] == 0).sum())), random_state=0)
    rows = list(zip(pos["text"], pos["y"])) + list(zip(neg["text"], neg["y"]))
    random.shuffle(rows)
    tokenizer = BertTokenizer.from_pretrained(BASE)
    model = BertForSequenceClassification.from_pretrained(BASE, num_labels=2)
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=0.01)
    steps = epochs * math.ceil(len(rows) / batch)
    schedule = get_linear_schedule_with_warmup(optimizer, int(0.06 * steps), steps)
    model.train()
    started, step = time.time(), 0
    for _ in range(epochs):
        random.shuffle(rows)
        for i in range(0, len(rows), batch):
            chunk = rows[i:i + batch]
            x = tokenizer([causal._norm(t) for t, _ in chunk], padding=True, truncation=True, max_length=MAX_LEN, return_tensors="pt")
            loss = model(**x, labels=torch.tensor([int(y) for _, y in chunk])).loss
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            schedule.step()
            optimizer.zero_grad()
            step += 1
            if step % 25 == 0:
                done = time.time() - started
                say(f"step {step}/{steps} loss {loss.item():.3f} elapsed {done / 60:.1f} min, left about {done / step * (steps - step) / 60:.0f} min", flush=True)
    model.eval()
    shift = math.log((len(pos) / len(neg)) / (int(train["y"].sum()) / int((train["y"] == 0).sum())))  # sample odds over true odds
    test = data["test"]
    logit = _scores(list(test["text"]), model, tokenizer, torch) - shift
    scores = causal._scores(test["y"].to_numpy(), 1 / (1 + np.exp(-logit)))
    folder().mkdir(parents=True, exist_ok=True)
    model.save_pretrained(folder())
    tokenizer.save_pretrained(folder())
    out = {"model": "FinBERT (financial pre-trained BERT) fine-tuned on CR-COPEC", "base": BASE, "trained_on": len(rows), "epochs": epochs,
           "negatives_per_positive": negatives_per_positive, "prior_shift": shift, "minutes": round((time.time() - started) / 60, 1), "test": scores}
    (folder() / "report.json").write_text(json.dumps(out, indent=1))
    _loaded.clear()
    return out
