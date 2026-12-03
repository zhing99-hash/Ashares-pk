# 金融星球 JRXQ — DESIGN.md

> 视觉方向由 ui-ux-pro-max BM25 引擎产出骨架（Real-Time/Ops 模式 · Dark · Variance 8 / Motion 9 / Density 8），按"黑色星空 + 星球大战游戏感"调性裁剪落地。

## Design Tokens

```css
:root {
  /* 空间底色（纯黑星空感） */
  --bg-space: #05070F;        /* 主背景 */
  --bg-deep: #0B1226;         /* 星云深空 */
  --panel-bg: rgba(9,14,28,0.78);   /* 半透面板（透出战场） */
  --panel-bg-solid: #0C1426;  /* 榜单实底面板 */
  --border: #1E2C4A;          /* 常规描边 */
  --border-bright: #2E4068;   /* 悬停描边 */

  /* 文字 */
  --text: #E8EEF9;            /* 主文字（暗底对比度 > 12:1） */
  --text-muted: #8CA0BE;      /* 次级 */
  --text-dim: #5E6F8C;        /* 弱化标注 */

  /* 三阵营 —— 语义锁定（涨红/跌绿 A 股惯例），色值可配置 */
  --red: #FF3B47;  --red-glow: rgba(255,59,71,.55);  --red-soft: #FF8A92;   /* 红方·琦牛（涨） */
  --green: #00E676; --green-glow: rgba(0,230,118,.5); --green-soft: #7DFFB9; /* 绿方·熊罴（跌） */
  --blue: #3E8BFF; --blue-glow: rgba(62,139,255,.5);                  /* 蓝方·雪鸽（中立） */

  --gold: #FFC94D;            /* 涨停/连板高亮 */
  --cyan: #58E6FF;            /* 科技点缀、交互色 */

  /* 字体 */
  --font-num: 'Orbitron','Consolas','Segoe UI',monospace;  /* 数字/代码 */
  --font-cn: 'Microsoft YaHei','Noto Sans SC','PingFang SC',sans-serif;
}
```

## 布局体系（1440×900 基准，Phaser RESIZE + DOM 覆盖层响应式）

```
┌ topbar 54px ── 品牌 / 四大指数 chips / 总成交额 / 演示标记 ──────────┐
├ csrc-marquee 26px ── 证监会公告跑马灯 ────────────────────────────────┤
│                                                                        │
│   战场空域（Phaser canvas，z=1）                                        │
│   红星球(0.11W,0.44H,r70)   蓝星球(0.5W,0.20H,r34)   绿星球(0.89W,0.44H,r70) │
│   资金光线：蓝→红 暖色贝塞尔流 / 绿→蓝 冷色贝塞尔流（粗细=净额，流速=强度）  │
│   兵种：航母84px / 驱逐舰48px 巡航+俯冲攻防 / 歼击机粒子群环绕            │
│                                                                        │
├ faction-ticker 24px（474px 高度线）── 红方快讯(左48%) / 绿方快讯(右48%) ──┤
├ battle-zones 178px ── 沪市 / 深市 / 创业板 / 科创板 四集团争斗区 ──────┤
│   区内板块三行制：中行=热度Top2（字号13+score*0.8，≤21px）上行次之下行冷门 │
├ bottombar 198px ── 涨幅榜 / 连板统计·板块连涨跌 / 跌幅榜 / 自选监控 ────┤
└ 免责声明 8px（合规底线）──────────────────────────────────────────────┘
```

## 动效规范

| 动效 | 触发 | 参数 |
|---|---|---|
| 星球光晕脉冲 | 常驻 | Sine.inOut 2.6s yoyo（弱/强两档） |
| 资金光线粒子流 | 常驻 | 沿贝塞尔 t 循环，正弦亮度 |
| 星空视差 | 常驻 | 3 层，速度×层号，闪烁正弦 |
| 舰船巡航 | 常驻 | 航母 16px/s / 驱逐舰 34px/s，waypoint 巡逻 |
| 攻防俯冲 | 每 5.2s | 航母优先，Quad.in 900ms dive→hold 350ms→回拉，联动 DOM 集团卡 shake+glow |
| 集团被攻击 | Phaser→DOM 事件 | 边框阵营色 + 26px glow + shake 0.5s×2 |
| 跑马灯 | 常驻 | 48s（公告）/ 36s（阵营快讯）线性循环 |

## 交互规则

- 全部可点击元素 `cursor: pointer`：集团卡 / 板块节点 / 榜单行 / 自选行 / 折叠按钮
- V1 钻取为占位 toast；V2 开放 集团→板块→个股 三级场景切换
- 悬停：面板 border-bright + 微上浮 2px（150~250ms 过渡）
- `prefers-reduced-motion`：跑马灯停走、闪烁/震动/巡航降级

## 交付前检查清单

- [x] 无 emoji 图标（全部 inline SVG / CSS 图形）
- [x] 所有可点击元素 cursor: pointer
- [x] 暗色文字对比度：主文字 #E8EEF9 on #05070F ≈ 15:1；muted #8CA0BE ≈ 7:1
- [x] prefers-reduced-motion 已处理
- [x] 响应式：1440 基准全布局；≤1024 隐藏指数条/快讯条，榜单 2×2 折行
- [x] 合规免责声明常驻底部

## 技术栈

- Phaser 3.90（WebGL 战场渲染）+ Vite 5
- DOM 覆盖层承载文本密集面板（榜单/公告/快讯/自选）
- 数据层预留：`src/data/mock.js` 结构与 Tushare 字段一一对应，后续直接换源
