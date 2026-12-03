# 金融星球 JRXQ (Ashares-pk)

> A 股"星球大战"风格实时监控工作台 —— 大盘 → 集团 → 板块 → 个股三级钻取

金融星球（JRXQ）是一个面向 A 股市场的可视化监控工作台：用 Phaser 3 的 Canvas 战场表现市场情绪与板块攻防，DOM 层承载详情钻取。数据来自东方财富、腾讯行情、新浪财经等公开接口，并用 Tushare 做收盘后的精确校正。

## ✨ 功能特性

- **主战场（Canvas / Phaser 3）**：大盘情绪星域 + 四大集团区（沪 / 深 / 创业 / 科创），板块按涨停强度排布，兵种（驱逐舰 / 航母 / 歼击机）动画表现资金动向
- **数据总览**：大盘概况、连板统计、板块连涨 / 连跌、自选监控
- **三级钻取**：集团 → 板块 → 个股，面包屑逐级返回
- **个股详情**：分时图、日 K、资金流（主力 / 超大单 / 大单 / 中单 / 小单）、关联新闻、加入 / 取消自选
- **资金光带**：盘中近似 + 收盘 Tushare 精确校正双口径
- **自选监视**：加自选 / 取消自选，实时刷新
- **跑马灯**：固定像素速度的资讯滚动，长内容不加速

## 🧱 技术栈

| 层 | 技术 |
|---|---|
| 前端 | Vite + 原生 JS + Phaser 3（Canvas 战场）+ 自绘 SVG 图表 |
| 后端 | Python 3 + FastAPI + sqlite3（本地缓存） |
| 数据源 | 东方财富 push2 / push2ex / push2his、腾讯行情、新浪财经、Tushare（校正层） |

## 🚀 运行

### 后端（127.0.0.1:8787）

```bash
cd server
python -m server serve
```

### 前端（localhost:5177，/api 代理到 8787）

```bash
cd app
npm install
npm run dev
```

### 单测

```bash
python scripts/test_compute.py
```

> Tushare token 通过环境变量 `TUSHARE_TOKEN` 或 `server/.env` 提供；未配置时校正层自动停用，其余数据源不受影响。

## 📁 目录结构

```
├── server/          # 后端（FastAPI + 数据源封装 + Tushare 校正层）
│   ├── api.py       # HTTP 路由
│   ├── compute.py   # 纯函数（板块分组、连板、资金口径等）
│   ├── service.py   # 业务聚合
│   └── providers/   # 东方财富 / 腾讯 / 新浪 / Tushare 数据源
├── app/             # 前端（Vite + Phaser 3）
│   ├── index.html
│   └── src/
│       ├── data/    # API client、金额归一化
│       ├── ui/      # 战场、overlay（钻取 / 自选 / 跑马灯）
│       └── styles.css
├── scripts/         # 单测
└── docs/            # 需求文档、数据层说明、UI 截图
```

## 📄 说明

- 数据仅供研究参考，不构成投资建议。
- 盘中部分指标（如全市场主力净流入）无公开实时接口，采用"盘中近似 + 收盘精确校正"双口径。
