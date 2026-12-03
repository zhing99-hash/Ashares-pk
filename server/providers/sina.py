"""新浪行情（中层 + 慢层）

榜单：Market_Center.getHQNodeData 支持 sort=changepercent/turnoverratio + asc，单页最多 100 条。
全市场扫描：按"新浪行业"节点逐行业翻页（每页 100），一次扫描约 56 页，带节流与限流检测。
"""
from __future__ import annotations

import time

from ..config import INCLUDE_BJ
from ..net import RateLimited, SourceError, encode, get_json, parse_json

BASE = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center."
REFERER = "https://finance.sina.com.cn/"
PAGE_SIZE = 100


def _norm(row: dict, industry: str | None = None) -> dict | None:
    code = str(row.get("code", ""))
    symbol = str(row.get("symbol", ""))
    if not code:
        return None
    if not INCLUDE_BJ and symbol.startswith("bj"):
        return None
    def f(key):
        try:
            return float(row.get(key) or 0)
        except (TypeError, ValueError):
            return 0.0
    d = {
        "code": code,
        "symbol": symbol,
        "name": str(row.get("name", "")).strip(),
        "price": f("trade"),
        "prev": f("settlement"),
        "pct": f("changepercent"),
        "amount": f("amount"),          # 元
        "turnover": f("turnoverratio"),  # %
        "nmc": f("nmc") * 1e4,          # 流通市值 万元 → 元
        "mktcap": f("mktcap") * 1e4,
    }
    if industry is not None:
        d["industry"] = industry
    return d


def rank(sort: str, asc: int, page: int = 1) -> list[dict]:
    """排序榜单页（100 条），剔除北交所与停牌（现价为 0）"""
    q = encode({"page": page, "num": PAGE_SIZE, "sort": sort, "asc": asc,
                "node": "hs_a", "symbol": "", "_s_r_a": "page"})
    data = get_json(BASE + "getHQNodeData?" + q, timeout=10, referer=REFERER)
    out = []
    for row in data or []:
        d = _norm(row)
        if d and d["price"] > 0:
            out.append(d)
    return out


def _page(node: str, page: int) -> list[dict] | None:
    q = encode({"page": page, "num": PAGE_SIZE, "sort": "symbol", "asc": 1,
                "node": node, "symbol": "", "_s_r_a": "page"})
    return get_json(BASE + "getHQNodeData?" + q, timeout=12, referer=REFERER)


def industry_nodes(preferred: tuple[str, ...] = ("申万行业", "新浪行业")) -> list[tuple[str, str]]:
    """返回 [(行业名, 节点代码)]。优先申万一级（31 个，`sw_` 前缀），缺失时回退新浪行业（50 个）。

    实测结构（约 4 层嵌套）：["行情中心", [ ["A股", [ ["新浪行业", [[行业…]], …], ["申万行业", [[行业…]], …] ], … ] ], …]
      行业项 = [行业名, "", 节点码, …]（节点码在下标 2）
    层级不写死：递归查找首个元素 == 分组名 的节点。
    """
    tree = get_json(BASE + "getHQNodes", timeout=10, referer=REFERER) or []
    found: dict[str, list] = {}

    def walk(node):
        if not isinstance(node, list) or not node:
            return
        if isinstance(node[0], str) and node[0] in preferred and len(node) > 1 and isinstance(node[1], list):
            found.setdefault(node[0], node[1])
        for child in node:
            walk(child)

    walk(tree)
    for name in preferred:
        if name in found:
            out = []
            for item in found[name]:
                if isinstance(item, list) and len(item) >= 3 and item[2]:
                    out.append((item[0], item[2]))
            if out:
                return out
    return []


def sweep(throttle: float = 0.35, on_progress=None) -> list[dict]:
    """全市场扫描：逐行业翻页。返回带 industry 标签的股票列表。

    throttle：每页请求间隔（秒）；遇到限流抛 RateLimited，调用方退避。
    """
    nodes = industry_nodes()
    if not nodes:
        raise SourceError("sina industry nodes empty")
    stocks: list[dict] = []
    pages = 0
    for idx, (ind_name, node) in enumerate(nodes):
        page = 1
        while True:
            raw = _page(node, page)
            if raw is None or raw == []:
                break
            rows = []
            for row in raw:
                d = _norm(row, ind_name)
                if d:
                    rows.append(d)
            stocks.extend(rows)
            pages += 1
            if on_progress:
                on_progress(idx + 1, len(nodes), pages)
            if len(raw) < PAGE_SIZE:
                break
            page += 1
            time.sleep(throttle)
        time.sleep(throttle)
    return stocks


def detect_limited(text: str) -> bool:
    return "受限" in text or "频" in text[:120]
