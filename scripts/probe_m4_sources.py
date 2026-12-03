# M4 数据源探测（一次性脚本，不落库、不打印 token）
import json
import sys

sys.path.insert(0, ".")
from server import config  # noqa: E402
from server.net import encode, get_json, get_text, post_json  # noqa: E402
from server.providers import eastmoney, tencent, tushare  # noqa: E402

print("token configured:", bool(config.TUSHARE_TOKEN))

# 1) 东财炸板池
q = encode({"ut": "7eea3edcaed734bea9cbfc24409ed989", "dpt": "wz.ztzt", "Pageindex": 0,
            "pagesize": 5, "sort": "fbt:asc", "date": "20261202"})
try:
    d = get_json("https://push2ex.eastmoney.com/getTopicZBPool?" + q, timeout=10, referer=eastmoney.REFERER) or {}
    pool = (d.get("data") or {}).get("pool") or []
    print("ZB pool:", len(pool), json.dumps(pool[:2], ensure_ascii=False))
except Exception as e:  # noqa: BLE001
    print("ZB pool error:", type(e).__name__, e)

# 2) Tushare 个股资金流（12-01 已收盘）
try:
    rows = tushare.query("moneyflow", "", trade_date="20261201")
    print("moneyflow rows:", len(rows))
    if rows:
        print("fields:", list(rows[0].keys()))
        print("sample:", rows[0])
        codes = {r["ts_code"] for r in rows}
        print("unique codes:", len(codes))
except Exception as e:  # noqa: BLE001
    print("moneyflow error:", type(e).__name__, e)
# 分页探测
try:
    rows = tushare.query("moneyflow", "ts_code,buy_sm_amount,sell_sm_amount", trade_date="20261201", offset=5000, limit=1000)
    print("moneyflow offset=5000 rows:", len(rows), rows[:1])
except Exception as e:  # noqa: BLE001
    print("moneyflow page error:", type(e).__name__, e)

# 3) 腾讯个股日 K（放量基线）
try:
    text = get_text(tencent.KLINE_URL + "?_var=kline_dayqfq&param=sz002241,day,,,6,qfq", timeout=8)
    body = json.loads(text.split("=", 1)[1])
    node = (body.get("data") or {}).get("sz002241") or {}
    rows = node.get("qfqday") or node.get("day") or []
    print("tx kline rows:", len(rows))
    for r in rows[-3:]:
        print("  ", r)
except Exception as e:  # noqa: BLE001
    print("tx kline error:", type(e).__name__, e)

# 4) 东财个股新闻（按名称搜索，按时间排序）
for kw in ("中天科技", "隆基绿能"):
    try:
        items = eastmoney.news(kw, 5, sort="time")
        print("news", kw, len(items))
        for n in items[:3]:
            print("  ", n["time"], n["media"], n["title"][:40])
    except Exception as e:  # noqa: BLE001
        print("news error", kw, type(e).__name__, e)
