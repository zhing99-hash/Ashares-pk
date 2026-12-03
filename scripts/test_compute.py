# 计算层单测（纯函数，不联网）
import sys
from datetime import datetime
from server import compute

def eq(a, b, msg):
    assert a == b, f"{msg}: {a!r} != {b!r}"

# zone_of
for code, z in [("600522","sh"),("601012","sh"),("002241","sz"),("000001","sz"),("300124","cyb"),
                ("688017","kcb"),("689009","kcb"),("920505",None),("430047",None),("sh600522","sh")]:
    eq(compute.zone_of(code), z, f"zone_of {code}")
# 涨停判定
assert compute.is_limit_up("600522","中天科技",10.03) and not compute.is_limit_up("600522","中天科技",9.5)
assert compute.is_limit_up("300001","X",20.0) and not compute.is_limit_up("300001","X",10.0)
assert compute.is_limit_up("600001","*ST甲",4.95)
assert compute.is_limit_down("600001","乙",-10.02) and not compute.is_limit_down("300001","乙",-10.0)

# 聚合
stocks = [
    {"code":"600001","name":"A","pct":2.0,"amount":100,"nmc":1000,"industry":"银行"},
    {"code":"600002","name":"B","pct":10.0,"amount":300,"nmc":1000,"industry":"银行"},
    {"code":"600003","name":"C","pct":-1.0,"amount":300,"nmc":1000,"industry":"银行"},
    {"code":"000001","name":"D","pct":1.0,"amount":50,"nmc":500,"industry":"银行"},
    {"code":"000002","name":"E","pct":3.0,"amount":150,"nmc":500,"industry":"银行"},
    {"code":"000003","name":"F","pct":0.0,"amount":100,"nmc":500,"industry":"银行"},
    {"code":"300001","name":"G","pct":5.0,"amount":80,"nmc":400,"industry":"IT服务"},   # 只1只 → 被 MIN_SECTOR_STOCKS 过滤
    {"code":"920001","name":"H","pct":30.0,"amount":9999,"nmc":1,"industry":"北交"},     # 北交所忽略
]
zones = {z["id"]: z for z in compute.aggregate(stocks, {"600002"})}
eq(zones["sh"]["amount"], 700, "sh amount")
eq(round(zones["sh"]["turnover"], 2), 23.33, "sh turnover = 700/3000")
sh = zones["sh"]["sectors"][0]
eq(sh["limit_n"], 1, "limit_n"); eq(round(sh["pct"], 2), 4.14, "amount weighted pct")
eq(zones["sz"]["amount"], 300, "sz amount"); eq(round(zones["sz"]["sectors"][0]["pct"], 2), 1.67, "sz pct")
eq(zones["cyb"]["sectors"], [], "tiny sector filtered")

# 分时桶：9:30 归第一根 09:35；13:00 归 13:05；共 48 根；金额求和守恒
trends = []
for m in range(9*60+30, 11*60+31):
    trends.append({"minute": f"{m//60:02d}:{m%60:02d}", "close": 100 + m*0.01, "amount": 10.0})
for m in range(13*60, 15*60+1):
    trends.append({"minute": f"{m//60:02d}:{m%60:02d}", "close": 100 + m*0.01, "amount": 10.0})
bars = compute.bars_5m(trends)
eq(len(bars), 48, "48 bars")
eq(bars[0]["time"], 9*60+35, "first bar 09:35"); eq(bars[0]["vol"], 60.0, "09:35 bucket = 6 分钟 × 10 元")
eq(bars[23]["time"], 11*60+30, "bar 24 = 11:30"); eq(bars[24]["time"], 13*60+5, "bar 25 = 13:05")
eq(bars[-1]["time"], 15*60, "last = 15:00")
eq(sum(b["vol"] for b in bars), sum(t["amount"] for t in trends), "amount conserved (元)")
eq([b["up"] for b in bars[:3]], [True, True, True], "monotonic up")
# 下跌桶
down = [{"minute": "09:31", "close": 100, "amount": 1}, {"minute": "09:32", "close": 99, "amount": 1},
        {"minute": "09:36", "close": 98, "amount": 1}]
db = compute.bars_5m(down)
eq([b["up"] for b in db], [False, False], "首根对比首点(100→99 跌)，次根 99→98 跌")

# 连板分组
pool = [{"code":"1","name":"a","lbc":9,"first_time":"09:30"},{"code":"2","name":"b","lbc":4,"first_time":"10:00"},
        {"code":"3","name":"c","lbc":3,"first_time":"09:35"},{"code":"4","name":"d","lbc":2,"first_time":"09:31"},
        {"code":"5","name":"e","lbc":1,"first_time":"09:31"}]
g = {x["group"]: [s["days"] for s in x["stocks"]] for x in compute.streak_groups(pool)}
eq(g["5+天"], [9], "5+"); eq(g["3+天"], [4, 3], "3+ 按 -lbc 再按封板时间")

eq(g["2天"], [2], "2")
# 板块连涨：日期中断即停止
hist = [
 {"trade_date":"20261201","zone":"sh","sector":"银行","pct":1.0},
 {"trade_date":"20261130","zone":"sh","sector":"银行","pct":0.5},
 {"trade_date":"20261127","zone":"sh","sector":"银行","pct":-0.2},
 {"trade_date":"20261201","zone":"sh","sector":"煤炭","pct":-1.0},
 {"trade_date":"20261130","zone":"sh","sector":"煤炭","pct":-2.0},
 {"trade_date":"20261127","zone":"sh","sector":"煤炭","pct":-0.5},
 {"trade_date":"20261201","zone":"sz","sector":"券商","pct":3.0},   # 无前日 → 1 天不显示
]
ss = compute.sector_streaks(hist)
eq([(s["name"], s["days"]) for s in ss["up"]], [("银行", 2)], "sector up streak")
eq([(s["name"], s["days"]) for s in ss["down"]], [("煤炭", 3)], "sector down streak")
# 同名行业跨集团合并：两集团同日记录 → 一条；平均后转负 → 连涨中断
hist2 = [
    {"trade_date":"20261202","zone":"sh","sector":"电子","pct":1.0}, {"trade_date":"20261202","zone":"sz","sector":"电子","pct":3.0},
    {"trade_date":"20261201","zone":"sh","sector":"电子","pct":2.0}, {"trade_date":"20261201","zone":"sz","sector":"电子","pct":-1.0},
]
eq([(s["name"], s["days"], s["pct"]) for s in compute.sector_streaks(hist2)["up"]], [("电子", 2, 2.0)], "cross-zone merge")
hist3 = [{"trade_date":"20261202","zone":"sh","sector":"电子","pct":1.0}, {"trade_date":"20261202","zone":"sz","sector":"电子","pct":3.0},
          {"trade_date":"20261201","zone":"sh","sector":"电子","pct":1.0}, {"trade_date":"20261201","zone":"sz","sector":"电子","pct":-3.0}]
eq(compute.sector_streaks(hist3)["up"], [], "avg turns negative breaks streak")

# 资金光带：盘中近似净额 = 上涨成交额 − 下跌成交额（平盘不计）；精确/近似各自归一
fs = [
    {"code":"600001","pct":2.0,"amount":100},{"code":"600002","pct":10.0,"amount":300},
    {"code":"000001","pct":-1.0,"amount":300},{"code":"000002","pct":-3.0,"amount":150},
    {"code":"000003","pct":0.0,"amount":100},
]
f = compute.fund_flow(fs)
eq(f["net"], -50, "fund net"); eq(f["up_amount"], 400, "fund up"); eq(f["down_amount"], 450, "fund down")
eq(round(f["ratio"], 6), round(-50/850, 6), "fund ratio")
eq(round(compute.fund_view(-50, 850, "proxy")["intensity"], 6), round((50/850)/compute.FUND_PROXY_FULL, 6), "proxy intensity")
v = compute.fund_view(-556.59e8, 1899564690000.0, "tushare")        # 2026-12-01 真实值：主力净流出 557 亿
eq(round(v["ratio"], 4), -0.0293, "exact ratio")
assert compute.fund_view(1e12, 1e12, "proxy")["intensity"] == 1.0 and compute.fund_view(1, 0, "proxy")["intensity"] == 0.0
P = lambda h, m: compute.trading_progress(datetime(2026, 12, 2, h, m))
eq(P(9,30), 0.0, "progress 开盘"); eq(P(10,30), 0.25, "progress 10:30"); eq(P(12,30), 0.5, "progress 午休")
eq(P(14,0), 0.75, "progress 14:00"); eq(P(15,0), 1.0, "progress 收盘"); eq(P(20,0), 1.0, "progress 夜间")
eq(compute.reserve_ratio(1.8e12, 2.0e12), 0.2, "reserve 缩量10%")
eq(compute.reserve_ratio(2.3e12, 2.0e12), 0.0, "reserve 放量=0"); eq(compute.reserve_ratio(1.0e12, 2.0e12), 1.0, "reserve 封顶")
assert compute.reserve_ratio(None, 2e12) is None and compute.reserve_ratio(1e12, None) is None, "reserve 缺基线"

# 兵种：盘中驱逐舰（涨停池=红方 / 炸板池=绿方），只画已展示板块；行业以快照为准
shown = {("sh", "银行"), ("sh", "半导体"), ("cyb", "软件"), ("sz", "白酒")}
ind_of = {"600001": "银行", "600002": "银行", "300001": "软件", "000001": "白酒", "600009": "半导体"}
pool = [{"code": "600001", "name": "a", "lbc": 3, "zbc": 0, "industry": "银行"},
        {"code": "600002", "name": "b", "lbc": 1, "zbc": 2, "industry": "银行"},
        {"code": "300001", "name": "c", "lbc": 1, "zbc": 1, "industry": "IT"},        # 源行业名不同 → 用快照的"软件"
        {"code": "600009", "name": "d", "lbc": 1, "zbc": 0, "industry": "煤炭"},      # 快照有行业"半导体"（展示中）→ 画在半导体上
        {"code": "600010", "name": "g", "lbc": 1, "zbc": 0, "industry": "煤炭"},      # 快照无此股 → 用源行业"煤炭"；未展示 → 不画
        {"code": "920001", "name": "e", "lbc": 9, "zbc": 0, "industry": "银行"}]     # 北交所 → 忽略
zb = [{"code": "000001", "name": "f", "lbc": 0, "zbc": 3, "industry": "白酒"}]
d = compute.units_intraday(pool, zb, shown, ind_of)
eq([(x["zone"], x["sector"], x["faction"], x["count"], x["boards"], x["hard"]) for x in d],
   [("sh", "银行", "red", 2, 3, 1), ("cyb", "软件", "red", 1, 1, 0), ("sh", "半导体", "red", 1, 1, 1),
    ("sz", "白酒", "green", 1, 0, 0)], "destroyers")
eq(compute.units_intraday(pool, zb, set(), ind_of), [], "no shown sectors")
# 收盘：航母=超大单净额 top2（≥1 亿），歼击机=小单净额 top2（≥0.5 亿）；符号定阵营
flows = [{"code": "600001", "elg_net": 3e8, "lg_net": 0, "sm_net": -1e8},
         {"code": "600002", "elg_net": -1e8, "lg_net": 0, "sm_net": 4e7},
         {"code": "300001", "elg_net": 2e8, "sm_net": 6e8},
         {"code": "000001", "elg_net": 5e7, "sm_net": 2e8}]       # elg 不足 1 亿 → 无航母；小单 2 亿 → 机群
u = compute.units_from_flow(flows, shown, ind_of)
eq([(x["zone"], x["sector"], x["faction"]) for x in u["carriers"]],
   [("sh", "银行", "red"), ("cyb", "软件", "red")], "carriers")
eq([(x["zone"], x["sector"], x["faction"]) for x in u["fighters"]],
   [("cyb", "软件", "red"), ("sz", "白酒", "red"), ("sh", "银行", "green")], "fighters")   # 银行小单净 −0.6 亿（流出=绿方）
eq(u["carriers"][0]["net"], 2e8, "carrier net = 3e8 + (−1e8)")
# 自选异动：涨停 / 跌停 / 大幅震荡 / 放量 / 缩量
q = {"price": 11.0, "prev": 10.0, "high": 11.0, "low": 9.9, "amount": 5e8, "pct": 10.0, "name": "甲"}
eq(compute.watch_alerts(q, "600001", 1e8, 0.5), ["涨停", "大幅震荡", "放量"], "limit-up + amplitude + volume")   # 振幅 11%，预估 10 亿 ≥ 2×1 亿
q2 = {"price": 10.0, "prev": 10.0, "high": 10.6, "low": 9.4, "amount": 1e7, "pct": 0.0, "name": "甲"}
eq(compute.watch_alerts(q2, "600001", 1e8, 0.5), ["大幅震荡", "缩量"], "amplitude 12% + quiet")  # 预估 0.2 亿 ≤ 0.5×1 亿
eq(compute.watch_alerts({**q2, "high": 10.25, "low": 9.8, "amount": 4e7}, "600001", 1e8, 0.05), [], "开盘 24 分钟内不预估量")   # 振幅 4.5% 未达阈值
q3 = {"price": 10.9, "prev": 10.0, "high": 10.95, "low": 10.65, "amount": 0, "pct": 9.0, "name": "*ST乙"}   # 振幅 3% ≥ ST 阈值 2.5%
eq(compute.watch_alerts(q3, "600001", None, 1.0), ["涨停", "大幅震荡"], "ST 5% 阈值：9% 已封板")
q4 = {"price": 10.9, "prev": 10.0, "high": 10.9, "low": 10.85, "amount": 0, "pct": 9.0, "name": "丙"}
eq(compute.watch_alerts(q4, "300001", None, 1.0), [], "创业板 9% 既非涨停也未达振幅阈值")
eq(compute.watch_alerts({}, "600001", None, 1.0), [], "停牌无行情")
# M5：代码 → 东财 secid（6 开头/沪 → 1.，其余 → 0.）
eq(compute.secid_of("600900"), "1.600900", "沪市主板 secid")
eq(compute.secid_of("000001"), "0.000001", "深市主板 secid")
eq(compute.secid_of("300750"), "0.300750", "创业板 secid")
eq(compute.secid_of("688981"), "1.688981", "科创板 secid")
eq(compute.secid_of(""), "", "空代码")
print("ALL COMPUTE TESTS PASSED")
