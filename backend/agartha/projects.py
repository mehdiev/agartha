"""Projects: one company case with a sector, an optional document and optional key figures.

Figures come from, in order: what the user typed, the real SEC record when the title names a loaded company, or the statements
found in the document. They give a failure chance over time, the drivers, a plan that lowers it, and what could happen next.
With a document the app counts distress language and pulls matching passages from the research library.
The failure chance is only as good as the model behind it: on the synthetic cohort it proves nothing about real firms.
"""
import functools
import hashlib
import json
import math
import re
from datetime import datetime, timezone

from . import actions, peers, rag, risk, store, text
from .ratios import features_from, zone

CASE = "Case file"
UNITS = {"units": 1.0, "thousands": 1e3, "millions": 1e6, "billions": 1e9}
REQUIRED = ("revenue", "op_income", "net_income", "assets", "liab", "cur_assets", "cur_liab", "cash", "equity")
OPTIONAL = ("cfo", "retained", "interest_exp", "debt", "receivables", "inventory")
WEIGHTS = {"Going-concern doubt": 3, "Covenant breach or waiver": 2, "Liquidity strain": 2, "Restructuring or sale process": 2,
           "Refinancing risk": 1, "Customer concentration": 0.5, "Material weakness": 1}


def _key(ident: str) -> str:
    return "case:" + ident


def _clean(value):
    """NaN and infinity become None so the JSON response is valid."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def _row(figures: dict) -> dict:
    row = {k: float(figures[k]) for k in REQUIRED}
    row["cfo"] = float(figures["cfo"]) if figures.get("cfo") is not None else row["net_income"]
    for k in ("retained", "interest_exp"):
        row[k] = float(figures.get(k) or 0)
    for k in ("debt", "receivables", "inventory"):
        row[k] = float(figures[k]) if figures.get(k) is not None else None
    return row


def create(title: str, sector: str, unit: str, figures: dict | None, file: tuple[str, bytes] | None = None,
           url: str | None = None, body: str | None = None) -> dict:
    scale = UNITS[unit]
    if figures:
        missing = [k for k in REQUIRED if figures.get(k) is None]
        if missing:
            raise ValueError("Key figures need: " + ", ".join(missing) + ".")
        if figures["assets"] <= 0:
            raise ValueError("Total assets must be above zero.")
        figures = {k: None if v is None else float(v) * scale for k, v in figures.items() if k in REQUIRED + OPTIONAL}
    doc = None
    if file:
        doc = rag.add_file(file[0], file[1], title, CASE)
    elif url:
        page = rag.fetch(url.strip())
        doc = rag.add(title or page["title"], page["text"], url.strip(), CASE)
    elif body:
        doc = rag.add(title or "Pasted case", body, "", CASE)
    if not doc and not figures:
        raise ValueError("Add a document or key figures.")
    ident = doc["id"] if doc else hashlib.sha1(("project:" + title).encode()).hexdigest()[:16]
    meta = {"title": (title or doc["title"])[:200], "sector": sector, "figures": figures or None, "doc": bool(doc),
            "added": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    store.set_meta(_key(ident), json.dumps(meta))
    return {"id": ident, "title": meta["title"]}


def remove(ident: str) -> None:
    store.write("DELETE FROM meta WHERE key = ?", [(_key(ident),)])
    rag.remove(ident)


def _meta(ident: str) -> dict | None:
    raw = store.get_meta(_key(ident))
    return json.loads(raw) if raw else None


SUFFIX = {"inc", "corp", "corporation", "co", "company", "companies", "llc", "ltd", "lp", "plc", "the", "holdings", "holding", "holdco", "group", "new", "de"}
NUM = r"(?:\(\s*\$?\s*\d[\d,]*(?:\.\d+)?\s*\)|\$?\s*\d[\d,]*(?:\.\d+)?)"
LINES = {
    "assets": r"total assets", "cur_assets": r"total current assets", "cur_liab": r"total current liabilities", "liab": r"total liabilities(?! and)",
    "equity": r"total (?:stockholders|shareholders|shareowners)[’'` ]*s?[’']? ?(?:\(deficit\) equity|equity \(deficit\)|equity|deficit|\(deficit\))|total equity|total deficit",
    "revenue": r"total (?:net )?revenues?|net sales|total net sales|net revenues?|total operating revenues?|revenues?", "cash": r"cash and cash equivalents",
    "op_income": r"(?:operating|income|\(?loss\)?) ?(?:\(loss\) |income |\(income\) )?(?:from operations|\(loss\) from operations|income \(loss\)|income|\(loss\)|loss)",
    "net_income": r"net (?:\(loss\) income|income \(loss\)|earnings \(loss\)|\(loss\) earnings|income|loss|earnings)",
    "cfo": r"net cash (?:provided by|\(used in\)|used in|provided by \(used in\)|\(used in\) provided by)[^0-9]{0,40}operating activities",
    "retained": r"retained earnings(?: \(accumulated deficit\))?|accumulated deficit", "interest_exp": r"interest expense(?:, net)?", "inventory": r"(?:merchandise )?inventor(?:y|ies)(?:, net)?",
    "debt": r"long-term debt(?:, (?:net|less)[^0-9]{0,40})?",
}


def _amount(raw: str) -> float:
    value = float(re.sub(r"[^\d.]", "", raw))
    return -value if "(" in raw else value


def from_document(body: str) -> list[dict]:
    """Annual figures read from the statements in a report: [previous year, latest year], or [] when a full set is not there.

    shortcut: matches printed line names, so unusual layouts are missed. Use the SEC data when the company is loaded."""
    unit = re.search(r"\b(?:in|\$|dollars in|amounts in) ?(thousands|millions|billions)\b", body, re.I)
    scale = UNITS[unit.group(1).lower()] if unit else 1.0
    cur, prev = {}, {}
    for key, names in LINES.items():
        for found in re.finditer(rf"\b(?:{names})[\s.:$—–-]{{0,12}}({NUM})(?:\s+\$?\s*({NUM}))?", body, re.I):
            amounts = [_amount(a) for a in found.groups() if a]
            if len(amounts) == 2 and not all(1990 <= abs(a) <= 2100 for a in amounts) and max(map(abs, amounts)) >= 10:
                if key in ("net_income", "op_income") and "loss" in found.group(0).lower() and "income" not in found.group(0).lower():
                    amounts = [-abs(a) for a in amounts]  # A line called "Net loss" prints the loss as a plain number.
                cur[key], prev[key] = (a * scale for a in amounts)
                break
    out = []
    for row in (prev, cur):
        if "liab" not in row and {"assets", "equity"} <= row.keys():
            row["liab"] = row["assets"] - row["equity"]
        if "equity" not in row and {"assets", "liab"} <= row.keys():
            row["equity"] = row["assets"] - row["liab"]
        whole = all(k in row for k in REQUIRED) and row["assets"] > 0 and row["revenue"] > 0
        if whole and row["cash"] <= row["cur_assets"] <= row["assets"] and row["cur_liab"] <= row["liab"]:
            out.append(_row(row))
    return out if whole else []


def _name(raw: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", raw.lower().replace("&", " ").replace("'", "")) if w not in SUFFIX]


def match(title: str) -> str | None:
    """The loaded SEC company this title names: the same name, or a name that starts with it. Failed companies first."""
    wanted = _name(title)
    if not wanted or len("".join(wanted)) < 4:
        return None
    firms = store.read("SELECT cik, name, bankrupt_date FROM firms WHERE cik IN (SELECT cik FROM annual)")
    hits = [(f.bankrupt_date is None, len(_name(f.name)), f.cik) for f in firms.itertuples() if _name(f.name)[:len(wanted)] == wanted]
    return min(hits)[2] if hits else None


def _story(ident: str, meta: dict) -> dict | None:
    """Percentages, history and scenarios for a project, with where the figures came from. None without a model or figures."""
    model = risk.get_model()
    if model is None:
        return None
    if meta["figures"]:
        rows, basis = [_row(meta["figures"])], "figures"
    else:
        cik = match(meta["title"]) if store.get_meta("source") == "sec" else None
        if cik:
            return _clean(peers.story(model, cik) | {"basis": "company"})
        found = store.read("SELECT body FROM docs WHERE id = ?", (ident,)) if meta["doc"] else None
        rows, basis = from_document(found.iloc[0]["body"]) if found is not None and len(found) else [], "document"
    if not rows:
        return None
    return _clean(peers.tell(model, rows, ["Latest year"] if len(rows) == 1 else ["Year before", "Latest year"])
                  | {"basis": basis, "name": meta["title"], "sector": meta["sector"], "failed": None, "cik": None})


def language(ident: str) -> dict | None:
    found = store.read("SELECT body FROM docs WHERE id = ?", (ident,))
    if found.empty:
        return None
    signals = text.signals(found.iloc[0]["body"])
    got = sum(WEIGHTS.get(s["signal"], 1) * min(s["sentences"], 5) / 5 for s in signals["signals"])
    return signals | {"index": round(100 * got / sum(WEIGHTS.values()))}


@functools.lru_cache(maxsize=128)
def _summary(ident: str, stamp: str, model_id: int) -> dict:
    meta = _meta(ident)
    told = _story(ident, meta)
    found = language(ident) if meta["doc"] else None
    p = told["timeline"][-1]["probability"] if told else None
    return {"id": ident, "title": meta["title"], "sector": meta["sector"] or (told or {}).get("sector") or "", "added": meta["added"], "has_doc": meta["doc"],
            "failure": p, "success": None if p is None else 1 - p, "band": risk.get_model().band(p) if told else None,
            "failed": told["failed"] if told else None, "language_index": found["index"] if found else None}


def summary(ident: str) -> dict | None:
    meta = _meta(ident)
    return None if meta is None else _summary(ident, meta["added"], id(risk.get_model()))


def list_all() -> list[dict]:
    keys = store.read("SELECT key FROM meta WHERE key LIKE 'case:%'")["key"].tolist()
    items = [summary(k.removeprefix("case:")) for k in keys]
    return sorted((i for i in items if i), key=lambda i: i["added"], reverse=True)


@functools.lru_cache(maxsize=64)  # One memo per project and model, so reopening it never spends another API call.
def _analysis(ident: str, stamp: str, model_id: int) -> dict:
    meta = _meta(ident)
    base = _summary(ident, stamp, model_id)
    told = _story(ident, meta)
    found = language(ident) if meta["doc"] else None
    top = sorted((s for s in (found or {"signals": []})["signals"] if s["sentences"]), key=lambda s: -s["sentences"])[:4]
    facts = [f"Project: {meta['title']}" + (f", sector {base['sector']}" if base["sector"] else "") + "."]
    if told:
        facts.append(f"Modelled chance of failing within 24 months: {base['failure']:.1%} against a usual {told['base_rate']:.1%}. "
                     + (f"It filed for bankruptcy on {told['failed']}. " if told["failed"] else "")
                     + "Main drivers: " + "; ".join(d["label"] for d in told["drivers"]) + ". Plan options: "
                     + "; ".join(f"{a['title']} (to {a['probability_after']:.1%})" for a in told["plan"]) + ".")
    for s in top:
        facts.append(f"{s['signal']}: {s['sentences']} sentences, e.g. \"{s['examples'][0]}\"" if s["examples"] else f"{s['signal']}: {s['sentences']} sentences")
    query = " ".join([base["sector"]] + [s["signal"] for s in top] + [d["label"] for d in (told or {"drivers": []})["drivers"]]
                     + ["financial distress warning signs turnaround restructuring liquidity what went wrong"])
    memo = rag.ask(query, top=3, write=True, brief="\n".join(facts), skip=CASE)
    return base | {"story": told, "language": found, "memo": memo}


def analysis(ident: str) -> dict | None:
    meta = _meta(ident)
    return None if meta is None else _analysis(ident, meta["added"], id(risk.get_model()))
