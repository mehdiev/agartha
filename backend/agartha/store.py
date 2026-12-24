"""SQLite store: firms, annual filing data, news items, and small job state. One file, no server."""
import hashlib
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
SHIPPED = ROOT / "data" / "companies.sqlite3"  # The real SEC companies in the repository; the first start copies them.
# Raw annual items, in USD. Flows (revenue, income, cash flow) cover the fiscal year; stocks are year-end balances.
RAW = ["assets", "cur_assets", "cur_liab", "liab", "equity", "retained", "revenue", "gross_profit", "op_income",
       "net_income", "interest_exp", "cfo", "cash", "debt", "receivables", "inventory", "ppe", "sga", "dep"]
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS firms(cik TEXT PRIMARY KEY, name TEXT, ticker TEXT, sic INTEGER, sector TEXT, bankrupt_date TEXT);
CREATE TABLE IF NOT EXISTS annual(cik TEXT, period TEXT, filed TEXT, {', '.join(c + ' REAL' for c in RAW)}, PRIMARY KEY(cik, period));
CREATE TABLE IF NOT EXISTS news(id TEXT PRIMARY KEY, published TEXT, fetched TEXT, source TEXT, title TEXT, link TEXT,
                                summary TEXT, event TEXT, sectors TEXT, ciks TEXT);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS reason_filings(id TEXT PRIMARY KEY, company TEXT, ticker TEXT, year INTEGER, form TEXT, url TEXT, status TEXT, error TEXT,
                                          sentences INTEGER, causal INTEGER, rated INTEGER, added TEXT);
CREATE TABLE IF NOT EXISTS reasons(filing TEXT, n INTEGER, sentence TEXT, causal REAL, sentiment TEXT, score REAL, PRIMARY KEY(filing, n));
CREATE TABLE IF NOT EXISTS docs(id TEXT PRIMARY KEY, title TEXT, publisher TEXT, url TEXT, added TEXT, words INTEGER, body TEXT);
CREATE TABLE IF NOT EXISTS predictions(cik TEXT, period TEXT, model TEXT, probability REAL, band TEXT, made TEXT, PRIMARY KEY(cik, period, model));
CREATE TABLE IF NOT EXISTS model_versions(id TEXT PRIMARY KEY, trained TEXT, auc REAL, holdout_auc REAL, base_rate REAL, status TEXT, promoted TEXT);
"""


def path() -> Path:
    return Path(os.getenv("AGARTHA_DB") or ROOT / ".agartha" / "distress.sqlite3")  # A blank line in .env means the default.


def connect() -> sqlite3.Connection:
    file = path()
    file.parent.mkdir(parents=True, exist_ok=True)
    if not file.exists() and not os.getenv("AGARTHA_DB") and SHIPPED.is_file():
        shutil.copyfile(SHIPPED, file)
    connection = sqlite3.connect(file)
    connection.executescript(SCHEMA)
    return connection


def read(sql: str, params=()) -> pd.DataFrame:
    with closing(connect()) as connection:
        return pd.read_sql_query(sql, connection, params=params)


def write(sql: str, rows: list[tuple]):
    with closing(connect()) as connection, connection:
        connection.executemany(sql, rows)


def set_meta(key: str, value: str):
    write("INSERT OR REPLACE INTO meta VALUES (?, ?)", [(key, value)])


def get_meta(key: str, default: str = "") -> str:
    frame = read("SELECT value FROM meta WHERE key = ?", (key,))
    return frame["value"].iloc[0] if len(frame) else default


def version() -> str:
    """Changes when the company data changes, not on every news or project write; used to invalidate the cached model."""
    row = read("SELECT COUNT(*) n, MAX(filed) f, TOTAL(assets) a, TOTAL(net_income) i, (SELECT COUNT(*) FROM firms) c, "
               "(SELECT value FROM meta WHERE key = 'survivor_weight') w FROM annual").iloc[0]
    return hashlib.sha1("|".join(str(v) for v in row).encode()).hexdigest()[:12]


def clear_firms():
    with closing(connect()) as connection, connection:
        connection.executescript("DELETE FROM firms; DELETE FROM annual;")
