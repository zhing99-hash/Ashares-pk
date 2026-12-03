"""编排层：快/中/慢/新闻四类任务的抓取、落库、调度，以及快照（UI 数据契约）组装。"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta

from . import compute, config, db
from .net import RateLimited, SourceError
from .providers import eastmoney, sina, tencent
from .providers import tushare
from .providers.tencent import ts_to_tx

log = logging.getLogger("jrxq")

INDEX_SECIDS = {"sh000001": "1.000001", "sz399001": "0.399001", "sz399006": "0.399006",
                "sh000688": "1.000688", "sz399106": "0.399106"}
JOBS = ("fast", "mid", "sweep", "news")


def _now() -> datetime:
    return datetime.now()


def _is_trade_day(d: datetime) -> bool:
    cal = db.meta_get("trade_cal")
    if cal:
        days = set(json.loads(cal).get("open") or [])
        closed = set(json.loads(cal).get("closed") or [])
        key = d.strftime("%Y%m%d")
        if key in days:
            return True
        if key in closed:
            return False
    return d.weekday() < 5          # 无日历时按工作日近似


def in_trading_window(d: datetime | None = None) -> bool:
    d = d or _now()
    if not _is_trade_day(d):
        return False
    mins = d.hour * 60 + d.minute
    return 9 * 60 + 15 <= mins <= 15 * 60 + 5


def interval(job: str) -> float:
    base = config.INTERVALS[job]
    trading = in_trading_window()
    if job in ("fast", "mid"):
        return base if trading else base * config.IDLE_MULTIPLIER
    if job == "sweep":
        return base if trading else config.IDLE_SWEEP_INTERVAL
    return base


_STOP_PHRASES = (
    "被中国证监会立案", "被证监会立案", "涉嫌信息披露违法违规", "涉嫌信披违法违规",
    "证监会", "公司", "突发", "刚刚", "最新", "重磅", "快讯", "因",
)
_PUNCT = re.compile(r"[！!，,。：:\s“”\"'（）()【】\[\]0-9A-Za-z%.、丨—\-《》→]+")


def _core(title: str) -> str:
    """标题主体：去标点/数字/字母 + 去通用短语，剩下的就是事件主体（公司名/事项）。"""
    t = _PUNCT.sub("", title or "")
    for w in _STOP_PHRASES:
        t = t.replace(w, "")
    return t


def _same_event(a: str, b: str, threshold: float = 0.6) -> bool:
    """同一事件多稿去重：主体互相包含，或字符二元组包含度 ≥ 阈值。"""
    x, y = _core(a), _core(b)
    if not x or not y:
        return False
    if x in y or y in x:
        return True
    bx = {x[i:i + 2] for i in range(len(x) - 1)}
    by = {y[i:i + 2] for i in range(len(y) - 1)}
    if not bx or not by:
        return False
    return len(bx & by) / min(len(bx), len(by)) >= threshold


def _news_line_for(n: dict, name: str) -> str | None:
    """新闻里跟某只股票相关的那句"人话"：标题含股名 → 标题；否则取正文里含股名且中文占比 ≥ 60%、长度 ≥ 12 的句子（排除表格数字噪声）。"""
    if name in n["title"]:
        return n["title"]
    for sent in re.split(r"[。！？；\n]", n.get("content", "")):
        s = sent.strip()
        cjk = sum(1 for ch in s if "\u4e00" <= ch <= "\u9fff")
        if name in s and len(s) >= 12 and cjk / len(s) >= 0.6:
            return s[:72] + ("…" if len(s) > 72 else "")
    return None


class Service:
    def __init__(self):
        self.lock = threading.RLock()
        self.state: dict = {
            "quotes": {}, "trade_date": None, "market": None, "ranks": {}, "pool": [],
            "bars": [], "news": [], "sweep": None, "sweep_progress": None, "zb_pool": [],
            "stock_news": {"red": [], "green": []}, "watch_news": {}, "watch_base": {},
            "last_ok": {}, "last_err": {}, "running": set(),
        }
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._ensure_watchlist()

    # ---------- 自选股 ----------
    def _ensure_watchlist(self):
        if db.query_one("SELECT COUNT(*) c FROM watchlist")["c"] == 0:
            with db.tx() as c:
                now = _now().isoformat(timespec="seconds")
                for code, name in config.DEFAULT_WATCHLIST:
                    c.execute("INSERT OR IGNORE INTO watchlist(code,name,added_at) VALUES(?,?,?)", (code, name, now))

    def _watch_baselines(self, td: str):
        """自选股近 5 日日均成交额（放量判定基线，腾讯个股日 K）。每个交易日只取一次。"""
        codes = [r["code"] for r in db.query("SELECT code FROM watchlist")]
        base = self.state["watch_base"]
        for code in codes:
            b = base.get(code)
            if b and b.get("date") == td:
                continue
            try:
                hist = [x for x in tencent.daily_amounts(ts_to_tx(code), n=8) if x["date"] < td][-5:]
            except SourceError as e:
                log.warning("watch baseline %s skipped: %s", code, e)
                continue
            if len(hist) >= 2:
                base[code] = {"date": td, "avg5": sum(x["amount"] for x in hist) / len(hist)}

    def watchlist(self) -> list[dict]:
        td = self.state["trade_date"]
        prog = compute.trading_progress(_now()) if td == _now().strftime("%Y%m%d") else 1.0
        out = []
        for r in db.query("SELECT * FROM watchlist ORDER BY added_at, code"):
            code = r["code"]
            q = self.state["quotes"].get(ts_to_tx(code))
            avg5 = (self.state["watch_base"].get(code) or {}).get("avg5")
            amt = (q or {}).get("amount") or 0
            out.append({"code": code, "name": q["name"] if q and q.get("name") else r["name"],
                        "price": q["price"] if q else None, "pct": q["pct"] if q else None,
                        "turnover": q["turnover"] if q else None, "amount": q["amount"] if q else None,
                        "prev": q.get("prev") if q else None, "high": q.get("high") if q else None,
                        "low": q.get("low") if q else None,
                        "flags": compute.watch_alerts(q, code, avg5, prog) if q else [],
                        "avg5": avg5,
                        "projected": amt / prog if amt and prog > 0.1 else None,   # 预估全天成交额（提醒文案用）
                        "news": self.state["watch_news"].get(code)})
        return out

    def watch_add(self, code: str) -> dict:
        code = (code or "").strip()[-6:]
        if not code.isdigit() or compute.zone_of(code) is None:
            raise ValueError(f"无效的沪深A股代码：{code}")
        q = tencent.quotes([ts_to_tx(code)]).get(ts_to_tx(code)) or {}
        with db.tx() as c:
            c.execute("INSERT OR IGNORE INTO watchlist(code,name,added_at) VALUES(?,?,?)",
                       (code, q.get("name", code), _now().isoformat(timespec="seconds")))
        return {"code": code, "name": q.get("name", code)}

    def watch_remove(self, code: str) -> int:
        with db.tx() as c:
            cur = c.execute("DELETE FROM watchlist WHERE code=?", ((code or "")[-6:],))
        return cur.rowcount

    # ---------- 任务 ----------
    def _mark(self, job: str, fn=None, status: str = "ok", detail: str = ""):
        with self.lock:
            if fn:
                self.state["last_ok"][fn] = _now().isoformat(timespec="seconds")
                self.state["last_err"].pop(fn, None)
            elif status != "pending":        # "尚未发布"是收盘前的正常等待状态，不算源异常，不上页面徽标
                self.state["last_err"][job] = f"{status}: {detail}"[:300]
        db.log_job(job, status, detail)

    def run(self, job: str, force: bool = False) -> dict:
        """执行一个任务。force=True 时忽略"交易时段"判断（用于手动触发）。"""
        fn = getattr(self, f"job_{job}")
        with self.lock:
            if job in self.state["running"]:
                return {"job": job, "status": "skipped", "reason": "already running"}
            # 全市场扫描与收盘校正互斥：扫描写的是近似值，不能在校正前后交错覆盖
            rival = {"sweep": "batch", "batch": "sweep"}.get(job)
            if rival and rival in self.state["running"]:
                return {"job": job, "status": "skipped", "reason": f"{rival} running"}
            self.state["running"].add(job)
        t0 = time.time()
        try:
            detail = fn(force=force)
            self._mark(job, fn=job, detail=str(detail)[:400])
            return {"job": job, "status": "ok", "detail": detail, "elapsed": round(time.time() - t0, 1)}
        except RateLimited as e:
            self._mark(job, status="rate_limited", detail=str(e))
            return {"job": job, "status": "rate_limited", "detail": str(e)}
        except SourceError as e:
            pending = "尚未发布" in str(e)      # Tushare 当日数据盘后才出：记为等待，不计入源异常
            self._mark(job, status="pending" if pending else "source_error", detail=str(e))
            return {"job": job, "status": "pending" if pending else "source_error", "detail": str(e)}
        except Exception as e:  # noqa: BLE001
            log.exception("job %s failed", job)
            self._mark(job, status="error", detail=f"{type(e).__name__}: {e}")
            return {"job": job, "status": "error", "detail": f"{type(e).__name__}: {e}"}
        finally:
            with self.lock:
                self.state["running"].discard(job)

    def job_fast(self, force: bool = False) -> str:
        codes = [z["index"] for z in config.ZONES] + list(config.TOTAL_INDEXES)
        codes += [ts_to_tx(r["code"]) for r in db.query("SELECT code FROM watchlist")]
        quotes = tencent.quotes(codes)
        with self.lock:
            self.state["quotes"] = quotes
            for q in quotes.values():
                if len(q["time"]) >= 8:
                    self.state["trade_date"] = q["time"][:8]
                    break
        self._compute_market()        # 锁外执行：基线缺失时可能发网络请求，不能卡住快照接口
        if self.state["trade_date"]:
            self._watch_baselines(self.state["trade_date"])   # 自选股放量基线：每个交易日只取一次
        return f"{len(quotes)} quotes"

    def _compute_market(self):
        q = self.state["quotes"]
        td = self.state["trade_date"]
        total = sum((q.get(k, {}).get("amount") or 0) for k in config.TOTAL_INDEXES)
        if not td or not total:
            self.state["market"] = None
            return
        prev = self._prev_amount(td)
        chg = (total / prev - 1) * 100 if prev else None
        sh = q.get("sh000001", {})
        with self.lock:
            self.state["market"] = {
                "totalAmount": total, "prevAmount": prev, "totalAmountChg": chg,
                "marketPct": sh.get("pct"), "prevDate": db.meta_get("prev_amount_date"),
            }

    def _prev_amount(self, trade_date: str) -> float | None:
        """上一交易日全市场成交额（元）。三级策略：
        ① 本服务每日落库的基线（market_daily，日期 < 今日的最近一条，10 天内直接采信）
        ② 腾讯指数日 K（稳定）→ ③ 东财指数日 K（间歇性不可用；失败 10 分钟内不再重试）
        都没有 → None（UI 显示"基线积累中"）
        """
        row = db.query_one(
            "SELECT * FROM market_daily WHERE trade_date<? AND total_amount IS NOT NULL AND total_amount>0 "
            "ORDER BY trade_date DESC LIMIT 1", (trade_date,))
        if row and (_now() - datetime.strptime(row["trade_date"], "%Y%m%d")).days <= 10:
            db.meta_set("prev_amount_date", row["trade_date"])
            return row["total_amount"]
        if db.meta_get("prev_amount_for") == trade_date:
            v = db.meta_get("prev_amount_value")
            if v:
                return float(v)
        series: list[list[dict]] = []
        try:
            series = [tencent.daily_amounts(k, n=8) for k in config.TOTAL_INDEXES]
        except SourceError:
            pass
        if any(len(s) < 2 for s in series):
            last_try = db.meta_get("prev_amount_attempt") or ""
            blocked = last_try.startswith(trade_date) and last_try[9:] and (
                datetime.now() - datetime.fromisoformat(last_try[9:])).total_seconds() < 600
            if not blocked:
                db.meta_set("prev_amount_attempt", f"{trade_date}|{_now().isoformat(timespec='seconds')}")
                hist = eastmoney.history_amounts([INDEX_SECIDS[k] for k in config.TOTAL_INDEXES])
                series = [hist.get(INDEX_SECIDS[k], []) for k in config.TOTAL_INDEXES]
        if any(len(s) < 2 for s in series):
            return row["total_amount"] if row else None
        # 对齐日期：取两指数都有的、小于今日的最近一天
        dates = sorted({x["date"] for s in series for x in s if x["date"] < trade_date}, reverse=True)
        for d in dates:
            vals = [next((x["amount"] for x in s if x["date"] == d), None) for s in series]
            if all(vals):
                total = sum(vals)
                db.meta_set("prev_amount_for", trade_date)
                db.meta_set("prev_amount_value", total)
                db.meta_set("prev_amount_date", d)
                return total
        return row["total_amount"] if row else None

    def job_mid(self, force: bool = False) -> str:
        td = self.state["trade_date"] or _now().strftime("%Y%m%d")
        gainers = sina.rank("changepercent", 0)[:10]
        losers = sina.rank("changepercent", 1)[:10]
        turnover = sina.rank("turnoverratio", 0)[:10]
        pool = eastmoney.zt_pool(td)
        try:
            zb_pool = eastmoney.zb_pool(td)
        except SourceError as e:       # 炸板池只是驱逐舰的补充来源，失败不影响中层主数据
            log.warning("zb_pool skipped: %s", e)
            zb_pool = []
        bars = compute.bars_5m(eastmoney.trends("1.000001"))
        with self.lock:
            self.state["ranks"] = {"gainers": gainers, "losers": losers, "turnover": turnover}
            self.state["pool"] = pool
            self.state["zb_pool"] = zb_pool
            self.state["bars"] = bars
        with db.tx() as c:
            c.execute("DELETE FROM limit_pool WHERE trade_date=?", (td,))
            c.executemany(
                "INSERT OR REPLACE INTO limit_pool VALUES(?,?,?,?,?,?,?,?,?)",
                [(td, p["code"], p["name"], p["lbc"], p["industry"], p["first_time"], p["last_time"], p["zbc"], "eastmoney")
                 for p in pool])
            c.execute("DELETE FROM intraday WHERE trade_date=?", (td,))
            c.executemany("INSERT OR REPLACE INTO intraday VALUES(?,?,?,?)",
                          [(td, f"{b['time']//60:02d}:{b['time']%60:02d}", b["vol"], b["close"]) for b in bars])
        return f"pool={len(pool)} bars={len(bars)}"

    def job_sweep(self, force: bool = False) -> str:
        td = self.state["trade_date"] or _now().strftime("%Y%m%d")
        with self.lock:
            self.state["sweep_progress"] = {"ind": 0, "total": 0, "pages": 0}
        stocks = sina.sweep(throttle=0.35, on_progress=self._sweep_progress)
        if not stocks:
            raise SourceError("sina sweep empty")
        # 按 code 去重（个别股票会出现在多个行业节点）
        uniq: dict[str, dict] = {}
        for s in stocks:
            uniq.setdefault(s["code"], s)
        stocks = list(uniq.values())
        limit_codes = {p["code"] for p in self.state["pool"]}
        zones = compute.aggregate(stocks, limit_codes)

        def _is_limit(s):
            return s["code"] in limit_codes if limit_codes else compute.is_limit_up(s["code"], s["name"], s["pct"])
        # 当日全市场成交额基线（来自快层腾讯行情），供次日"对比上一交易日"使用
        self._compute_market()
        mk = self.state["market"] or {}
        # 当日已被 Tushare 校正：不能用盘中近似值覆盖精确的个股/板块数据（如夜间重启后的重扫）
        corrected = db.query_one("SELECT 1 FROM market_daily WHERE trade_date=? AND source='tushare'", (td,))
        with db.tx() as c:
            if not corrected:
                c.execute("DELETE FROM snapshot_stock WHERE trade_date=?", (td,))
                c.executemany(
                    "INSERT OR REPLACE INTO snapshot_stock VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    [(td, s["code"], s["name"], compute.zone_of(s["code"]) or "", s["industry"], s["price"], s["pct"],
                      s["amount"], s["turnover"], s["nmc"],
                      1 if _is_limit(s) else 0)
                     for s in stocks if compute.zone_of(s["code"])])
            c.executemany(
                "INSERT OR REPLACE INTO stock_industry VALUES(?,?,?,?)",
                [(s["code"], s["name"], s["industry"], td) for s in stocks])
            if not corrected:
                c.execute("DELETE FROM zone_daily WHERE trade_date=?", (td,))
                c.execute("DELETE FROM sector_daily WHERE trade_date=?", (td,))
                c.executemany("INSERT OR REPLACE INTO zone_daily VALUES(?,?,?,?,?,?)",
                              [(td, z["id"], 0, 0, z["amount"], z["turnover"]) for z in zones])
                c.executemany("INSERT OR REPLACE INTO sector_daily VALUES(?,?,?,?,?,?,?)",
                              [(td, z["id"], s["name"], s["pct"], s["amount"], s["n"], s["limit_n"])
                               for z in zones for s in z["sectors"]])
            if not corrected:
                # 基线来源是腾讯/新浪近似口径；若 Tushare 校正层已写入精确值则不覆盖
                c.execute("INSERT OR REPLACE INTO market_daily VALUES(?,?,?,?)",
                          (td, mk.get("totalAmount") or None, mk.get("prevAmount"), "eastmoney"))
        if corrected:
            self._reaggregate_from_db(td)
            return f"stocks={len(stocks)} zones=4 kept-corrected"
        with self.lock:
            self.state["sweep"] = {"trade_date": td, "zones": zones, "at": _now().isoformat(timespec="seconds")}
            self.state["sweep_progress"] = None
        return f"stocks={len(stocks)} zones={len(zones)}"

    def _sweep_progress(self, ind: int, total: int, pages: int):
        with self.lock:
            self.state["sweep_progress"] = {"ind": ind, "total": total, "pages": pages}

    def job_news(self, force: bool = False) -> str:
        """证监会相关要闻：东财搜索相关度排序 + 标题去重（非官方公告，UI 标注"证监会动态"）。"""
        items: list[dict] = []
        for kw in ("证监会 发布", "证监会"):
            for n in eastmoney.news(kw, 12):
                if not _core(n["title"]):
                    continue                        # 无主体的标题（如"603155，被证监会立案！"）信息量低，丢弃
                if any(n["id"] == x["id"] or _same_event(n["title"], x["title"]) for x in items):
                    continue
                items.append(n)
        items = sorted(items, key=lambda n: n["time"], reverse=True)[:12]
        with self.lock:
            self.state["news"] = items
        with db.tx() as c:
            c.executemany("INSERT OR REPLACE INTO news_cache VALUES(?,?,?,?,?,?,?)",
                          [(n["id"], "csrc", n["time"], n["title"], n["media"], n["url"],
                            _now().isoformat(timespec="seconds")) for n in items])
        self._stock_news(td_hint=True)
        return f"{len(items)} news"

    def _stock_news(self, td_hint: bool = False):
        """个股关联新闻分拣（需求 6）：V1 按客观规则——新闻标题里出现的个股当日上涨 → 红方条，下跌 → 绿方条。
        候选：涨幅榜 / 跌幅榜 / 连板最高 各取前几只，用东财新闻搜索按名称检索、按时间排序，只留当日新闻。
        同时给自选股各取最新一条（供监视面板展示）。"""
        def _today(t: str) -> bool:
            return (t or "")[:10].replace("-", "") == _now().strftime("%Y%m%d")

        def _search(name: str, size: int) -> list[dict]:
            """按股名检索当日新闻；标题或正文含股名即算关联。标题不含股名时，展示正文里含股名的那句话（更贴切）。"""
            try:
                out = []
                for n in eastmoney.news(name, size + 3, sort="time"):
                    if not name or not _today(n["time"]) or (name not in n["title"] and name not in n.get("content", "")):
                        continue
                    line = _news_line_for(n, name)
                    if line:
                        out.append({**n, "text": line, "in_title": name in n["title"]})
                return sorted(out, key=lambda n: not n["in_title"])[:size]
            except SourceError as e:
                log.warning("stock news %s skipped: %s", name, e)
                return []

        red, green, seen = [], [], set()
        per_stock: dict[str, int] = {}
        with self.lock:
            ranks, pool, quotes = self.state["ranks"], self.state["pool"], self.state["quotes"]

        def _ok(r: dict) -> bool:
            return not (r.get("name") or "").startswith(("N", "C"))       # 新股首日涨幅无新闻价值

        cands = [(r, True) for r in ranks.get("gainers", []) if _ok(r)][:2]
        cands += [(r, False) for r in ranks.get("losers", []) if _ok(r)][:2]
        if pool:
            hi = max((p for p in pool if _ok(p)), key=lambda p: int(p.get("lbc") or 1), default=None)
            if hi:
                cands.append((hi, True))
        for r, is_red in cands:
            for n in _search(r["name"], 2):
                if n["id"] in seen or any(_same_event(n["title"], x["title"]) for x in red + green):
                    continue
                if per_stock.get(r["name"], 0) >= 2:
                    break
                seen.add(n["id"])
                per_stock[r["name"]] = per_stock.get(r["name"], 0) + 1
                (red if is_red else green).append({**n, "stock": r["name"], "pct": r["pct"]})
        watch_news = {}
        for code in (r["code"] for r in db.query("SELECT code FROM watchlist")):
            q = quotes.get(ts_to_tx(code)) or {}
            hits = _search(q.get("name", ""), 1)
            if hits:
                watch_news[code] = hits[0]
        with self.lock:
            self.state["stock_news"] = {"red": red[:4], "green": green[:4]}
            self.state["watch_news"] = watch_news
        with db.tx() as c:
            c.executemany("INSERT OR REPLACE INTO news_cache VALUES(?,?,?,?,?,?,?)",
                          [(n["id"], "stock", n["time"], n["title"], n["media"], n["url"],
                            _now().isoformat(timespec="seconds")) for n in red + green])

    def job_batch(self, trade_date: str | None = None, force: bool = False) -> str:
        """Tushare 收盘校正：精确日线/换手/涨停池/连板覆盖当日近似值。"""
        if not tushare.available():
            raise SourceError("TUSHARE_TOKEN 未配置，校正层停用")
        td = trade_date or self.state["trade_date"] or _now().strftime("%Y%m%d")
        # 交易日历（-30 天 ~ +370 天，每天首次运行刷新）
        cal = db.meta_get("trade_cal")
        if not cal or db.meta_get("trade_cal_updated") != _now().strftime("%Y%m%d"):
            start = (_now() - timedelta(days=30)).strftime("%Y%m%d")
            end = (_now() + timedelta(days=370)).strftime("%Y%m%d")
            rows = tushare.query("trade_cal", "cal_date,is_open", exchange="SSE", start_date=start, end_date=end)
            db.meta_set("trade_cal", json.dumps({
                "open": [r["cal_date"] for r in rows if int(r.get("is_open") or 0) == 1],
                "closed": [r["cal_date"] for r in rows if int(r.get("is_open") or 0) == 0]}))
            db.meta_set("trade_cal_updated", _now().strftime("%Y%m%d"))
            cal = db.meta_get("trade_cal")
        if td not in set(json.loads(cal)["open"]):
            raise SourceError(f"{td} 非交易日")
        # 先把全部数据取回并校验，再一次性落库：任一环节缺数据就整体不写，等待下次重试
        # 全市场成交额（上证指数 + 深证综指，Tushare 单位千元）
        amounts = []
        for code in ("000001.SH", "399106.SZ"):
            rows = tushare.index_daily(code, td)
            amounts.append(float(rows[0]["amount"]) * 1000 if rows and rows[0].get("amount") else 0)
        if not all(amounts):
            raise SourceError(f"index_daily {td} 尚未发布")
        total = sum(amounts)
        # 个股日线 + 每日指标：覆盖快照的 price/pct/amount/turnover
        daily_rows = tushare.daily(td)
        basic_rows = tushare.daily_basic(td)
        if not daily_rows or not basic_rows:
            raise SourceError(f"daily/daily_basic {td} 尚未发布")
        # 涨停池：up_stat 形如 "3/6"（6 天 3 板，取板数），num_times=炸板次数
        limit_rows = [r for r in tushare.limit_list_d(td, "U") if compute.zone_of(r["ts_code"][:6])]
        if not limit_rows:
            raise SourceError(f"limit_list_d {td} 尚未发布（历史日期有数据，当日通常盘后更新）")

        def _boards(v) -> int:
            try:
                return int(str(v).split("/")[0])
            except ValueError:
                return 1

        basic = {b["ts_code"]: b for b in basic_rows}
        prev = self._prev_amount(td)
        updated = 0
        with db.tx() as c:
            c.execute("INSERT OR REPLACE INTO market_daily VALUES(?,?,?,?)", (td, total, prev, "tushare"))
            for r in daily_rows:
                code = r["ts_code"][:6]
                if compute.zone_of(code) is None:
                    continue
                b = basic.get(r["ts_code"]) or {}
                cur = c.execute(
                    "UPDATE snapshot_stock SET price=?, pct=?, amount=?, turnover=? WHERE trade_date=? AND code=?",
                    (float(r["close"]), float(r["pct_chg"] or 0), float(r["amount"] or 0) * 1000,
                     float(b.get("turnover_rate") or 0), td, code))
                updated += cur.rowcount if cur.rowcount > 0 else 0
            c.execute("DELETE FROM limit_pool WHERE trade_date=?", (td,))
            c.executemany("INSERT OR REPLACE INTO limit_pool VALUES(?,?,?,?,?,?,?,?,?)",
                          [(td, r["ts_code"][:6], r["name"], _boards(r.get("up_stat")), r.get("industry") or "",
                            str(r.get("first_time") or ""), str(r.get("last_time") or ""),
                            int(r.get("num_times") or 0), "tushare")
                           for r in limit_rows])
            # 快照上的涨停标记与池保持一致
            c.execute("UPDATE snapshot_stock SET is_limit=0 WHERE trade_date=?", (td,))
            c.executemany("UPDATE snapshot_stock SET is_limit=1 WHERE trade_date=? AND code=?",
                          [(td, r["ts_code"][:6]) for r in limit_rows])
        # 当日校正后：用精确值重算集团/板块聚合并覆盖（否则首页仍是盘中近似值）
        sectors = self._reaggregate_from_db(td)
        try:
            self._fill_amount_history(td)       # 近 5 日均量基线（观望储备用）；失败不影响校正结果
        except SourceError as e:
            log.warning("amount history skipped: %s", e)
        return (f"total={total/1e8:.0f}亿 daily={len(daily_rows)} limit={len(limit_rows)} "
                f"updated={updated} sectors={sectors}")

    def _fill_amount_history(self, td: str):
        """近 14 个自然日两指数成交额补入 market_daily（只补缺、不覆盖）。"""
        start = (datetime.strptime(td, "%Y%m%d") - timedelta(days=14)).strftime("%Y%m%d")
        per: dict[str, float] = {}
        for code in ("000001.SH", "399106.SZ"):
            for r in tushare.index_daily_range(code, start, td):
                if r.get("amount"):
                    per[r["trade_date"]] = per.get(r["trade_date"], 0.0) + float(r["amount"]) * 1000
        if not per:
            raise SourceError("index_daily_range 为空")
        with db.tx() as c:
            c.executemany("INSERT OR IGNORE INTO market_daily VALUES(?,?,?,?)",
                          [(d, amt, None, "tushare") for d, amt in per.items()])

    def job_fund(self, trade_date: str | None = None, force: bool = False) -> str:
        """资金光带收盘精确值：Tushare 大盘主力净流入（东财口径，沪+深）。未发布则抛错，10 分钟后重试。"""
        if not tushare.available():
            raise SourceError("TUSHARE_TOKEN 未配置，资金校正停用")
        td = trade_date or self.state["trade_date"] or _now().strftime("%Y%m%d")
        rows = tushare.moneyflow_mkt(td)
        if not rows or rows[0].get("net_amount") is None:
            raise SourceError(f"moneyflow_mkt_dc {td} 尚未发布")
        net = float(rows[0]["net_amount"])
        mk = db.query_one("SELECT total_amount FROM market_daily WHERE trade_date=?", (td,)) or {}
        with db.tx() as c:
            c.execute("INSERT OR REPLACE INTO fund_flow VALUES(?,?,?,?,?)",
                      (td, net, mk["total_amount"] if mk else None, "tushare",
                       _now().isoformat(timespec="seconds")))
        return f"net={net/1e8:.1f}亿"

    def job_flow(self, trade_date: str | None = None, force: bool = False) -> str:
        """收盘兵种数据：Tushare 个股资金流（超大单/大单/小单买卖额）→ stock_flow 表。航母、歼击机由此出现。"""
        if not tushare.available():
            raise SourceError("TUSHARE_TOKEN 未配置，兵种资金流停用")
        td = trade_date or self.state["trade_date"] or _now().strftime("%Y%m%d")
        rows = tushare.moneyflow(td)
        if len(rows) < 1000:
            raise SourceError(f"moneyflow {td} 尚未发布（仅 {len(rows)} 行）")
        data = []
        for r in rows:
            code = r["ts_code"][:6]
            if compute.zone_of(code) is None:
                continue
            f = lambda a, b: (float(r.get(a) or 0) - float(r.get(b) or 0)) * 1e4     # 万元 → 元
            data.append((td, code, f("buy_elg_amount", "sell_elg_amount"),
                         f("buy_lg_amount", "sell_lg_amount"), f("buy_sm_amount", "sell_sm_amount"),
                         float(r.get("net_mf_amount") or 0) * 1e4))
        if not data:
            raise SourceError(f"moneyflow {td} 无沪深A股数据")
        with db.tx() as c:
            c.executemany("INSERT OR REPLACE INTO stock_flow VALUES(?,?,?,?,?,?)", data)
        return f"stocks={len(data)}"

    def _units_snapshot(self, td: str, sweep_td: str | None, zones: list[dict]) -> dict:
        """兵种快照。盘中：驱逐舰（涨停池=红方 / 炸板池=绿方）驶向已展示的板块；
        收盘后（stock_flow 当日有数据）：加航母（超大单净额）与歼击机（小单净额）。
        行业映射以当日个股快照（申万）为准，快照没有才用数据源自带行业。"""
        shown = {(z["id"], s["name"]) for z in zones for s in z["sectors"]}
        if not shown or not sweep_td:
            return {"mode": "intraday", "destroyers": [], "carriers": [], "fighters": []}
        industry_of = {r["code"]: r["industry"] for r in db.query(
            "SELECT code, industry FROM snapshot_stock WHERE trade_date=? AND industry IS NOT NULL", (sweep_td,))}
        destroyers = compute.units_intraday(self.state["pool"], self.state["zb_pool"], shown, industry_of)
        flows = db.query(
            "SELECT code, elg_net, sm_net FROM stock_flow WHERE trade_date=?", (td,))
        if len(flows) < 1000:
            return {"mode": "intraday", "destroyers": destroyers, "carriers": [], "fighters": []}
        exact = compute.units_from_flow([dict(r) for r in flows], shown, industry_of)
        return {"mode": "close", "as_of": td, "destroyers": destroyers, **exact}

    def _fund_snapshot(self, td: str, market: dict | None) -> dict | None:
        """资金光带数据。收盘精确值（fund_flow 表）优先；否则按最近一个有个股快照的交易日算盘中近似。
        观望储备 = 预估全天成交额较近 5 日均量的缩量比例（盘中按交易进度折算预估）。"""
        total = (market or {}).get("totalAmount") or 0.0
        exact = db.query_one("SELECT * FROM fund_flow WHERE trade_date=? AND source='tushare'", (td,))
        if exact and exact["net_amount"] is not None:
            net = exact["net_amount"]
            total = total or exact["total_amount"] or 0.0
            view = compute.fund_view(net, total, "tushare")
            view.update(up_amount=None, down_amount=None, as_of=td)
        else:
            row = db.query_one("SELECT MAX(trade_date) d FROM snapshot_stock WHERE trade_date<=?", (td,))
            d = row["d"] if row else None
            r = db.query_one(
                "SELECT SUM(CASE WHEN pct>0 THEN amount ELSE 0 END) up, "
                "SUM(CASE WHEN pct<0 THEN amount ELSE 0 END) dn FROM snapshot_stock WHERE trade_date=?", (d,)) if d else None
            up, dn = (r["up"] or 0.0, r["dn"] or 0.0) if r else (0.0, 0.0)
            if not up and not dn:
                return None
            # 分母必须与分子同源（同一份个股扫描），不能混用指数成交额
            view = compute.fund_view(up - dn, up + dn, "proxy")
            view.update(up_amount=up, down_amount=dn, as_of=d)
        hist = [x["total_amount"] for x in db.query(
            "SELECT total_amount FROM market_daily WHERE trade_date<? AND total_amount>0 "
            "ORDER BY trade_date DESC LIMIT 5", (td,))]
        avg5 = sum(hist) / len(hist) if len(hist) >= 2 else None
        now = _now()
        today = td == now.strftime("%Y%m%d")
        prog = compute.trading_progress(now) if today else 1.0
        if today and prog <= 0.1:
            projected = None           # 开盘 24 分钟内样本太少，不做预估
        elif prog < 1:
            projected = total / prog if total else None
        else:
            projected = total or ((view.get("up_amount") or 0) + (view.get("down_amount") or 0)) or None
        view.update(reserve=compute.reserve_ratio(projected, avg5), avg5=avg5, avg_days=len(hist),
                    projected=projected)
        return view

    def _reaggregate_from_db(self, trade_date: str) -> int:
        """用已落库的个股快照 + 涨停池重算集团/板块聚合，覆盖 zone_daily / sector_daily。
        返回写入的板块数；快照为空时不做任何事。"""
        rows = db.query("SELECT * FROM snapshot_stock WHERE trade_date=?", (trade_date,))
        if not rows:
            return 0
        stocks = [{"code": r["code"], "name": r["name"], "price": r["price"], "pct": r["pct"],
                   "amount": r["amount"] or 0, "turnover": r["turnover"] or 0, "nmc": r["nmc"] or 0,
                   "industry": r["industry"]} for r in rows]
        limit_codes = {r["code"] for r in db.query(
            "SELECT code FROM limit_pool WHERE trade_date=?", (trade_date,))}
        zones = compute.aggregate(stocks, limit_codes or None)
        with db.tx() as c:
            c.execute("DELETE FROM zone_daily WHERE trade_date=?", (trade_date,))
            c.execute("DELETE FROM sector_daily WHERE trade_date=?", (trade_date,))
            c.executemany("INSERT OR REPLACE INTO zone_daily VALUES(?,?,?,?,?,?)",
                          [(trade_date, z["id"], 0, 0, z["amount"], z["turnover"]) for z in zones])
            c.executemany("INSERT OR REPLACE INTO sector_daily VALUES(?,?,?,?,?,?,?)",
                          [(trade_date, z["id"], s["name"], s["pct"], s["amount"], s["n"], s["limit_n"])
                           for z in zones for s in z["sectors"]])
        with self.lock:
            self.state["sweep"] = {"trade_date": trade_date, "zones": zones,
                                   "at": _now().isoformat(timespec="seconds")}
        return sum(len(z["sectors"]) for z in zones)

    # ---------- 快照组装 ----------
    def _zones_from_db(self, trade_date: str) -> dict | None:
        row = db.query_one("SELECT MAX(trade_date) d FROM sector_daily WHERE trade_date<=?", (trade_date,))
        if not row or not row["d"]:
            return None
        d = row["d"]
        zd = {r["zone"]: r for r in db.query("SELECT * FROM zone_daily WHERE trade_date=?", (d,))}
        sectors: dict[str, list] = {z["id"]: [] for z in config.ZONES}
        for r in db.query("SELECT * FROM sector_daily WHERE trade_date=?", (d,)):
            sectors[r["zone"]].append({
                "name": r["sector"], "pct": r["pct"], "amount": r["amount"], "n": r["n"],
                "limit_n": r["limit_n"], "score": r["limit_n"], "leaders": [],
            })
        for lst in sectors.values():
            lst.sort(key=lambda s: (-(s["limit_n"] * compute.HEAT_LIMIT_WEIGHT + s["pct"]), -s["limit_n"]))
            for s in lst:
                s["heat"] = round(s["limit_n"] * compute.HEAT_LIMIT_WEIGHT + s["pct"], 2)
        return {"trade_date": d, "zones": [
            {"id": z["id"], "name": z["name"], "index": z["index"],
             "amount": zd[z["id"]]["amount"] if z["id"] in zd else 0.0,
             "turnover": zd[z["id"]]["turnover"] if z["id"] in zd else 0.0,
             "limit_n": sum(s["limit_n"] for s in sectors[z["id"]]),
             "up": 0, "down": 0, "flat": 0, "stocks": 0,
             "sectors": sectors[z["id"]][: config.MAX_SECTORS_PER_ZONE], "others": 0}
            for z in config.ZONES]}

    def snapshot(self) -> dict:
        with self.lock:
            st = json.loads(json.dumps(self.state, default=str))   # 深拷贝，避免持锁期间被改
        td = st["trade_date"] or _now().strftime("%Y%m%d")
        quotes = st["quotes"]
        zones_src = None
        sweep_td = None                   # 板块数据对应的交易日（个股行业映射用）
        if st["sweep"] and st["sweep"]["trade_date"] == td:
            zones_src = st["sweep"]["zones"]
            sweep_as_of = st["sweep"]["at"]
            sweep_td = td
        else:
            fallback = self._zones_from_db(td)
            if fallback:
                zones_src = fallback["zones"]
                sweep_as_of = fallback["trade_date"]
                sweep_td = fallback["trade_date"]
        zones = []
        for z in zones_src or []:
            q = quotes.get(z["index"], {})
            zones.append({**z, "idx": q.get("price"), "pct": q.get("pct"),
                          "turnover": q.get("turnover", z["turnover"]) if q.get("turnover") else z["turnover"]})

        def decorate(rows):
            out = []
            for r in rows or []:
                out.append({"code": r["code"], "name": r["name"], "price": r["price"], "pct": round(r["pct"], 2),
                            "amount": r.get("amount", 0), "turnover": round(r["turnover"], 2) if r.get("turnover") is not None else None,
                            "limit": compute.is_limit_up(r["code"], r["name"], r["pct"]),
                            "limit_down": compute.is_limit_down(r["code"], r["name"], r["pct"])})
            return out
        ranks = st["ranks"]
        red, green = compute.headlines(zones, ranks.get("gainers", []), ranks.get("losers", []), st["pool"])
        hist = [dict(r) for r in db.query(
            "SELECT trade_date, zone, sector, pct FROM sector_daily WHERE trade_date<=? ORDER BY trade_date DESC LIMIT 2000", (td,))]
        streaks = compute.sector_streaks(hist)
        errors = {k: v for k, v in st["last_err"].items()}
        return {
            "meta": {
                "trade_date": td, "updated_at": _now().isoformat(timespec="seconds"),
                "mode": "live", "poll_seconds": config.INTERVALS["fast"],
                "sources": {"tushare": tushare.available(), "in_trading": in_trading_window()},
                "times": {**st["last_ok"], "sweep": sweep_as_of if zones_src else None, "news": st["last_ok"].get("news")},
                "sweep_running": st["sweep_progress"], "sweep_as_of": sweep_as_of if zones_src else None,
                "errors": errors,
                "streaks_as_of": streaks["as_of"],
            },
            "market": st["market"],
            "indexes": [{"code": k, "name": config.INDEX_NAMES.get(k, k), "val": quotes.get(k, {}).get("price"),
                         "pct": quotes.get(k, {}).get("pct")} for k in INDEX_SECIDS],
            "zones": zones,
            "gainers": decorate(ranks.get("gainers")),
            "losers": decorate(ranks.get("losers")),
            "turnover_top": decorate(ranks.get("turnover")),
            "streaks": compute.streak_groups(st["pool"]),
            "csrc_news": st["news"],
            "red_news": red, "green_news": green,
            "sector_streaks": {"up": [{"name": s["name"], "days": s["days"]} for s in streaks["up"]],
                               "down": [{"name": s["name"], "days": s["days"]} for s in streaks["down"]]},
            "watchlist": self.watchlist(),
            "intraday": [{"time": b["time"], "vol": round(b["vol"] / 1e8, 2), "up": b["up"]} for b in st["bars"]],
            "limits": {"max_sectors": config.MAX_SECTORS_PER_ZONE},
            "fund": self._fund_snapshot(td, st["market"]),
            "units": self._units_snapshot(td, sweep_td, zones) if zones_src else
                     {"mode": "intraday", "destroyers": [], "carriers": [], "fighters": []},
            "red_headlines": st["stock_news"]["red"], "green_headlines": st["stock_news"]["green"],
            "zb_count": len(st["zb_pool"]),
        }

    # ---------- M5 三级钻取：板块 / 个股详情 ----------
    def _latest_snap_td(self, td: str) -> str | None:
        row = db.query_one("SELECT MAX(trade_date) d FROM snapshot_stock WHERE trade_date<=?", (td,))
        return row["d"] if row and row["d"] else None

    def _zone_name(self, zone: str) -> str:
        for z in config.ZONES:
            if z["id"] == zone:
                return z["name"]
        return zone

    def _sweep_zones(self, td: str):
        """当前 sweep 快照的 zones（板块数据对应的交易日）。"""
        with self.lock:
            s = self.state["sweep"]
        if s and s.get("trade_date") == td:
            return s["zones"], td
        fallback = self._zones_from_db(td)
        if fallback:
            return fallback["zones"], fallback["trade_date"]
        return [], None

    def sector_detail(self, zone: str, sector: str) -> dict:
        """板块详情（需求 4.3 第二级）：板块内个股列表 + 板块聚合 + 该板块兵种 + 板块资金流（收盘后）。"""
        zone = (zone or "").strip()
        sector = (sector or "").strip()
        if not zone or not sector:
            raise ValueError("zone 与 sector 必填")
        with self.lock:
            st = json.loads(json.dumps(self.state, default=str))
        td = st["trade_date"] or _now().strftime("%Y%m%d")
        snap_td = self._latest_snap_td(td)
        rows = db.query(
            "SELECT code, name, price, pct, amount, turnover, nmc, is_limit FROM snapshot_stock "
            "WHERE trade_date=? AND zone=? AND industry=? ORDER BY pct DESC, amount DESC", (snap_td, zone, sector)) if snap_td else []
        n = len(rows)
        amount = sum(r["amount"] or 0 for r in rows)
        pct = (sum((r["amount"] or 0) * (r["pct"] or 0) for r in rows) / amount) if amount else None
        up = sum(1 for r in rows if (r["pct"] or 0) > 0)
        down = sum(1 for r in rows if (r["pct"] or 0) < 0)
        flat = n - up - down
        stocks = [{
            "code": r["code"], "name": r["name"], "price": r["price"], "pct": round(r["pct"] or 0, 2),
            "amount": r["amount"] or 0, "turnover": round(r["turnover"], 2) if r["turnover"] is not None else None,
            "nmc": r["nmc"], "is_limit": bool(r["is_limit"]),
        } for r in rows]
        # 该板块兵种（复用兵种快照，只留本板块）
        zones_src, sweep_td = self._sweep_zones(td)
        shown = {(z["id"], s["name"]) for z in zones_src for s in z["sectors"]}
        units = {"destroyers": [], "carriers": [], "fighters": []}
        if shown and sweep_td:
            un = self._units_snapshot(td, sweep_td, zones_src)
            for k in units:
                units[k] = [x for x in un.get(k, []) if x["zone"] == zone and x["sector"] == sector]
        # 板块资金流（收盘后 stock_flow 当日有数据才汇总）
        flow = None
        codes = [r["code"] for r in rows]
        if codes:
            frow = db.query_one(
                "SELECT SUM(elg_net) elg, SUM(lg_net) lg, SUM(sm_net) sm FROM stock_flow "
                "WHERE trade_date=? AND code IN (%s)" % ",".join("?" * len(codes)), (td, *codes))
            if frow and frow["elg"] is not None:
                flow = {"elg_net": round(frow["elg"], 0), "lg_net": round(frow["lg"] or 0, 0),
                        "sm_net": round(frow["sm"] or 0, 0), "as_of": td}
        return {
            "zone": zone, "zone_name": self._zone_name(zone), "sector": sector,
            "trade_date": snap_td, "as_of": td,
            "pct": round(pct, 2) if pct is not None else None, "amount": amount,
            "limit_n": sum(1 for r in rows if r["is_limit"]), "n": n,
            "up": up, "down": down, "flat": flat, "stocks": stocks,
            "units": units, "flow": flow,
        }

    def stock_detail(self, code: str) -> dict:
        """个股详情（需求 4.3 第三级）：基础 + 分时 + 日K + 资金流 + 新闻 + 异动标记。"""
        code = (code or "").strip()[-6:]
        if not code.isdigit() or len(code) != 6:
            raise ValueError("无效代码")
        with self.lock:
            st = json.loads(json.dumps(self.state, default=str))
        td = st["trade_date"] or _now().strftime("%Y%m%d")
        tx = ts_to_tx(code)
        q = st["quotes"].get(tx)
        if not q:
            try:
                q = tencent.quotes([tx]).get(tx) or {}
            except SourceError:
                q = {}
        snap_td = self._latest_snap_td(td)
        snap = db.query_one("SELECT * FROM snapshot_stock WHERE trade_date=? AND code=?", (snap_td, code)) if snap_td else None
        name = q.get("name") or (snap["name"] if snap else "") or code
        prog = compute.trading_progress(_now()) if td == _now().strftime("%Y%m%d") else 1.0
        b = st["watch_base"].get(code)
        if b and b.get("date") == td:
            avg5 = b.get("avg5")
        else:
            try:
                hist = [x for x in tencent.daily_amounts(tx, n=8) if x["date"] < td][-5:]
                avg5 = sum(x["amount"] for x in hist) / len(hist) if len(hist) >= 2 else None
            except SourceError:
                avg5 = None
        flags = compute.watch_alerts(q, code, avg5, prog) if q.get("price") else []
        # 分时：东财分钟线（个股 secid）
        trends = []
        try:
            trends = eastmoney.trends(compute.secid_of(code))
        except SourceError as e:
            log.warning("stock trends %s skipped: %s", code, e)
        # 日K：腾讯近 60 日（date/close/amount）
        kline = []
        try:
            kline = [x for x in tencent.daily_amounts(tx, n=60) if x["date"] <= td][-60:]
        except SourceError as e:
            log.warning("stock kline %s skipped: %s", code, e)
        # 资金流：stock_flow 当日（收盘后），否则最近一日
        flow = None
        frow = db.query_one("SELECT trade_date, elg_net, lg_net, sm_net, net_mf FROM stock_flow WHERE code=?", (code,))
        if frow and frow["trade_date"] == td:
            flow = {"elg_net": frow["elg_net"], "lg_net": frow["lg_net"], "sm_net": frow["sm_net"],
                    "net": frow["net_mf"], "as_of": td}
        elif frow:
            flow = {"elg_net": frow["elg_net"], "lg_net": frow["lg_net"], "sm_net": frow["sm_net"],
                    "net": frow["net_mf"], "as_of": frow["trade_date"]}
        # 新闻：按股名检索（不限当日，取前 8 条含股名的近期新闻）
        news = []
        if name and name != code:
            try:
                for n in eastmoney.news(name, 12, sort="time"):
                    if name not in n["title"] and name not in n.get("content", ""):
                        continue
                    line = _news_line_for(n, name)
                    if line:
                        news.append({"time": (n.get("time") or "")[:16], "title": n["title"],
                                     "text": line, "media": n.get("media", ""), "url": n.get("url", "")})
                    if len(news) >= 8:
                        break
            except SourceError as e:
                log.warning("stock news %s skipped: %s", code, e)
        return {
            "code": code, "name": name, "zone": compute.zone_of(code), "zone_name": self._zone_name(compute.zone_of(code)),
            "sector": snap["industry"] if snap else None,
            "price": q.get("price"), "prev": q.get("prev"), "high": q.get("high"), "low": q.get("low"),
            "pct": q.get("pct"), "amount": q.get("amount"), "turnover": q.get("turnover"),
            "nmc": snap["nmc"] if snap else None, "is_limit": bool(snap["is_limit"]) if snap else False,
            "flags": flags, "avg5": avg5, "trade_date": snap_td,
            "trends": [{"minute": t["minute"], "close": t["close"]} for t in trends],
            "kline": kline, "flow": flow, "news": news,
        }

    def sweep_is_fresh(self) -> bool:
        """非交易时段判断今日是否已有"收盘后"扫描，避免夜间反复全市场扫描。"""
        s = self.state["sweep"]
        if not s or not self.state["trade_date"] or s["trade_date"] != self.state["trade_date"]:
            return False
        today = _now().strftime("%Y%m%d")
        if s["trade_date"] != today:
            return True                                  # 最近交易日在今天之前：数据已定格
        return datetime.fromisoformat(s["at"]) >= _now().replace(hour=15, minute=5, second=0, microsecond=0)

    # ---------- 调度 ----------
    def start(self, background: bool = True):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def loop():
            next_at = {j: 0.0 for j in JOBS}
            while not self._stop.is_set():
                now = time.time()
                for job in JOBS:
                    if now < next_at[job] or job in self.state["running"]:
                        continue
                    if job == "sweep" and not in_trading_window() and self.sweep_is_fresh():
                        next_at[job] = now + config.IDLE_SWEEP_INTERVAL
                        continue
                    # 每个任务在独立线程里跑：全市场扫描（约 43 秒）不再阻塞 5 秒一次的快层
                    threading.Thread(target=self.run, args=(job,), name=f"jrxq-{job}", daemon=True).start()
                    next_at[job] = time.time() + interval(job)
                self._maybe_batch()
                self._stop.wait(0.5)
        self._thread = threading.Thread(target=loop, name="jrxq-scheduler", daemon=True)
        self._thread.start()

    def _maybe_batch(self):
        """收盘后（17:30 起）且配置了 token：当日校正分三步（日线 → 资金光带 → 兵种资金流），各自只成功一次；失败后每 10 分钟重试。"""
        if not tushare.available() or not self.state["trade_date"]:
            return
        if _now().strftime("%H:%M") < "17:30":
            return
        td = self.state["trade_date"]
        steps = ("batch", "fund", "flow")
        if any(j in self.state["running"] for j in steps):
            return
        pending = [j for j in steps if db.meta_get(f"{j}_done_{td}") != "ok"]
        if not pending:
            return
        last = db.meta_get("batch_attempt") or ""
        if last.startswith(td) and last[9:] and (
                _now() - datetime.fromisoformat(last[9:])).total_seconds() < 600:
            return
        db.meta_set("batch_attempt", f"{td}|{_now().isoformat(timespec='seconds')}")
        # 独立线程执行（多次 Tushare 请求），不阻塞调度循环
        threading.Thread(target=self._batch_worker, args=(td, pending), name="jrxq-batch", daemon=True).start()

    def _batch_worker(self, td: str, jobs: list[str]):
        for job in jobs:
            res = self.run(job)
            # 只有成功才算完成；失败/被跳过（扫描进行中）10 分钟后由 _maybe_batch 重试
            db.meta_set(f"{job}_done_{td}", res["status"] if res["status"] == "ok" else "failed")
            if res["status"] != "ok":
                break

    def stop(self):
        self._stop.set()
