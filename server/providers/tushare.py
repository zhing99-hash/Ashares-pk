"""Tushare 校正层（可选）。没有 token 时 available()=False，所有方法抛 TushareDisabled。

直接走 api.tushare.pro HTTP（无需 tushare/pandas 依赖）。Tushare 金额单位：amount 千元。
调用之间留 rate_sleep，避免触发免费账号的每分钟频次限制。
"""
from __future__ import annotations

import time

from .. import config
from ..net import SourceError, post_json


class TushareDisabled(SourceError):
    pass


def available() -> bool:
    return bool(config.TUSHARE_TOKEN)


def query(api_name: str, fields: str = "", *, timeout: float = 30.0, **params) -> list[dict]:
    if not available():
        raise TushareDisabled("TUSHARE_TOKEN 未配置")
    payload = {"api_name": api_name, "token": config.TUSHARE_TOKEN, "params": params, "fields": fields}
    time.sleep(0.35)                       # 免费账号频控：≤ 200 次/分钟，留足余量
    d = post_json("https://api.tushare.pro", payload, timeout=timeout)
    if d.get("code") != 0:
        raise SourceError(f"tushare {api_name}: {d.get('msg')} (code {d.get('code')})")
    data = d.get("data") or {}
    names = data.get("fields") or []
    return [dict(zip(names, row)) for row in (data.get("items") or [])]


# ---------- 基础数据 ----------

def trade_cal(start: str, end: str) -> list[str]:
    rows = query("trade_cal", "cal_date,is_open", exchange="SSE", start_date=start, end_date=end)
    return [r["cal_date"] for r in rows if int(r.get("is_open") or 0) == 1]


def index_daily(ts_code: str, trade_date: str) -> list[dict]:
    return query("index_daily", "ts_code,trade_date,close,pct_chg,amount", ts_code=ts_code, trade_date=trade_date)


def daily(trade_date: str) -> list[dict]:
    """全市场日线：ts_code, close, pct_chg, amount(千元)"""
    return query("daily", "ts_code,trade_date,close,pct_chg,amount", trade_date=trade_date)


def daily_basic(trade_date: str) -> list[dict]:
    return query("daily_basic", "ts_code,trade_date,close,turnover_rate,circ_mv", trade_date=trade_date)


def limit_list_d(trade_date: str, limit_type: str = "U") -> list[dict]:
    """涨停池：up_stat=连板数，num_times=炸板次数，industry=所属行业"""
    return query(
        "limit_list_d",
        "trade_date,ts_code,name,industry,close,pct_chg,amount,up_stat,num_times,first_time,last_time,limit_times",
        trade_date=trade_date, limit_type=limit_type,
    )


def stock_basic() -> list[dict]:
    rows = query("stock_basic", "ts_code,name,industry,market,list_status", list_status="L")
    return rows


# ---------- 资金光带 ----------

def moneyflow_mkt(trade_date: str) -> list[dict]:
    """大盘主力净流入（东财口径，沪+深），单位元。当日通常盘后更新；未发布返回空。"""
    return query("moneyflow_mkt_dc", "trade_date,net_amount", trade_date=trade_date)


def moneyflow(trade_date: str) -> list[dict]:
    """个股资金流（全市场约 5500 只，实测单次可全量返回，无需分页）。
    字段：buy/sell × sm/md/lg/elg 的 _amount，单位万元。"""
    return query("moneyflow",
                 "ts_code,buy_sm_amount,sell_sm_amount,buy_lg_amount,sell_lg_amount,"
                 "buy_elg_amount,sell_elg_amount,net_mf_amount", trade_date=trade_date)


def index_daily_range(ts_code: str, start_date: str, end_date: str) -> list[dict]:
    """指数日线区间（amount 千元），用于补近 5 日均量基线。"""
    return query("index_daily", "ts_code,trade_date,amount", ts_code=ts_code,
                 start_date=start_date, end_date=end_date)
