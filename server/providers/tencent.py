"""腾讯行情（快层）：指数 + 自选股报价，批量一次请求。

格式 qt.gtimg.cn/q=sh000001,...（GBK），字段按 ~ 切分：
  [1]名称 [2]代码 [3]现价 [4]昨收 [5]今开 [6]成交量(手) [30]时间 [31]涨跌额 [32]涨跌%
  [33]最高 [34]最低 [37]成交额(万元) [38]换手率% [39]PE [44]流通市值(亿) [45]总市值(亿)
"""
from __future__ import annotations

import json
import re

from ..net import SourceError, get_text

BASE = "https://qt.gtimg.cn/q="
_CODE_RE = re.compile(r'v_(?P<key>[a-z]{2}\d{6})="(?P<body>[^"]*)"')


def ts_to_tx(code: str) -> str:
    """600522 → sh600522；已带 sh/sz 前缀的原样返回"""
    if code[:2] in ("sh", "sz", "bj"):
        return code
    return ("sh" if code[0] == "6" else "bj" if code[0] in "48" else "sz") + code


def tx_to_code(key: str) -> str:
    return key[-6:]


def quotes(keys: list[str]) -> dict[str, dict]:
    """返回 {腾讯key: {...}}，缺失/停牌的 key 不在结果里"""
    if not keys:
        return {}
    out: dict[str, dict] = {}
    chunk = 60
    for i in range(0, len(keys), chunk):
        part = keys[i:i + chunk]
        text = get_text(BASE + ",".join(part), encoding="gbk", timeout=8)
        for m in _CODE_RE.finditer(text):
            f = m.group("body").split("~")
            if len(f) < 40:
                continue
            def fnum(idx: float, default=None):
                try:
                    return float(f[idx])
                except (ValueError, IndexError):
                    return default
            price = fnum(3)
            if price in (None, 0.0):
                continue
            out[m.group("key")] = {
                "name": f[1],
                "code": tx_to_code(m.group("key")),
                "price": price,
                "prev": fnum(4),
                "open": fnum(5),
                "time": f[30] if len(f) > 30 else "",
                "chg": fnum(31),
                "pct": fnum(32),
                "high": fnum(33),
                "low": fnum(34),
                "volume_lots": fnum(6),
                "amount": (fnum(37) or 0.0) * 1e4,          # 万元 → 元
                "turnover": fnum(38),
                "pe": fnum(39),
                "float_mv_yi": fnum(44),
            }
    if not out:
        raise SourceError("tencent quotes empty")
    return out


KLINE_URL = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"


def daily_amounts(tx_code: str, n: int = 6) -> list[dict]:
    """指数日 K：成交额历史。返回 [{date:'20261130', close, amount(元)}] 升序。

    实测每行：[日期, 开, 收, 高, 低, 成交量(手), {}, 换手%?, 成交额(万元), …]，
    成交额在下标 8（已校验：上证 2026-11-30 = 1,094,820,262 万元，与东财日 K 一致）。
    """
    url = f"{KLINE_URL}?_var=kline_dayqfq&param={tx_code},day,,,{n},qfq"
    text = get_text(url, timeout=8)
    body = text.split("=", 1)[1] if "=" in text else text
    data = json.loads(body).get("data") or {}
    node = data.get(tx_code) or {}
    rows = node.get("qfqday") or node.get("day") or []
    out = []
    for r in rows:
        try:
            out.append({"date": r[0].replace("-", ""), "close": float(r[2]),
                        "amount": float(r[8]) * 1e4 if len(r) > 8 and r[8] else None})
        except (TypeError, ValueError, IndexError):
            continue
    return [x for x in out if x.get("amount")]
