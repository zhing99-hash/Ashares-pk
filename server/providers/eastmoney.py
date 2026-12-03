"""东方财富（中层）：涨停池、分时成交、指数日K（昨日成交额）、新闻搜索。

注意：东财列表接口 /api/qt/clist 在本机网络下被拦截，本模块不依赖它。
"""
from __future__ import annotations

import json
import re
from urllib.parse import quote

from ..net import SourceError, encode, get_json, get_text

PUSH2 = "https://push2.eastmoney.com"
PUSH2_HIS = "https://push2his.eastmoney.com"
PUSH2_EX = "https://push2ex.eastmoney.com"
REFERER = "https://quote.eastmoney.com/"


def zt_pool(trade_date: str) -> list[dict]:
    """涨停池（含连板数 lbc、所属行业 hybk、封板时间、炸板次数）"""
    q = encode({
        "ut": "7eea3edcaed734bea9cbfc24409ed989", "dpt": "wz.ztzt",
        "Pageindex": 0, "pagesize": 1000, "sort": "fbt:asc", "date": trade_date,
    })
    d = get_json(f"{PUSH2_EX}/getTopicZTPool?{q}", timeout=10, referer=REFERER) or {}
    pool = (d.get("data") or {}).get("pool") or []
    out = []
    for it in pool:
        code = str(it.get("c", ""))
        out.append({
            "code": code,
            "name": it.get("n", ""),
            "price": (it.get("p") or 0) / 1000.0,
            "pct": it.get("zdp", 0.0),
            "amount": it.get("amount", 0.0),
            "turnover": it.get("hs", 0.0),
            "lbc": int(it.get("lbc") or 1),          # 连板数
            "first_time": f"{(it.get('fbt') or 0)//10000:02d}:{(it.get('fbt') or 0)//100%100:02d}",
            "last_time": f"{(it.get('lbt') or 0)//10000:02d}:{(it.get('lbt') or 0)//100%100:02d}",
            "zbc": int(it.get("zbc") or 0),          # 炸板次数
            "industry": it.get("hybk", ""),
        })
    return out


def zb_pool(trade_date: str) -> list[dict]:
    """炸板池（曾涨停后开板的股票）。字段与涨停池同构；zbc=炸板次数，zf=振幅，无连板数。"""
    q = encode({
        "ut": "7eea3edcaed734bea9cbfc24409ed989", "dpt": "wz.ztzt",
        "Pageindex": 0, "pagesize": 1000, "sort": "fbt:asc", "date": trade_date,
    })
    d = get_json(f"{PUSH2_EX}/getTopicZBPool?{q}", timeout=10, referer=REFERER) or {}
    pool = (d.get("data") or {}).get("pool") or []
    out = []
    for it in pool:
        code = str(it.get("c", ""))
        out.append({
            "code": code,
            "name": it.get("n", ""),
            "price": (it.get("p") or 0) / 1000.0,
            "pct": it.get("zdp", 0.0),
            "amount": it.get("amount", 0.0),
            "turnover": it.get("hs", 0.0),
            "lbc": 0,
            "first_time": f"{(it.get('fbt') or 0)//10000:02d}:{(it.get('fbt') or 0)//100%100:02d}",
            "last_time": "",
            "zbc": int(it.get("zbc") or 0),
            "amp": it.get("zf", 0.0),
            "industry": it.get("hybk", ""),
        })
    return out


def trends(secid: str = "1.000001") -> list[dict]:
    """当日分时成交（含 09:15 起集合竞价段）。返回 [{minute:'09:30', close, amount}] 升序。

    实测字段（按请求字段顺序编号）：f2=YYMMDDHHMM 时间，f4=收盘×100，f9=该分钟成交额(元)。
    f9 全天求和 = 指数当日成交额（已用上证 2026-12-01 校验：8872.96 亿，与日 K 一致）。
    注：ndays 参数实测无效（始终只返回当天），历史成交额不可由本接口获得。
    """
    q = encode({
        "secid": secid, "fields1": "f1,f2,f3,f4,f5,f6,f7,f8",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58", "iscr": 0, "ndays": 1,
    })
    d = get_json(f"{PUSH2_HIS}/api/qt/stock/trends/get?{q}", timeout=10, referer=REFERER) or {}
    data = d.get("data") if isinstance(d, dict) else d
    if not isinstance(data, list):
        return []
    out = []
    for row in data:
        if not isinstance(row, dict):
            continue
        try:
            t = str(row.get("f2", ""))
            out.append({
                "minute": t[-4:-2] + ":" + t[-2:] if len(t) >= 10 else "",
                "close": float(row.get("f4", 0)) / 100.0,
                "amount": float(row.get("f9") or 0),
            })
        except (TypeError, ValueError):
            continue
    return out


def index_kline_amount(secid: str, lmt: int = 3) -> list[dict]:
    """指数日K（用于昨日成交额）"""
    q = encode({"secid": secid, "klt": 101, "fqt": 0, "lmt": lmt, "end": 20500101,
                "fields1": "f1,f2,f3", "fields2": "f51,f52,f53,f54,f55,f56,f57"})
    d = get_json(f"{PUSH2_HIS}/api/qt/stock/kline/get?{q}", timeout=10, referer=REFERER) or {}
    data = d.get("data") or {}
    out = []
    for line in data.get("klines") or []:
        p = line.split(",")
        if len(p) >= 7:
            out.append({"date": p[0].replace("-", ""), "close": float(p[2]), "amount": float(p[6])})
    return out


def news(keyword: str, size: int = 12, sort: str = "default") -> list[dict]:
    """东财新闻搜索。sort=default 按相关度，sort=time 按时间。"""
    param = {
        "uid": "", "keyword": keyword, "type": ["cmsArticleWebOld"], "client": "web",
        "clientType": "web", "clientVersion": "curr",
        "param": {"cmsArticleWebOld": {"searchScope": "default", "sort": sort, "pageIndex": 1,
                                      "pageSize": size, "preTag": "", "postTag": ""}},
    }
    url = "https://search-api-web.eastmoney.com/search/jsonp?" + encode({"cb": "cb", "param": json.dumps(param, ensure_ascii=False)})
    text = get_text(url, timeout=10, referer="https://so.eastmoney.com/")
    m = re.search(r"^\s*cb\((.*)\)\s*;?\s*$", text, re.S)
    d = json.loads(m.group(1) if m else text)
    arts = (d.get("result") or {}).get("cmsArticleWebOld") or []
    out = []
    for a in arts:
        title = re.sub(r"<[^>]+>", "", str(a.get("title", ""))).strip()
        if title:
            content = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str(a.get("content", "")))).strip()
            out.append({
                "id": str(a.get("url") or title),
                "time": str(a.get("date", "")),
                "title": title,
                "content": content[:600],
                "media": str(a.get("mediaName", "")),
                "url": str(a.get("url", "")),
            })
    return out


def history_amounts(secids: list[str]) -> dict[str, list[dict]]:
    out = {}
    for s in secids:
        try:
            out[s] = index_kline_amount(s, lmt=5)
        except SourceError:
            out[s] = []
    return out


__all__ = ["zt_pool", "zb_pool", "trends", "news", "index_kline_amount", "history_amounts"]
