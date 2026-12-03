"""计算层：纯函数，不访问网络与数据库（便于单测）。"""
from __future__ import annotations

from collections import defaultdict

from .config import INCLUDE_BJ, MAX_SECTORS_PER_ZONE, MIN_SECTOR_STOCKS, ZONES, ZONE_BY_ID

HEAT_LIMIT_WEIGHT = 3.0     # 板块热度 = 涨停家数 × 3 + 涨幅(%)：用于排序展示


def zone_of(code: str) -> str | None:
    """600522 → sh；002241 → sz；300124 → cyb；688017 → kcb；北交所/其他 → None"""
    code = (code or "")[-6:]
    if not code.isdigit():
        return None
    if code.startswith("60"):
        return "sh"
    if code.startswith("00"):
        return "sz"
    if code.startswith("30"):
        return "cyb"
    if code.startswith("68"):
        return "kcb"
    return None


def is_limit_up(code: str, name: str, pct: float) -> bool:
    name = name or ""
    if name.startswith(("*ST", "ST")):
        return pct >= 4.9
    if code[:2] in ("30", "68"):
        return pct >= 19.9
    return pct >= 9.9


def is_limit_down(code: str, name: str, pct: float) -> bool:
    name = name or ""
    if name.startswith(("*ST", "ST")):
        return pct <= -4.9
    if code[:2] in ("30", "68"):
        return pct <= -19.9
    return pct <= -9.9


# ---------- 集团 / 板块聚合 ----------

def aggregate(stocks: list[dict], limit_codes: set[str] | None = None) -> list[dict]:
    """输入：带 industry 的全市场股票列表。输出四大集团及其内部板块（行业）。

    - 集团成交额 = 成员成交额之和；集团换手率 = Σ成交额 / Σ流通市值
    - 板块涨跌幅 = 成交额加权平均（体现资金去向）；板块分值 score = 板块内涨停家数
    - 涨停判定：有涨停池（limit_codes 非空）时以池成员为准；涨停池不可用时才用涨幅阈值兜底
      （阈值会把 +9.9%~9.99% 未封板的算进去，偏高，仅作降级口径）
    - 每集团最多展示 MAX_SECTORS_PER_ZONE 个板块（按热度排序），其余计入 others
    """
    limit_codes = limit_codes or set()
    buckets: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    for s in stocks:
        z = zone_of(s.get("code", ""))
        if z is None:
            continue
        buckets[z][s.get("industry") or "其他"].append(s)

    out = []
    for z in ZONES:
        sectors = []
        total_amount = 0.0
        total_nmc = 0.0
        up_n = down_n = flat_n = 0
        limit_n_zone = 0
        for ind, rows in buckets[z["id"]].items():
            if len(rows) < MIN_SECTOR_STOCKS:
                continue
            amt = sum(r["amount"] for r in rows)
            nmc = sum(r["nmc"] for r in rows)
            pct = (sum(r["pct"] * r["amount"] for r in rows) / amt) if amt > 0 else (
                sum(r["pct"] for r in rows) / len(rows))
            if limit_codes:
                ln = sum(1 for r in rows if r["code"] in limit_codes)
            else:
                ln = sum(1 for r in rows if is_limit_up(r["code"], r["name"], r["pct"]))
            sectors.append({
                "name": ind, "pct": round(pct, 2), "amount": amt, "n": len(rows), "limit_n": ln,
                "score": ln,                               # 字号积分 = 涨停家数（需求 7.3）
                "heat": ln * HEAT_LIMIT_WEIGHT + pct,        # 展示排序：每家涨停约抵 3% 涨幅
                "leaders": sorted(rows, key=lambda r: -r["pct"])[:3],
            })
            total_amount += amt
            total_nmc += nmc
            limit_n_zone += ln
            for r in rows:
                if r["pct"] > 0:
                    up_n += 1
                elif r["pct"] < 0:
                    down_n += 1
                else:
                    flat_n += 1
        sectors.sort(key=lambda s: (-s["heat"], -s["limit_n"], -s["amount"]))
        shown = sectors[:MAX_SECTORS_PER_ZONE]
        others = len(sectors) - len(shown)
        for s in shown:
            s["leaders"] = [{"name": r["name"], "code": r["code"], "pct": round(r["pct"], 2)} for r in s["leaders"]]
            s["amount"] = round(s["amount"], 0)
            s["heat"] = round(s["heat"], 2)
        out.append({
            "id": z["id"], "name": z["name"], "index": z["index"],
            "amount": round(total_amount, 0),
            "turnover": round(total_amount / total_nmc * 100, 2) if total_nmc > 0 else 0.0,
            "stocks": sum(len(v) for v in buckets[z["id"]].values()),
            "up": up_n, "down": down_n, "flat": flat_n,
            "limit_n": limit_n_zone,
            "sectors": shown, "others": others,
        })
    return out


# ---------- 连板统计 ----------

STREAK_GROUPS = (("5+天", 5, 10_000), ("3+天", 3, 4), ("2天", 2, 2))


def streak_groups(pool: list[dict]) -> list[dict]:
    out = []
    for label, lo, hi in STREAK_GROUPS:
        rows = [p for p in pool if lo <= int(p.get("lbc") or 1) <= hi]
        rows.sort(key=lambda p: (-int(p.get("lbc") or 1), p.get("first_time", "")))
        out.append({"group": label, "count": len(rows),
                    "stocks": [{"code": p["code"], "name": p["name"], "days": int(p.get("lbc") or 1)} for p in rows]})
    return out


def sector_streaks(history: list[dict]) -> dict:
    """板块连涨/连跌天数。history：[{trade_date, zone, sector, pct}]（按日期倒序）。
    只统计在最新有数据的交易日上有记录的板块；日期中断则停止累计（保守口径）。"""
    dates = sorted({h["trade_date"] for h in history}, reverse=True)
    if not dates:
        return {"up": [], "down": [], "as_of": None}
    # 同名行业跨集团合并（食品饮料同时在沪市/深市/创业板出现，页面上应只有一条）：
    # 历史表里没有成交额，这里取各集团当日涨幅的简单平均
    by_key: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for h in history:
        by_key[h["sector"]][h["trade_date"]].append(h["pct"])
    ups, downs = [], []
    for sector, per_day in by_key.items():
        series = {d: sum(v) / len(v) for d, v in per_day.items()}
        latest = dates[0]
        if latest not in series:
            continue
        sign = 1 if series[latest] > 0 else -1 if series[latest] < 0 else 0
        if sign == 0:
            continue
        n = 0
        for d in dates:
            if d in series and series[d] * sign > 0:
                n += 1
            else:
                break
        if n >= 2:
            (ups if sign > 0 else downs).append({"name": sector, "days": n, "pct": round(series[latest], 2)})
    ups.sort(key=lambda x: -x["days"])
    downs.sort(key=lambda x: -x["days"])
    return {"up": ups[:8], "down": downs[:8], "as_of": dates[0]}


# ---------- 阵营快讯（规则生成，不做主观利好利空判断） ----------

def headlines(zones: list[dict], gainers: list[dict], losers: list[dict], pool: list[dict]) -> tuple[list, list]:
    red, green = [], []
    hot = sorted((s for z in zones for s in z["sectors"]), key=lambda s: (-s["limit_n"], -s["pct"]))
    top3 = sorted((s for z in zones for s in z["sectors"]), key=lambda s: -s["pct"])[:3]
    bot3 = sorted((s for z in zones for s in z["sectors"]), key=lambda s: s["pct"])[:3]
    for s in hot[:3]:
        if s["limit_n"] > 0:
            if s["pct"] > 0:
                red.append(f"{s['name']} {s['limit_n']} 股涨停 · 板块 {s['pct']:+.2f}% · 成交 {s['amount']/1e8:.0f} 亿")
            else:
                # 有涨停但板块整体下跌：分化行情，如实表述，不写成"领涨"
                red.append(f"{s['name']} {s['limit_n']} 股涨停但板块分化（{s['pct']:+.2f}%）")
    for s in top3:
        if s["pct"] > 0 and s not in hot[:3]:
            red.append(f"{s['name']} 领涨 · {s['pct']:+.2f}% · 成交 {s['amount']/1e8:.0f} 亿")
    for s in bot3:
        if s["pct"] < 0:
            green.append(f"{s['name']} 领跌 · {s['pct']:+.2f}% · 成交 {s['amount']/1e8:.0f} 亿")
    for s in hot[:3]:                       # 涨停最多的板块若整体走弱，归入绿方表述
        if s["limit_n"] > 0 and s["pct"] < 0 and s not in bot3:
            green.append(f"{s['name']} 虽有 {s['limit_n']} 股涨停 · 板块整体 {s['pct']:+.2f}% 承压")
    if gainers:
        g = gainers[0]
        red.append(f"{g['name']} 涨幅榜第一 {g['pct']:+.2f}% · 成交 {g['amount']/1e8:.1f} 亿")
    if losers:
        l = losers[0]
        green.append(f"{l['name']} 跌幅榜第一 {l['pct']:+.2f}%")
    hi = max(pool, key=lambda p: int(p.get("lbc") or 1)) if pool else None
    if hi and int(hi.get("lbc") or 1) >= 2:
        red.append(f"{hi['name']} {hi['lbc']} 连板 · 封板 {hi.get('first_time', '')}")
    return red[:6], green[:6]


# ---------- 分时成交柱 ----------

def bars_5m(trends: list[dict]) -> list[dict]:
    """09:30–15:00 每 5 分钟一根，共 48 根。vol=区间成交额(元)；up=区间末收盘 ≥ 上一区间末收盘。

    午休 11:30 收盘、13:00 为午后第一分钟；9:30（含集合竞价成交）归入第一根。
    """
    if not trends:
        return []
    buckets: dict[str, dict] = {}
    for row in trends:
        hh, mm = int(row["minute"][:2]), int(row["minute"][3:5])
        mins = hh * 60 + mm
        if mins < 9 * 60 + 30 or mins > 15 * 60:
            continue
        if mins > 11 * 60 + 30 and mins < 13 * 60:
            continue
        if mins == 13 * 60:            # 13:00 整点行视为午后第一分钟
            end = 13 * 60 + 5
        elif mins == 9 * 60 + 30:      # 9:30（含集合竞价成交）归入第一根 09:35
            end = 9 * 60 + 35
        elif mins <= 11 * 60 + 30:
            end = 9 * 60 + 30 + ((mins - 9 * 60 - 30 + 4) // 5) * 5
        else:
            end = 13 * 60 + ((mins - 13 * 60 + 4) // 5) * 5
        key = f"{end // 60:02d}:{end % 60:02d}"
        b = buckets.setdefault(key, {"time": end, "vol": 0.0, "close": row["close"]})
        b["vol"] += row["amount"]
        b["close"] = row["close"]           # 后到的分钟覆盖为区间末收盘
    out = []
    prev_close = None
    for key in sorted(buckets):
        b = buckets[key]
        out.append({"time": b["time"], "vol": b["vol"],       # 元，不取整；展示层再换算成亿
                    "close": b["close"],
                    "up": (prev_close is None and b["close"] >= trends[0]["close"])
                          or (prev_close is not None and b["close"] >= prev_close)})
        prev_close = b["close"]
    return out


# ---------- 资金光带（M2 蓝方雪鸽）：双口径 ----------
# 盘中没有可用的"全市场主力净流入"来源（东财分钟资金流本机被断连、日K 盘中不出当日行），
# 故盘中用"上涨个股成交额 − 下跌个股成交额"作近似（即需求 3.1 原意：流入涨方 / 从跌方撤出），
# 收盘后用 Tushare moneyflow_mkt_dc 的主力净流入精确值覆盖。两套口径量级不同，各自归一。
FUND_PROXY_FULL = 0.60     # 盘中近似：涨跌成交额差达总成交额 60% = 满强度（实测温和下跌日约 ±30%）
FUND_EXACT_FULL = 0.05     # 收盘精确：主力净流入占成交额 5% = 满强度（典型日仅 ±1%~3%）
RESERVE_FULL = 0.50        # 预估全天成交额较近 5 日均量缩量 50% 以上 = 观望储备满格


def fund_flow(stocks: list[dict]) -> dict:
    """盘中近似资金净额：上涨个股成交额 − 下跌个股成交额（平盘不计）。单位：元。"""
    up = down = 0.0
    for s in stocks:
        a = s.get("amount") or 0
        if (s.get("pct") or 0) > 0:
            up += a
        elif (s.get("pct") or 0) < 0:
            down += a
    net = up - down
    return {"net": net, "up_amount": up, "down_amount": down,
            "ratio": net / (up + down) if up + down else 0.0}


def fund_view(net: float, total: float, source: str) -> dict:
    """光带驱动参数：ratio = 净额 / 总成交额；intensity 0~1（粗细与流速）。net>0 → 蓝→红（暖），<0 → 绿→蓝（冷）。"""
    ratio = net / total if total else 0.0
    full = FUND_EXACT_FULL if source == "tushare" else FUND_PROXY_FULL
    return {"net": net, "ratio": ratio, "intensity": min(abs(ratio) / full, 1.0), "source": source}


def trading_progress(d) -> float:
    """当日交易进度 0~1（9:30–11:30 / 13:00–15:00 共 240 分钟）；收盘后为 1，开盘前为 0。"""
    mins = d.hour * 60 + d.minute
    am, lm, close = 9 * 60 + 30, 11 * 60 + 30, 15 * 60
    if mins <= am:
        return 0.0
    if mins <= lm:
        return (mins - am) / 240
    if mins <= 13 * 60:
        return 0.5
    if mins >= close:
        return 1.0
    return (120 + mins - 13 * 60) / 240


def reserve_ratio(projected: float | None, avg5: float | None) -> float | None:
    """观望储备 0~1：预估全天成交额较近 5 日均量的缩量比例（放量/持平 = 0）。缺基线返回 None。"""
    if not projected or not avg5 or avg5 <= 0:
        return None
    shrink = (avg5 - projected) / avg5
    return max(0.0, min(shrink / RESERVE_FULL, 1.0))


# ---------- 兵种（M4）：盘中驱逐舰 / 收盘航母+歼击机 ----------
# 老板拍板（2026-12-02）：盘中只画驱逐舰（东财涨停池封板=红方、炸板池=绿方）；
# 航母、歼击机收盘后按 Tushare moneyflow 出现：航母=超大单（≥100 万）净额，歼击机=小单（<5 万）净额。
# 分档只能按金额（手数会被股价扭曲：100 手茅台≈1700 万，100 手 2 元股=20 万）。
DESTROYERS_PER_ZONE = 6
ZB_PER_ZONE = 3
CARRIERS_PER_ZONE = 2
FIGHTER_SWARMS_PER_ZONE = 2
CARRIER_MIN = 1.0e8            # 板块超大单净额 ≥ 1 亿才出航母
FIGHTER_MIN = 5.0e7           # 板块小单净额 ≥ 0.5 亿才出机群


def _group_by_sector(stocks: list[dict], shown: set, industry_of: dict, key_fn) -> dict:
    """把个股按（集团, 申万行业）归并；行业以当日个股快照为准，快照没有才用数据源自带行业。"""
    buckets: dict = {}
    for s in stocks:
        code = s.get("code") or ""
        z = zone_of(code)
        if z is None:
            continue
        ind = industry_of.get(code) or s.get("industry") or ""
        if not ind or (z, ind) not in shown:
            continue
        b = buckets.setdefault((z, ind), {"zone": z, "sector": ind, "count": 0, "boards": 1, "hard": 0})
        key_fn(b, s)
    return buckets


def units_intraday(pool: list[dict], zb_pool: list[dict], shown: set, industry_of: dict) -> list[dict]:
    """盘中兵种：驱逐舰。涨停池 = 红方驱逐舰（boards=最高连板数，hard=一字/未炸板家数），炸板池 = 绿方驱逐舰。
    只画在首页已展示的板块上（shown = {(zone, sector)}）。"""
    out = []

    def _hit(b, s):
        b["count"] += 1
        b["boards"] = max(b["boards"], int(s.get("lbc") or 1))
        if not int(s.get("zbc") or 0):
            b["hard"] += 1

    for (z, _), b in sorted(_group_by_sector(pool, shown, industry_of, _hit).items(),
                             key=lambda kv: (-kv[1]["count"], -kv[1]["boards"], kv[0])):
        if sum(1 for x in out if x["zone"] == z) >= DESTROYERS_PER_ZONE:
            continue
        out.append({**b, "faction": "red"})
    for (z, _), b in sorted(_group_by_sector(zb_pool, shown, industry_of, _hit).items(),
                             key=lambda kv: (-kv[1]["count"], kv[0])):
        if sum(1 for x in out if x["zone"] == z and x["faction"] == "green") >= ZB_PER_ZONE:
            continue
        out.append({"zone": z, "sector": b["sector"], "count": b["count"], "boards": 0, "hard": 0,
                    "faction": "green"})
    return out


def units_from_flow(flows: list[dict], shown: set, industry_of: dict) -> dict:
    """收盘兵种：航母=板块超大单净额 top（≥CARRIER_MIN），歼击机=小单净额 top（≥FIGHTER_MIN）。
    flows: [{code, elg_net, lg_net, sm_net}]（元）。净流入 → 红方（进攻），净流出 → 绿方。"""
    buckets: dict = {}

    def _hit(b, s):
        for k in ("elg_net", "lg_net", "sm_net"):
            b[k] = b.get(k, 0.0) + (s.get(k) or 0.0)

    for (z, _), b in _group_by_sector(flows, shown, industry_of, _hit).items():
        buckets[(z, b["sector"])] = b
    carriers, fighters = [], []
    for kind, key, per_zone, floor in (("carrier", "elg_net", CARRIERS_PER_ZONE, CARRIER_MIN),
                                       ("fighter", "sm_net", FIGHTER_SWARMS_PER_ZONE, FIGHTER_MIN)):
        rows = sorted(((v[key], v) for v in buckets.values() if abs(v[key]) >= floor),
                      key=lambda t: -abs(t[0]))
        n = {}
        for val, v in rows:
            if n.get(v["zone"], 0) >= per_zone:
                continue
            n[v["zone"]] = n.get(v["zone"], 0) + 1
            (carriers if kind == "carrier" else fighters).append({
                "zone": v["zone"], "sector": v["sector"], "net": round(val, 0),
                "faction": "red" if val > 0 else "green"})
    return {"carriers": carriers, "fighters": fighters}


# ---------- 自选股异动（需求 8）----------
VOLUME_RATIO = 2.0             # 预估全天成交额 ≥ 近 5 日均额 × 2 = 放量
QUIET_RATIO = 0.5              # ≤ × 0.5 = 缩量（提示，不算异动）


def amp_threshold(code: str, name: str) -> float:
    """大幅震荡的振幅阈值：ST 2.5% / 创业板科创板 9% / 主板 5%（约等于跌停板幅度的一半）"""
    name = name or ""
    if name.startswith(("*ST", "ST")):
        return 2.5
    return 9.0 if code[:2] in ("30", "68") else 5.0


def watch_alerts(quote: dict, code: str, avg5_amount: float | None, progress: float) -> list[str]:
    """自选股异动标记：涨停 / 跌停 / 放量 / 大幅震荡（+ 缩量提示）。
    quote: 腾讯报价 {price, prev, high, low, amount(元), pct}；avg5_amount: 近 5 日日均成交额（元）。"""
    if not quote or not quote.get("price"):
        return []
    name = quote.get("name") or ""
    pct = quote.get("pct") or 0.0
    flags = []
    if is_limit_up(code, name, pct):
        flags.append("涨停")
    elif is_limit_down(code, name, pct):
        flags.append("跌停")
    prev, high, low = quote.get("prev") or 0.0, quote.get("high") or 0.0, quote.get("low") or 0.0
    if prev > 0 and (high - low) / prev * 100 >= amp_threshold(code, name):
        flags.append("大幅震荡")
    if avg5_amount and avg5_amount > 0 and progress > 0.1 and quote.get("amount"):
        projected = quote["amount"] / progress
        if projected >= avg5_amount * VOLUME_RATIO:
            flags.append("放量")
        elif projected <= avg5_amount * QUIET_RATIO:
            flags.append("缩量")
    return flags


def secid_of(code: str) -> str:
    """6 位代码 → 东财 secid（"1.600900" 沪 / "0.000001" 深）。北交所不适用。"""
    code = (code or "").strip()
    if not code:
        return ""
    return ("1." if code.startswith(("6", "5", "9")) else "0.") + code


__all__ = ["zone_of", "is_limit_up", "is_limit_down", "aggregate", "streak_groups",
           "sector_streaks", "headlines", "bars_5m", "fund_flow", "fund_view", "trading_progress",
           "reserve_ratio", "units_intraday", "units_from_flow", "watch_alerts", "amp_threshold",
           "secid_of", "INCLUDE_BJ"]
