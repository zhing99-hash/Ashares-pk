"""
金融星球 JRXQ — 配置

数据目录默认在项目根 data/（可用环境变量 JRXQ_DATA_DIR 覆盖）。
Tushare token 读取顺序：环境变量 TUSHARE_TOKEN → server/.env 中的 TUSHARE_TOKEN。
没有 token 时 Tushare 校正层自动停用，其余数据源不受影响。
"""
from __future__ import annotations

import os
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parent
PROJECT_DIR = SERVER_DIR.parent
DATA_DIR = Path(os.environ.get("JRXQ_DATA_DIR", PROJECT_DIR / "data"))
DB_PATH = DATA_DIR / "jrxq.db"

API_HOST = "127.0.0.1"
API_PORT = int(os.environ.get("JRXQ_API_PORT", "8787"))


def _load_token() -> str:
    tok = os.environ.get("TUSHARE_TOKEN", "").strip()
    if tok:
        return tok
    env_file = SERVER_DIR / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("TUSHARE_TOKEN") and "=" in line:
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


TUSHARE_TOKEN = _load_token()

# 轮询间隔（秒）。快层=指数/自选报价；中层=榜单/涨停池/分时；慢层=全市场行业扫描；
# 新闻=证监会相关新闻。老板要求：读取数据统一 15 分钟一次（2026-12-01）。
# 想让某一层更快/更慢，只改这里一行即可，前端刷新间隔跟随快层的间隔。
INTERVALS = {
    "fast": 900,
    "mid": 900,
    "sweep": 900,
    "news": 900,
}
IDLE_MULTIPLIER = 4            # 非交易时段：fast/mid 间隔放大倍数（15 分钟 → 1 小时）
IDLE_SWEEP_INTERVAL = 3600    # 非交易时段：仅在今日无快照时补扫，否则每小时兜底一次

# 四大集团：指数代码（腾讯行情前缀格式）+ 成员代码前缀
ZONES = [
    {"id": "sh",  "name": "沪市",   "index": "sh000001", "prefixes": ("60",)},
    {"id": "sz",  "name": "深市",   "index": "sz399001", "prefixes": ("00",)},
    {"id": "cyb", "name": "创业板", "index": "sz399006", "prefixes": ("30",)},
    {"id": "kcb", "name": "科创板", "index": "sh000688", "prefixes": ("68",)},
]
ZONE_BY_ID = {z["id"]: z for z in ZONES}
TOTAL_INDEXES = ("sh000001", "sz399106")   # 全市场成交额 = 上证指数 + 深证综指
INDEX_NAMES = {
    "sh000001": "上证指数", "sz399001": "深证成指", "sz399006": "创业板指",
    "sh000688": "科创50", "sz399106": "深证综指",
}

# 每个集团最多展示多少个板块（按 涨停家数↓、涨幅↓ 排序），其余折算为"其他"
MAX_SECTORS_PER_ZONE = 12
# 板块结点最少要有的股票数（过滤只有一两只股票的小行业）
MIN_SECTOR_STOCKS = 3
# 北交所不纳入四大集团与榜单（30% 涨跌幅会扭曲排行）；Tushare 校正层同样跳过
INCLUDE_BJ = False

# 默认自选股（首次启动写入）
DEFAULT_WATCHLIST = [
    ("600522", "中天科技"),
    ("300124", "汇川技术"),
    ("600406", "国电南瑞"),
    ("601012", "隆基绿能"),
    ("002241", "歌尔股份"),
]

# 交易时段（本地时间，Asia/Shanghai）
TRADING_SESSIONS = ((9, 15), (15, 5))   # 09:15 ~ 15:05 算交易时段（含集合竞价与收盘后几分钟）
SWEEP_FIRST_DAY_AT = "15:06"           # 非交易时段首次启动：只在无今日快照时扫一次
