"""SQLite 落地（标准库 sqlite3，WAL 模式，按交易日分区）"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime

from .config import DB_PATH

_local = threading.local()
_ddl_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(
  k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS stock_industry(
  code TEXT PRIMARY KEY, name TEXT, industry TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS snapshot_stock(
  trade_date TEXT, code TEXT, name TEXT, zone TEXT, industry TEXT,
  price REAL, pct REAL, amount REAL, turnover REAL, nmc REAL, is_limit INTEGER DEFAULT 0,
  PRIMARY KEY(trade_date, code));
CREATE INDEX IF NOT EXISTS idx_snap_zone ON snapshot_stock(trade_date, zone);
CREATE TABLE IF NOT EXISTS zone_daily(
  trade_date TEXT, zone TEXT, idx REAL, pct REAL, amount REAL, turnover REAL,
  PRIMARY KEY(trade_date, zone));
CREATE TABLE IF NOT EXISTS sector_daily(
  trade_date TEXT, zone TEXT, sector TEXT, pct REAL, amount REAL, n INTEGER, limit_n INTEGER,
  PRIMARY KEY(trade_date, zone, sector));
CREATE TABLE IF NOT EXISTS market_daily(
  trade_date TEXT PRIMARY KEY, total_amount REAL, prev_amount REAL, source TEXT);
CREATE TABLE IF NOT EXISTS fund_flow(
  trade_date TEXT PRIMARY KEY, net_amount REAL, total_amount REAL, source TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS stock_flow(
  trade_date TEXT, code TEXT, elg_net REAL, lg_net REAL, sm_net REAL, net_mf REAL,
  PRIMARY KEY(trade_date, code));
CREATE TABLE IF NOT EXISTS limit_pool(
  trade_date TEXT, code TEXT, name TEXT, lbc INTEGER, industry TEXT,
  first_time TEXT, last_time TEXT, zbc INTEGER, source TEXT,
  PRIMARY KEY(trade_date, code));
CREATE TABLE IF NOT EXISTS intraday(
  trade_date TEXT, minute TEXT, amount REAL, close REAL,
  PRIMARY KEY(trade_date, minute));
CREATE TABLE IF NOT EXISTS watchlist(
  code TEXT PRIMARY KEY, name TEXT, added_at TEXT);
CREATE TABLE IF NOT EXISTS news_cache(
  id TEXT PRIMARY KEY, kind TEXT, time TEXT, title TEXT, media TEXT, url TEXT, fetched_at TEXT);
CREATE TABLE IF NOT EXISTS job_log(
  ts TEXT, job TEXT, status TEXT, detail TEXT);
"""


def _conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        with _ddl_lock:
            c.executescript(SCHEMA)
        _local.conn = c
    return c


@contextmanager
def tx():
    c = _conn()
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise


def query(sql: str, params: tuple | list = ()) -> list[sqlite3.Row]:
    c = _conn()
    return c.execute(sql, params).fetchall()


def query_one(sql: str, params: tuple | list = ()):
    rows = query(sql, params)
    return rows[0] if rows else None


def meta_get(key: str, default=None):
    row = query_one("SELECT v FROM meta WHERE k=?", (key,))
    return row["v"] if row else default


def meta_set(key: str, value, conn=None):
    if conn is not None:
        conn.execute(
            "INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (key, str(value)))
        return
    with tx() as c:
        c.execute("INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                  (key, str(value)))


def log_job(job: str, status: str, detail: str = ""):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with tx() as c:
        c.execute("INSERT INTO job_log(ts,job,status,detail) VALUES(?,?,?,?)", (ts, job, status, detail[:500]))
        c.execute("DELETE FROM job_log WHERE ts < datetime('now','-14 days')")


def recent_jobs(limit: int = 30) -> list[dict]:
    rows = query("SELECT * FROM job_log ORDER BY ts DESC LIMIT ?", (limit,))
    return [dict(r) for r in rows]
