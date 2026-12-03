// ============================================================
// DOM 覆盖层（数据驱动）
// 顶栏：总成交额 + 对比上一交易日增长率 · 数据来源状态
// 中段：四层集团区（居中标题分隔，六边形板块结点多行）· 左琦牛/右熊罴 → 交易量光线
//        + M4 兵种层（驱逐舰/航母/歼击机沿阵营图标→板块结点驶入停驻）
// 底部：地球弧 + 自选监视条 + 阵营快讯（规则快讯 + 个股关联新闻）+ 分时成交柱 + 时间刻度
// 数据总览页：涨幅榜 / 换手率榜 / 跌幅榜 / 连板统计 / 自选监控
//
// 渲染策略：每次收到新快照 → 能原地更新的只改文字（不打断悬停/动画）；
// 结构变化（板块名单/涨跌方向）才重建树；数据页仅在激活且脏时重绘。
// ============================================================
import { apiCall, pollerRef, state as clientState } from '../data/client.js';
import { MOODS, MOOD_LABEL, NEBULA, STATE_GREEN, STATE_RED, TINT, tierIndex } from '../data/mood.js';

const $ = (sel) => document.querySelector(sel);
const chgCls = (v) => (v > 0 ? 'chg-up' : v < 0 ? 'chg-down' : 'chg-flat');
const fmtPct = (v) => (v == null ? '—' : (v > 0 ? '+' : '') + v.toFixed(2) + '%');
const fmtYi = (v) => (v == null ? '—' : v >= 10000 ? (v / 10000).toFixed(2) + '万亿' : Math.round(v).toLocaleString() + '亿');
// 金额（元）→ 人话：|v|≥1e8 用亿，≥1e4 用万，否则元。资金流（stock_flow）单位为元
const fmtYuan = (v) => (v == null ? '—' : Math.abs(v) >= 1e8 ? (v / 1e8).toFixed(2) + '亿' : Math.abs(v) >= 1e4 ? (v / 1e4).toFixed(1) + '万' : Math.round(v) + '元');
const hhmmss = (iso) => (iso ? String(iso).slice(11, 19) : '');
const hhmm = (iso) => (iso ? String(iso).slice(11, 16) : '');
// 新闻标题/媒体名来自外部数据源，写入 innerHTML 前必须转义
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

let vm = null;                       // 当前视图模型
let view = 'battle';                 // battle | data
let dataPageDirty = true;
let treeSig = null;      // null = 尚未渲染过（空列表也要渲染一次占位）
let lineSig = null;
let barsSig = null;
let tickerSig = null;
let marketSig = null;

/* ================= 顶栏 ================= */
function renderStatus() {
  const el = $('#data-status');
  if (!vm || !el) return;
  const live = vm.mode === 'live';
  el.classList.toggle('live', live);
  el.classList.toggle('mock', !live);
  const errs = vm.meta.errors || [];
  const errText = errs.length ? ` · ${errs.join('/')}源异常` : '';
  const mins = Math.round((vm.meta.pollSeconds || 900) / 60);
  el.querySelector('.ds-text').textContent = live
    ? `数据 ${hhmm(vm.meta.updatedAt)} · ${mins} 分钟刷新${errText}`
    : '演示数据 · 数据服务未连接';
  el.title = live
    ? `交易日 ${vm.meta.tradeDate} · 快层 ${hhmmss(vm.meta.updatedAt)} · 全市场扫描 ${vm.meta.sweepAt ? hhmm(vm.meta.sweepAt) : '进行中'} · Tushare 校正层${vm.meta.tushare ? '已接入' : '未配置'}`
    : '当前为演示数据：请先启动数据服务（python -m server serve）';
}

/* ================= M2 大盘映射（需求 3.2） =================
   上证涨跌幅 → 五档（死区迟滞见 data/mood.js）→ body[data-mood] 驱动 CSS：
   阵营图标大小/前后位移、辉光强度、呼吸节奏、牛角能量刃、熊方绿雾、画面基调光晕、背景星云 */
let moodIdx = 2;          // 当前档位（初始：中性对峙）
let moodPct = null;

function renderMood() {
  if (!vm) return;
  const pct = vm.market?.marketPct;
  if (pct == null || pct === moodPct) return;
  moodPct = pct;
  moodIdx = tierIndex(pct, moodIdx);
  const mood = MOODS[moodIdx];
  document.body.dataset.mood = mood;
  const [tr, tg] = TINT[mood];
  const tintRed = $('#tint-red'); const tintGreen = $('#tint-green');
  if (tintRed) tintRed.style.opacity = tr;
  if (tintGreen) tintGreen.style.opacity = tg;
  const redEl = $('#fi-red'); const greenEl = $('#fi-green');
  if (redEl) {
    redEl.querySelector('.fi-state').textContent = STATE_RED[moodIdx];
    redEl.title = `上证 ${fmtPct(pct)} · ${MOOD_LABEL[moodIdx]} · 红方${STATE_RED[moodIdx]}`;
  }
  if (greenEl) {
    greenEl.querySelector('.fi-state').textContent = STATE_GREEN[moodIdx];
    greenEl.title = `上证 ${fmtPct(pct)} · ${MOOD_LABEL[moodIdx]} · 绿方${STATE_GREEN[moodIdx]}`;
  }
  gameRef?.scene?.getScene('Starfield')?.setMood?.(mood, NEBULA[mood]);
}

function renderTopbar() {
  if (!vm) return;
  const m = vm.market;
  const sig = m ? `${m.totalYi}|${m.chg}` : 'none';
  if (sig !== marketSig) {
    marketSig = sig;
    const sub = !m ? '行情接入中'
      : m.prevYi == null ? '上一交易日基线积累中（首个交易日）'
      : `上一交易日 ${fmtYi(m.prevYi)}`;
    const big = m && m.totalYi >= 10000;
    $('#total-amount').innerHTML = `
      <div class="ta-label">总成交额 · 对比上一交易日</div>
      <div class="ta-main">
        <span class="ta-val">${m ? (big ? (m.totalYi / 10000).toFixed(2) : Math.round(m.totalYi).toLocaleString()) + `<small>${big ? '万亿' : '亿'}</small>` : '—'}</span>
        <span class="ta-pct ${m && m.chg != null ? chgCls(m.chg) : 'chg-flat'}">${m && m.chg != null ? fmtPct(m.chg) : ''}</span>
      </div>
      <div class="ta-sub">${sub}</div>`;
  }
  renderStatus();
}

/* ================= 中段：四层集团区 ================= */
const HEX_MIN_H = 36;     // 六边形最低高度（放得下名称 + 涨跌幅两行）
function hexMaxH() {
  // 每层可用高度 = 中段高度 ÷ 4 层 − 标题行(约 22px) − 层间距；矮屏时六边形被压扁而不是溢出
  const region = $('#tree-region');
  const h = region ? region.getBoundingClientRect().height : 480;
  return Math.max(HEX_MIN_H, h / 4 - 28);
}

function hexNode(zone, s, maxAmt, maxH) {
  // 高度 = 34 + 30 × sqrt(本集团内成交额占比)；再保证文字放得下（宽度 ≥ 字宽 × 字数 + 内边距）
  const rel = maxAmt > 0 ? Math.sqrt(Math.min(s.amount / maxAmt, 1)) : 0.4;
  const fontSize = 10 + Math.min(s.score, 8) * 0.6;
  const needW = fontSize * s.name.length * 1.1 + 18;
  let h = 34 + 30 * rel;
  let w = h / 0.8;
  if (w < needW) { w = needW; h = w * 0.8; }
  if (h > maxH) { h = maxH; w = Math.max(h / 0.8, needW); }   // 不超过本层可用空间；宽度按文字所需保留
  const cls = ['hex', s.pct >= 0 ? 'hex-up' : 'hex-down', s.score >= 3 ? 'hex-hot' : ''].join(' ');
  return `
    <div class="${cls}" data-node="${zone.id}|${s.name}" style="width:${w.toFixed(0)}px;height:${h.toFixed(0)}px">
      <span class="hex-name" style="font-size:${fontSize.toFixed(1)}px">${s.name}</span>
      <span class="hex-pct">${fmtPct(s.pct)}</span>
    </div>`;
}

function treeSignature() {
  const region = $('#tree-region');
  const size = region ? Math.round(region.getBoundingClientRect().height) : 0;
  return `${size}#` + vm.zones.map((z) => `${z.id}:${z.sectors.map((s) => `${s.name}${s.pct >= 0 ? 'u' : 'd'}`).join(',')}`).join('|');
}
function lineSignature() {
  return vm.zones.map((z) => z.sectors.map((s) => Math.round((s.amount || 0) / 50)).join(',')).join('|');
}

/* 热度居中 + 红左绿右（需求 3.1 左右分区 / 4.1 热度居中）
   两侧都有板块时：上涨（红方）从左侧压向中线、下跌（绿方）从右侧压向中线，各自越热越靠近中线——中线即"战线"；
   只有一侧时：按热度从中线向两侧交替铺开（最热居中）。
   两侧宽度按板块数分配，避免一侧换行挤压另一侧。返回 [{cls, style, sectors}] 按左→右排列 */
function layoutSides(sectors) {
  const ups = sectors.filter((s) => (s.pct ?? 0) >= 0);       // 已按热度降序
  const downs = sectors.filter((s) => (s.pct ?? 0) < 0);
  if (!ups.length || !downs.length) {
    const side = ups.length ? ups : downs;
    const out = [];
    side.forEach((s, i) => (i !== 0 && i % 2 === 0 ? out.unshift(s) : out.push(s)));   // h2 h0 h1 h3
    return [{ cls: 'ln-one', style: '', sectors: out }];
  }
  return [
    { cls: 'ln-left', style: `flex-grow:${ups.length}`, sectors: [...ups].reverse() },   // 越热越靠右（中线）
    { cls: 'ln-right', style: `flex-grow:${downs.length}`, sectors: downs },             // 越热越靠左（中线）
  ];
}

function buildTree() {
  $('#tree-layers').innerHTML = vm.zones.map((z) => {
    const maxAmt = Math.max(0, ...z.sectors.map((s) => s.amount || 0));
    const nodes = layoutSides(z.sectors).map((side) =>
      `<div class="ln-side ${side.cls}" style="${side.style}">${side.sectors.map((s) => hexNode(z, s, maxAmt, hexMaxH())).join('')}</div>`).join('');
    const tint = (z.pct ?? 0) >= 0 ? 'rgba(255,59,71,0.05)' : 'rgba(0,230,118,0.045)';
    return `
      <div class="tree-layer" data-layer="${z.id}" style="--layer-tint:${tint}">
        <div class="layer-title" data-hub="${z.id}">
          <span class="lt-line"></span>
          <span class="lt-main">
            <span class="lt-name">${z.name}</span>
            <span class="lt-idx" data-f="idx"></span>
            <span class="lt-pct" data-f="pct"></span>
            <span class="lt-ratio" data-f="ratio"><i class="lr-up"></i><i class="lr-down"></i></span>
            <span class="lt-meta" data-f="meta"></span>
          </span>
          <span class="lt-line rt"></span>
        </div>
        <div class="layer-nodes">${nodes}</div>
      </div>`;
  }).join('');
  treeSig = treeSignature();
  updateTreeTexts();
  requestAnimationFrame(() => requestAnimationFrame(drawFlowLines));
}

function updateTreeTexts() {
  for (const z of vm.zones) {
    const layer = document.querySelector(`.tree-layer[data-layer="${z.id}"]`);
    if (!layer) continue;
    const idx = layer.querySelector('[data-f="idx"]');
    const pct = layer.querySelector('[data-f="pct"]');
    const meta = layer.querySelector('[data-f="meta"]');
    const cls = chgCls(z.pct);
    idx.textContent = z.idx != null ? z.idx.toFixed(2) : '—';
    pct.textContent = fmtPct(z.pct);
    idx.className = `lt-idx ${cls}`; pct.className = `lt-pct ${cls}`;
    layer.style.setProperty('--layer-tint', (z.pct ?? 0) >= 0 ? 'rgba(255,59,71,0.05)' : 'rgba(0,230,118,0.045)');
    // 涨/跌家数比例条（需求 4.2）：红 = 上涨占比，绿 = 下跌占比
    const ratio = layer.querySelector('[data-f="ratio"]');
    const total = (z.up || 0) + (z.down || 0);
    ratio.style.visibility = total ? 'visible' : 'hidden';
    ratio.querySelector('.lr-up').style.width = total ? `${((z.up / total) * 100).toFixed(1)}%` : '50%';
    ratio.title = `上涨 ${z.up ?? 0} 家 / 下跌 ${z.down ?? 0} 家（平 ${z.flat ?? 0} 家）`;
    meta.textContent = `成交 ${fmtYuan(z.amount)} · 换手 ${z.turnover != null ? z.turnover.toFixed(2) : '—'}% · 涨停 ${z.limitN} 家`
      + (z.up != null && (z.up || z.down) ? ` · 涨/跌 ${z.up}/${z.down}` : '')
      + (z.others ? ` · 另 ${z.others} 个行业未展示` : '');
    for (const s of z.sectors) {
      const el = layer.querySelector(`.hex[data-node="${z.id}|${s.name}"] .hex-pct`);
      if (el) el.textContent = fmtPct(s.pct);
    }
  }
}

/* 交易量光线：两侧阵营图标 → 全部板块结点
   主导侧（上涨=红方 / 下跌=绿方）亮线 + 流动光点；对手侧弱连线。线宽/流速 = 相对成交额 */
function drawFlowLines() {
  const svg = $('#tree-links');
  const region = $('#tree-region');
  if (!svg || !region || !vm) return;
  const rb = region.getBoundingClientRect();
  svg.setAttribute('viewBox', `0 0 ${rb.width} ${rb.height}`);
  const center = (el) => {
    const b = el.getBoundingClientRect();
    return { x: b.left + b.width / 2 - rb.left, y: b.top + b.height / 2 - rb.top };
  };
  const redIcon = region.querySelector('.fi-red svg');
  const greenIcon = region.querySelector('.fi-green svg');
  if (!redIcon || !greenIcon) return;
  const red = center(redIcon);
  const green = center(greenIcon);
  const bez = (a, b) => {
    const dx = (b.x - a.x) * 0.45;
    const f = (n) => n.toFixed(1);
    return `M ${f(a.x)},${f(a.y)} C ${f(a.x + dx)},${f(a.y)} ${f(b.x - dx)},${f(b.y)} ${f(b.x)},${f(b.y)}`;
  };
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const maxAmt = Math.max(1, ...vm.zones.flatMap((z) => z.sectors.map((s) => s.amount || 0)));
  let out = '';
  let i = 0;
  for (const z of vm.zones) {
    for (const s of z.sectors) {
      const el = region.querySelector(`.hex[data-node="${z.id}|${s.name}"]`);
      if (!el) continue;
      const p = center(el);
      const up = (s.pct ?? 0) >= 0;
      const main = up ? red : green;
      const rival = up ? green : red;
      const k = Math.min((s.amount || 0) / maxAmt, 1);
      const dur = (3.6 - k * 2.0).toFixed(2);
      const dMain = bez(main, p);
      const dRival = bez(rival, p);
      const mainCls = up ? 'lk-up' : 'lk-down';
      const rivalCls = up ? 'lk-down' : 'lk-up';
      out += `<path class="flow-line ${mainCls}" d="${dMain}" style="stroke-width:${(1 + k * 2).toFixed(2)};animation-duration:${dur}s"/>`;
      out += `<path class="flow-line ${rivalCls} secondary" d="${dRival}"/>`;
      if (!reduced) {
        const hold = (i % 6) * 0.07;
        out += `<circle r="2.4" class="lk-dot ${mainCls}">
          <animateMotion dur="${dur}s" repeatCount="indefinite" calcMode="linear"
            keyPoints="0;0;1" keyTimes="0;${hold.toFixed(2)};1" path="${dMain}"/></circle>`;
      }
      i++;
    }
  }
  svg.innerHTML = out;
  lineSig = lineSignature();
  drawUnits();
}

/* ================= M4 兵种层（需求 5）=================
   驱逐舰 = 涨停板进攻方（红方驶入）/ 炸板池拦截（绿方驶入），盘中实时
   航母 = 板块超大单净额，歼击机 = 小单净额（收盘后由 Tushare 资金流校正出现；净流入=红方，净流出=绿方）
   轨迹：阵营图标中心 → 板块结点上方停驻（末端水平进入，舰体保持水平）；航母与驱逐舰同板块 = 强攻光环 */
const UNIT_SHAPES = {
  destroyer: { w: 24, h: 10, body: '<path class="u-hull" d="M2,5 L9,2.2 L18,2.2 L22,5 L18,7.8 L9,7.8 Z"/><path class="u-fin" d="M10.5,2.2 L12.5,0 L14.5,2.2 Z"/><path class="u-flame" d="M2,5 L-3.5,3.6 L-1.5,5 L-3.5,6.4 Z"/>' },
  carrier: { w: 48, h: 18, body: '<path class="u-hull" d="M3,9.5 L11,4.5 L36,4.5 L45,9.5 L36,14.5 L11,14.5 Z"/><path class="u-deck" d="M11,7.5 L36,7.5"/><path class="u-island" d="M21,4.5 L21,0.5 L27.5,0.5 L27.5,4.5 Z"/><path class="u-flame" d="M3,9.5 L-4,7.6 L-2,9.5 L-4,11.4 Z"/>' },
  fighter: { w: 10, h: 9, body: '<path class="u-hull" d="M9.5,4.5 L0.5,0.5 L3,4.5 L0.5,8.5 Z"/>' },
};
const FIGHTERS_PER_SWARM = 7;
let unitsSig = null;

function unitsSignature(rb) {
  return `${treeSig}#${Math.round(rb.width)}x${Math.round(rb.height)}#` + JSON.stringify(vm.units || null);
}

function unitsAt(zone, sector) {
  const u = vm.units || {};
  return [
    ...(u.carriers || []).filter((x) => x.zone === zone && x.sector === sector).map((x) => ({ ...x, kind: 'carrier' })),
    ...(u.destroyers || []).filter((x) => x.zone === zone && x.sector === sector).map((x) => ({ ...x, kind: 'destroyer' })),
    ...(u.fighters || []).filter((x) => x.zone === zone && x.sector === sector).map((x) => ({ ...x, kind: 'fighter' })),
  ];
}

function drawUnits() {
  const svg = $('#tree-units');
  const region = $('#tree-region');
  if (!svg || !region || !vm) return;
  const rb = region.getBoundingClientRect();
  const sig = unitsSignature(rb);
  if (sig === unitsSig) return;
  unitsSig = sig;
  const u = vm.units || {};
  const items = [
    ...(u.carriers || []).map((x) => ({ ...x, kind: 'carrier' })),
    ...(u.destroyers || []).map((x) => ({ ...x, kind: 'destroyer' })),
    ...(u.fighters || []).map((x) => ({ ...x, kind: 'fighter' })),
  ];
  const redIcon = region.querySelector('.fi-red svg');
  const greenIcon = region.querySelector('.fi-green svg');
  if (!redIcon || !greenIcon || !items.length) { svg.innerHTML = ''; return; }
  const src = {};
  for (const [k, el] of [['red', redIcon], ['green', greenIcon]]) {
    const b = el.getBoundingClientRect();
    src[k] = { x: b.left + b.width / 2 - rb.left, y: b.top + b.height / 2 - rb.top };
  }
  const f = (n) => n.toFixed(1);
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const sieged = new Set();
  let out = '';
  let i = 0;
  for (const x of items) {
    const el = region.querySelector(`.hex[data-node="${x.zone}|${x.sector}"]`);
    if (!el) continue;
    const b = el.getBoundingClientRect();
    const shape = UNIT_SHAPES[x.kind];
    const py = b.top - rb.top - shape.h / 2 - 2;                  // 停驻在结点正上方
    const from = src[x.faction];
    const dir = from.x < b.left + b.width / 2 - rb.left ? 1 : -1;
    // 绿方舰体朝左（镜像回自身位置）
    const flip = x.faction === 'green' ? ` style="transform:translateX(${shape.w}px) scaleX(-1)"` : '';
    const delay = (i % 6) * 0.22;
    const arrive = (dx, dy, k) => {
      const px = b.left + b.width / 2 - rb.left + dx;
      const y = py + dy;
      // 末端控制点与终点同高 → 末端切线水平，舰体水平驶入
      const d = `M ${f(from.x)},${f(from.y)} C ${f(from.x + (px - from.x) * 0.5)},${f(from.y)} ${f(px - dir * 90)},${f(y)} ${f(px)},${f(y)}`;
      const begin = (delay + k * 0.18).toFixed(2);
      return `<g class="unit ${x.kind} fac-${x.faction}${x.boards >= 3 || x.hard >= 2 ? ' elite' : ''}" opacity="0">
        <animateMotion dur="${reduced ? 0.01 : x.kind === 'carrier' ? 4.2 : 3.2}s" begin="${begin}s" fill="freeze" path="${d}"/>
        <set attributeName="opacity" to="1" begin="${begin}s" fill="freeze"/>
        <g class="unit-body" transform="translate(${-shape.w / 2},${-shape.h / 2})"><g${flip}>${shape.body}</g></g>
      </g>`;
    };
    if (x.kind === 'fighter') {
      // 机群：7 架小机散开停驻在结点上方，错峰起飞
      for (let k = 0; k < FIGHTERS_PER_SWARM; k++) {
        const spread = (k - (FIGHTERS_PER_SWARM - 1) / 2) * 13;
        const dy = (k % 2 ? 4 : 0) + (k % 3 === 0 ? -4 : 0);
        out += arrive(spread, dy, k);
      }
    } else {
      out += arrive(0, 0, 0);
      if (x.kind === 'destroyer') {
        if ((u.carriers || []).some((c) => c.zone === x.zone && c.sector === x.sector)) sieged.add(el.dataset.node);
        const elite = x.boards >= 3 || x.hard >= 2;
        if (x.count > 1) {
          out += `<text class="unit-label ${elite ? 'elite' : ''}" x="${f(b.left + b.width / 2 - rb.left + shape.w / 2 + 2)}" y="${f(py + 3)}">×${x.count}</text>`;
        }
      } else {
        const amt = Math.abs(x.net) >= 10000 ? (Math.abs(x.net) / 10000).toFixed(1) + '万亿' : Math.abs(x.net).toFixed(0) + '亿';
        out += `<text class="unit-label carrier ${x.faction}" x="${f(b.left + b.width / 2 - rb.left + shape.w / 2 + 3)}" y="${f(py + 3)}">${x.net > 0 ? '+' : '−'}${amt}</text>`;
      }
    }
    i++;
  }
  svg.innerHTML = out;
  // 强攻：航母与驱逐舰同板块 → 金色光环
  for (const el of region.querySelectorAll('.hex')) el.classList.toggle('hex-siege', sieged.has(el.dataset.node));
}

function renderTree() {
  if (!vm) return;
  if (treeSignature() !== treeSig) buildTree();
  else {
    updateTreeTexts();
    if (lineSignature() !== lineSig) requestAnimationFrame(drawFlowLines);
  }
}

/* 悬浮信息卡（事件委托） */
function bindTooltip() {
  const tip = document.createElement('div');
  tip.id = 'tooltip';
  document.body.appendChild(tip);
  const region = $('#tree-region');
  region.addEventListener('mousemove', (e) => {
    const hit = e.target.closest('.hex, .layer-title');
    if (!hit || !vm) { tip.classList.remove('show'); return; }
    let html = '';
    if (hit.classList.contains('hex')) {
      const [m, name] = (hit.dataset.node || '').split('|');
      const z = vm.zones.find((zz) => zz.id === m);
      const s = z?.sectors.find((ss) => ss.name === name);
      if (s) {
        const leaders = (s.leaders || []).slice(0, 3).map((l) => `${l.name} ${fmtPct(l.pct)}`).join(' · ');
        const units = unitsAt(z.id, s.name).map((x) => {
          if (x.kind === 'destroyer') return `<span class="tt-dd">驱逐舰</span> ${x.faction === 'red' ? `涨停进攻 ${x.count} 家${x.boards >= 2 ? ` · 最高 ${x.boards} 板` : ''}` : `炸板拦截 ${x.count} 家`}`;
          if (x.kind === 'carrier') return `<span class="tt-cv">航母</span> 超大单净${x.net > 0 ? '流入' : '流出'} <b>${fmtYi(Math.abs(x.net))}</b>`;
          return `<span class="tt-ft">歼击机</span> 小单净${x.net > 0 ? '流入' : '流出'} <b>${fmtYi(Math.abs(x.net))}</b>`;
        }).join('<br>');
        html = `
          <div class="tt-name">${esc(s.name)} <span class="tt-dim">· ${esc(z.name)}</span></div>
          涨跌幅 <b class="${chgCls(s.pct)}">${fmtPct(s.pct)}</b><br>
          成交额 <b>${fmtYuan(s.amount)}</b> · 涨停 <b style="color:var(--gold)">${s.limitN} 家</b>${s.n ? ` · 成分 ${s.n} 只` : ''}<br>
          ${leaders ? `<span class="tt-dim">领涨：${esc(leaders)}</span><br>` : ''}
          ${units ? `${units}<br>` : ''}
          <span class="tt-dim">点击进入板块详情（V2）</span>`;
      }
    } else {
      const z = vm.zones.find((zz) => zz.id === hit.dataset.hub);
      if (z) {
        html = `
          <div class="tt-name">${z.name}集团区 <span class="tt-dim">· 点击钻取</span></div>
          指数 <b class="${chgCls(z.pct)}">${z.idx != null ? z.idx.toFixed(2) : '—'}（${fmtPct(z.pct)}）</b><br>
          成交 <b>${fmtYuan(z.amount)}</b> · 换手 <b>${z.turnover != null ? z.turnover.toFixed(2) + '%' : '—'}</b> · 涨停 <b style="color:var(--gold)">${z.limitN} 家</b>`;
      }
    }
    if (!html) { tip.classList.remove('show'); return; }
    tip.innerHTML = html;
    tip.classList.add('show');
    const pad = 16;
    let x = e.clientX + pad, y = e.clientY + pad;
    if (x + tip.offsetWidth > innerWidth - 8) x = e.clientX - tip.offsetWidth - pad;
    if (y + tip.offsetHeight > innerHeight - 8) y = e.clientY - tip.offsetHeight - pad;
    tip.style.left = x + 'px';
    tip.style.top = y + 'px';
  });
  region.addEventListener('mouseleave', () => tip.classList.remove('show'));
}

/* ================= 底部：阵营快讯 / 地球弧 / 分时图 ================= */
/* 阵营快讯 = 规则快讯（服务端按客观数据生成）+ 个股关联新闻（需求 6：标题含该股且当日上涨→红方条，下跌→绿方条，标注媒体来源） */
function renderTickers() {
  const sig = JSON.stringify([vm.redNews, vm.greenNews, vm.redHeadlines, vm.greenHeadlines, vm.mode]);
  if (sig === tickerSig) return;
  tickerSig = sig;
  const headline = (n) => `<a class="ft-item ft-link" href="${esc(n.url)}" target="_blank" rel="noopener" title="${esc(n.text)}"><b class="ft-stock ${chgCls(n.pct)}">${esc(n.stock)} ${fmtPct(n.pct)}</b>${esc(n.text)}${n.media && vm.mode === 'live' ? `<span class="ft-media">${esc(n.media)}</span>` : ''}</a>`;
  const mk = (rules, heads) => {
    const items = [...rules.map((t) => `<span class="ft-item">${esc(t)}</span>`), ...heads.map(headline)];
    if (!items.length) items.push('<span class="ft-item">板块扫描进行中</span>');
    const inner = items.join('');
    return `<div class="ft-track"><div class="ft-inner">${inner}${inner}</div></div>`;
  };
  $('#ticker-red').innerHTML = `<span class="ft-tag">红方快讯</span>${mk(vm.redNews, vm.redHeadlines)}`;
  $('#ticker-green').innerHTML = `<span class="ft-tag">绿方快讯</span>${mk(vm.greenNews, vm.greenHeadlines)}`;
  setMarqueeSpeed($('#ticker-red .ft-inner'));
  setMarqueeSpeed($('#ticker-green .ft-inner'));
}

function renderCityLights() {
  const el = $('#city-lights');
  if (el.childElementCount) return;
  const clusters = [
    [12, 244], [16, 258], [21, 252], [25, 266], [29, 260],
    [64, 240], [68, 254], [72, 248], [76, 262], [81, 256], [85, 268],
    [38, 270], [47, 276], [55, 272], [92, 280],
  ];
  el.innerHTML = clusters.map(([x, y], i) =>
    `<span class="city-dot" style="left:${x}%;top:${y}px;animation-delay:${(i * 0.4).toFixed(1)}s"></span>`).join('');
}

function renderTradeChart() {
  const bars = vm.intraday || [];
  const sig = bars.map((b) => `${b.time}:${Math.round(b.vol)}:${b.up ? 1 : 0}`).join(',');
  if (sig === barsSig) return;
  barsSig = sig;
  $('#tc-note').textContent = '上证指数 5分钟成交额 · 红=收涨 / 绿=收跌 · 仅供监控参考不构成投资建议';
  if (!bars.length) { $('#tc-bars').innerHTML = '<span class="tc-empty">分时数据接入中</span>'; return; }
  const maxVol = Math.max(...bars.map((b) => b.vol), 1);
  // 固定 48 个 5 分钟槽位（09:35..11:30 → 0..23，13:05..15:00 → 24..47），柱按真实时刻落位，
  // 未到的槽位留空，避免"柱被等分拉满整行、未来时间也像有数据"的错觉（曾把 13:20 顶到 15:00 位置）。
  const slotOf = (t) => (t <= 690 ? (t - 575) / 5 : 24 + (t - 785) / 5);
  const bySlot = new Map();
  for (const b of bars) {
    const i = slotOf(b.time);
    if (Number.isInteger(i) && i >= 0 && i < 48) bySlot.set(i, b);
  }
  let lastSlot = -1;
  let cells = '';
  for (let i = 0; i < 48; i++) {
    const b = bySlot.get(i);
    if (!b) { cells += '<span class="tc-slot"></span>'; continue; }
    lastSlot = i;
    const h = Math.max(4, (b.vol / maxVol) * 100);
    const t = `${String(Math.floor(b.time / 60)).padStart(2, '0')}:${String(b.time % 60).padStart(2, '0')}`;
    cells += `<span class="tc-slot"><span class="tc-bar ${b.up ? 'b-up' : 'b-down'}" style="height:${h}%" title="${t} · 成交 ${b.vol} 亿 · ${b.up ? '收涨' : '收跌'}"></span></span>`;
  }
  const nowPct = lastSlot >= 0 ? ((lastSlot + 1) / 48) * 100 : 0;
  $('#tc-bars').innerHTML = cells + `<span class="tc-now" style="left:${nowPct}%"></span>`;
  // 轴标签按槽位空间定位（11:30 与 13:00 相邻，午休压缩为零宽，同东财分时惯例）
  const axLabels = [
    { t: 9 * 60 + 30, l: '09:30' }, { t: 10 * 60, l: '10:00' }, { t: 10 * 60 + 30, l: '10:30' },
    { t: 11 * 60, l: '11:00' }, { t: 11 * 60 + 30, l: '11:30' }, { t: 13 * 60, l: '13:00' },
    { t: 13 * 60 + 30, l: '13:30' }, { t: 14 * 60, l: '14:00' }, { t: 14 * 60 + 30, l: '14:30' },
    { t: 15 * 60, l: '15:00' },
  ];
  const slotOfLabel = (t) => (t <= 690 ? (t - 570) / 5 : 24 + (t - 780) / 5);
  $('#time-axis').innerHTML = axLabels.map(({ t, l }) => {
    const pct = (slotOfLabel(t) / 48) * 100;
    // 11:30 与 13:00 在同一槽位（午休零宽）：一个右对齐、一个左对齐，并排跨在分界上
    let xf = 'translateX(-50%)';
    if (t === 9 * 60 + 30 || t === 13 * 60) xf = 'none';
    else if (t === 15 * 60 || t === 11 * 60 + 30) xf = 'translateX(-100%)';
    return `<span style="left:${pct}%;${xf === 'none' ? '' : `transform:${xf};`}">${l}</span>`;
  }).join('');
}

/* 资讯跑马灯：按内容宽度锁定固定像素速度（px/s），内容越长时长越长，保证人眼可读 */
function setMarqueeSpeed(el, pxPerSec = 45) {
  if (!el) return;
  const w = el.scrollWidth;
  if (!w) return;
  const d = (w / pxPerSec).toFixed(1) + 's';
  if (el.style.animationDuration !== d) el.style.animationDuration = d;
}

let csrcSig = null;
function renderCsrc() {
  const sig = vm.csrcNews.map((n) => n.url || n.text).join('|');
  if (sig === csrcSig) return;
  csrcSig = sig;
  const items = vm.csrcNews.map((n) => {
    const inner = `<span class="m-time">${n.time}</span>${n.hot ? '<span class="m-hot">[重点] </span>' : ''}${n.media && vm.mode === 'live' ? `<span class="m-media">${n.media}</span>` : ''}${n.text}`;
    return n.url
      ? `<a class="marquee-item" href="${n.url}" target="_blank" rel="noopener">${inner}</a>`
      : `<span class="marquee-item">${inner}</span>`;
  }).join('');
  $('#csrc-track').innerHTML = `<div class="marquee-inner">${items}${items}</div>`;
  setMarqueeSpeed($('#csrc-track .marquee-inner'));
}

/* ================= 蓝方雪鸽中转站 + 资金光带（需求 3.1） =================
   净额 > 0 → 蓝→红 暖色光带（资金流入涨方）；< 0 → 绿→蓝 冷色光带（资金从跌方撤出观望）
   粗细 = 强度（服务端按净额占比归一），流速 = 强度；只有一条光带处于活跃状态
   观望储备刻度条 = 今日预估成交额较近 5 日均量的缩量比例（盘中按交易进度折算预估） */
const FUND_SEGS = 12;
let fundSig = null;

function fundStateText(f) {
  if (!f) return { cls: '', html: '资金数据接入中' };
  const amt = Math.abs(f.net) >= 10000 ? (Math.abs(f.net) / 10000).toFixed(2) + '万亿' : Math.abs(f.net).toFixed(0) + '亿';
  const stale = f.asOf && vm.meta.tradeDate && f.asOf !== vm.meta.tradeDate
    ? `<small>数据 ${f.asOf.slice(4, 6)}-${f.asOf.slice(6)}</small>` : '';
  if (f.source === 'tushare') {
    const sign = f.net > 0 ? '+' : f.net < 0 ? '−' : '';
    return { cls: f.net > 0 ? 'pos' : f.net < 0 ? 'neg' : '', html: `主力净流入 ${sign}${amt} · 收盘精确${stale}` };
  }
  if (Math.abs(f.ratio || 0) < 0.005) return { cls: '', html: `多空资金均衡 · 盘中近似${stale}` };
  return f.net > 0
    ? { cls: 'pos', html: `涨方成交额多 ${amt} · 盘中近似${stale}` }
    : { cls: 'neg', html: `跌方成交额多 ${amt} · 盘中近似${stale}` };
}

function renderFund() {
  const f = vm.fund || null;
  const sig = JSON.stringify(f) + '#' + vm.mode + '#' + (vm.meta.tradeDate || '');
  if (sig === fundSig) return;
  fundSig = sig;
  const net = f ? (f.net || 0) : 0;
  const inten = Math.min(f?.intensity || 0, 1);
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  for (const side of ['red', 'green']) {
    const on = (side === 'red' && net > 0) || (side === 'green' && net < 0);
    const k = on ? inten : 0;
    const flow = $(`#fb-${side}-flow`); const glow = $(`#fb-${side}-glow`); const spark = $(`#fb-${side}-spark`);
    if (flow) {
      flow.style.strokeWidth = (2.5 + 8 * k).toFixed(1);
      flow.style.opacity = on ? (0.5 + 0.4 * inten).toFixed(2) : '0.07';
    }
    if (spark) {
      spark.style.strokeWidth = (1.5 + 2.5 * k).toFixed(1);
      spark.style.opacity = on ? (0.45 + 0.55 * inten).toFixed(2) : '0.1';
      spark.style.setProperty('--fb-dur', `${(9 - 7 * k).toFixed(1)}s`);
    }
    if (glow) {
      glow.style.strokeWidth = (8 + 20 * k).toFixed(1);
      glow.style.opacity = on ? (0.3 + 0.45 * inten).toFixed(2) : '0';
    }
    const dur = `${(9 - 7 * k).toFixed(1)}s`;
    document.querySelectorAll(`.fb-dot.fb-${side}`).forEach((dot) => {
      dot.style.opacity = on && !reduced ? '0.95' : '0';
      dot.querySelector('animateMotion')?.setAttribute('dur', dur);
    });
  }
  // 观望储备刻度条
  const reserve = f && f.reserve != null ? Math.max(0, Math.min(f.reserve, 1)) : null;
  const segs = document.querySelectorAll('#bs-segs .bs-seg');
  const lit = reserve == null ? 0 : Math.round(reserve * FUND_SEGS);
  segs.forEach((el, i) => el.classList.toggle('on', i < lit));
  const gauge = $('#bs-gauge'); const val = $('#bs-gauge-val');
  if (val) val.textContent = reserve == null ? '—' : `${Math.round(reserve * 100)}%`;
  if (gauge) {
    gauge.title = reserve == null
      ? (f && f.avgDays < 2 ? '观望储备需要近 5 日均量基线（校正层每天收盘后自动补齐）' : '开盘 24 分钟后按预估成交额估算')
      : `今日预估成交额 ${fmtYi(f.projected)} vs 近 ${f.avgDays} 日均量 ${fmtYi(f.avg5)}：缩量 ${Math.max(0, Math.round((1 - f.projected / f.avg5) * 100))}%（缩量 50% 以上记为满格）`;
  }
  const st = fundStateText(f);
  const state = $('#bs-state');
  if (state) { state.className = `bs-state ${st.cls}`; state.innerHTML = st.html; }
  const station = $('#blue-station');
  if (station && f) {
    station.title = f.source === 'tushare'
      ? `主力净流入（东财口径，沪+深，收盘后经 Tushare 校正）：${f.net > 0 ? '+' : ''}${f.net} 亿，占成交额 ${((f.ratio || 0) * 100).toFixed(2)}%`
      : `盘中近似 = 上涨个股成交额 ${fmtYi(f.up)} − 下跌个股成交额 ${fmtYi(f.down)}（全市场扫描，15 分钟刷新）= ${f.net > 0 ? '+' : ''}${f.net} 亿；收盘后自动换成主力净流入精确值`;
  }
}

/* ================= 自选股监视（需求 8）=================
   异动规则（服务端 compute.watch_alerts）：涨停 / 跌停 / 放量（预估全天成交额 ≥ 近 5 日均额 ×2）/ 大幅震荡（振幅 ≥ 主板 5% · 创科 9% · ST 2.5%）；缩量只是提示
   提醒：相对上一份快照新出现的标记 → 页面内 toast，每只每类每个交易日只提醒一次（sessionStorage 去重，页面刷新不重复弹）
   攻防线：现价在当日振幅区间的位置（多方推进 = (现价−最低)/(最高−最低)） */
const ALERT_FLAGS = ['涨停', '跌停', '放量', '大幅震荡'];
const FLAG_KIND = { 涨停: 'lu', 跌停: 'ld' };
let watchSig = null;
let prevFlags = null;           // 上一份快照的异动标记 {code: flags[]}；首份快照只建立基线不提醒
let alerted = null;             // 本交易日已提醒过的 key
function alertedSet() {
  const key = `jrxq-alerts-${vm?.meta?.tradeDate || ''}`;
  if (!alerted || alerted.key !== key) {
    let arr = [];
    try { arr = JSON.parse(sessionStorage.getItem(key) || '[]'); } catch { /* ignore */ }
    alerted = { key, set: new Set(arr) };
  }
  return alerted;
}

function attackPos(w) {
  if (w.price == null || !(w.high > w.low)) return null;
  return Math.max(0, Math.min((w.price - w.low) / (w.high - w.low), 1));
}

function attackBar(w) {
  const r = attackPos(w);
  if (r == null) return '';
  return `<div class="wa-bar" title="攻防线：现价在当日振幅区间的位置（多方推进 ${Math.round(r * 100)}% / 空方 ${Math.round((1 - r) * 100)}%）">
      <i class="wa-red" style="width:${(r * 100).toFixed(1)}%"></i><i class="wa-front" style="left:${(r * 100).toFixed(1)}%"></i></div>`;
}

function flagHTML(flags, extra = '') {
  return flags.map((f) => `<span class="w-flag ${FLAG_KIND[f] ? `flag-${FLAG_KIND[f]}` : f === '缩量' ? 'flag-quiet' : 'flag-alert'} ${extra}">${f}</span>`).join('');
}

function watchRowHTML(w) {
  const flags = (w.flags || []).filter((f) => f !== '缩量');
  return `
    <div class="ws-cell" data-code="${w.code}" title="${esc(w.name)} ${w.code}${w.news ? `\n最新：${esc(w.news.text)}` : ''}">
      <button class="ws-del" data-del="${w.code}" title="取消自选" aria-label="取消自选">×</button>
      <span class="ws-nm">${esc(w.name)}</span><span class="ws-pct ${chgCls(w.pct)}">${fmtPct(w.pct)}</span>
      <div class="ws-l2">
        <span class="ws-price">${w.price != null ? w.price.toFixed(2) : '—'}</span>
        ${flags.length ? `<span class="ws-flags">${flagHTML(flags)}</span>` : ''}
        ${w.news && w.news.url ? `<a class="ws-news" href="${esc(w.news.url)}" target="_blank" rel="noopener">新闻</a>` : ''}
      </div>
      ${attackBar(w)}
    </div>`;
}

function alertToast(w, flag) {
  const why = flag === '放量' && w.avg5 && w.projected
    ? `预估全天成交额 ${fmtYi(w.projected)}，为近 5 日均额的 ${(w.projected / w.avg5).toFixed(1)} 倍`
    : flag === '大幅震荡' && w.prev ? `当日振幅 ${(((w.high - w.low) / w.prev) * 100).toFixed(1)}%`
      : flag === '跌停' ? `现价 ${w.price?.toFixed(2)}（${fmtPct(w.pct)}）` : `封板 ${fmtPct(w.pct)}`;
  const el = document.createElement('div');
  el.className = `alert-toast ${FLAG_KIND[flag] ? `at-${FLAG_KIND[flag]}` : ''}`;
  el.innerHTML = `<span class="at-flag">${flag}</span><span class="at-name">${esc(w.name)}</span><span class="at-pct ${chgCls(w.pct)}">${fmtPct(w.pct)}</span><span class="at-why">${why}</span>`;
  el.title = '点击关闭';
  el.addEventListener('click', () => el.remove());
  const host = document.querySelector('.alert-host') || (() => {
    const h = document.createElement('div'); h.className = 'alert-host'; document.body.appendChild(h); return h;
  })();
  host.appendChild(el);
  while (host.childElementCount > 3) host.firstElementChild.remove();
  setTimeout(() => el.remove(), 8000);
  for (const row of document.querySelectorAll(`.ws-cell[data-code="${w.code}"], .watch-row[data-code="${w.code}"]`)) {
    row.classList.remove('row-flash'); void row.offsetWidth; row.classList.add('row-flash');
  }
}

function renderWatchDock() {
  const body = $('#ws-body');
  if (!body || !vm) return;
  const list = vm.watchlist || [];
  const flags = Object.fromEntries(list.map((w) => [w.code, w.flags || []]));
  const fresh = [];
  if (prevFlags && vm.mode === 'live') {
    for (const w of list) {
      for (const fl of flags[w.code] || []) {
        if (ALERT_FLAGS.includes(fl) && !(prevFlags[w.code] || []).includes(fl)) fresh.push([w, fl]);
      }
    }
  }
  prevFlags = flags;
  const sig = JSON.stringify([list, vm.mode]);
  if (sig !== watchSig) {
    watchSig = sig;
    body.innerHTML = list.map(watchRowHTML).join('') || '<div class="ws-empty">暂无自选股（数据总览 → 自选监控 里添加）</div>';
    const n = list.filter((w) => (w.flags || []).some((f) => ALERT_FLAGS.includes(f))).length;
    const badge = $('#ws-badge');
    badge.textContent = n; badge.classList.toggle('on', n > 0);
  }
  if (fresh.length) {
    const a = alertedSet();
    for (const [w, fl] of fresh) {
      const key = `${w.code}|${fl}`;
      if (a.set.has(key)) continue;
      a.set.add(key);
      alertToast(w, fl);
    }
    try { sessionStorage.setItem(a.key, JSON.stringify([...a.set])); } catch { /* ignore */ }
  }
}

/* ================= 数据总览页 ================= */
function rankRows(list, valKey) {
  return list.map((s, i) => `
    <tr data-code="${s.code}">
      <td><span class="rt-name">${i + 1}. ${s.name}</span><span class="rt-code">${s.code}</span>${s.limit ? '<span class="limit-mark">停</span>' : ''}</td>
      <td class="num ${valKey === 'turnover' ? 'to-val' : chgCls(s.pct)}">${valKey === 'turnover' ? s.turnover.toFixed(2) + '%' : s.price != null ? s.price.toFixed(2) : '—'}</td>
      <td class="num ${chgCls(s.pct)}">${fmtPct(s.pct)}</td>
    </tr>`).join('');
}

function rankTable(title, note, head, rows, extraCls = '') {
  return `
    <div class="panel ${extraCls}">
      <div class="panel-head"><span class="panel-title">${title}</span><span class="panel-note">${note}</span></div>
      <div class="panel-body">
        <table class="rank-table">
          <thead><tr><th>名称 / 代码</th><th class="num">${head}</th><th class="num">涨跌幅</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    </div>`;
}

const gCls = (g) => (g.startsWith('5') ? 'g1' : g.startsWith('3') ? 'g2' : 'g3');

function watchFlags(w) {
  const flags = [];
  const limit = /^(30|68)/.test(w.code) ? 19.9 : 9.9;
  if (w.pct != null && w.pct >= limit) flags.push('涨停');
  if (w.flags) flags.push(...w.flags.filter((f) => f !== '涨停'));
  return flags;
}

function renderDataPage() {
  const live = vm.mode === 'live';
  const scope = live ? '沪深A股 · 不含北交所' : '演示数据';
  const streakGroups = vm.streaks.map((g) => `
    <div class="streak-group">
      <span class="group-tag ${gCls(g.group)}">${g.group}</span>
      <span class="streak-stocks">${g.stocks.length
        ? g.stocks.map((s) => `<span class="streak-stock ${gCls(g.group)}" data-streak-code="${s.code}" data-streak-name="${esc(s.name)}">${s.name}<span class="lb-num">${s.days}板</span></span>`).join('')
        : '<span class="ss-empty">今日无</span>'}</span>
    </div>`).join('');

  const ss = vm.sectorStreaks || { up: [], down: [] };
  const watchRows = vm.watchlist.map((w) => {
    const flags = watchFlags(w).filter((f) => f !== '缩量');
    return `
    <div class="watch-row" data-code="${w.code}">
      <span><span class="w-name">${esc(w.name)}</span><span class="w-code">${w.code}</span></span>
      <span class="w-price ${chgCls(w.pct)}">${w.price != null ? w.price.toFixed(2) : '—'}</span>
      <span class="w-pct ${chgCls(w.pct)}">${fmtPct(w.pct)}</span>
      <button class="watch-del" data-del="${w.code}" title="取消自选" aria-label="取消自选">取消自选</button>
      ${attackBar(w) ? `<div class="w-attack">${attackBar(w)}${flags.length ? `<span class="w-flags">${flagHTML(flags)}</span>` : ''}${w.news && w.news.url ? `<a class="w-news" href="${esc(w.news.url)}" target="_blank" rel="noopener" title="${esc(w.news.text)}">${esc(w.news.time || '')} ${esc(w.news.text)}</a>` : ''}</div>` : ''}
    </div>`;
  }).join('');

  $('#data-page').innerHTML = `
    <div class="dp-head">
      <span class="dp-title">数据总览</span>
      <span class="dp-note">涨跌幅榜 · 换手率榜 · 连板统计 · 板块连涨跌 · 自选监控 · ${scope} · 仅供监控参考不构成投资建议</span>
    </div>
    <div class="dp-grid" id="dp-grid">
      ${rankTable('涨幅榜 TOP10', scope, '最新价', rankRows(vm.gainers), 'panel-gain')}
      ${rankTable('换手率 TOP10', '成交量/流通股本', '换手率', rankRows(vm.turnoverTop, 'turnover'), 'panel-turnover')}
      ${rankTable('跌幅榜 TOP10', scope, '最新价', rankRows(vm.losers), 'panel-loss')}
      <div class="panel panel-streak">
        <div class="panel-head"><span class="panel-title">连板统计 · 板块连涨跌</span><span class="panel-note">5+ / 3+ / 2 天三组</span></div>
        <div class="panel-body streak-board">
          ${streakGroups}
          <div class="streak-sectors">
            <div class="ss-title">板块连涨</div>
            <div class="ss-row">${ss.up.length ? ss.up.map((s) => `<span class="ss-chip ss-up" data-streak-sector="${esc(s.name)}">${s.name}<b>${s.days}天</b></span>`).join('') : '<span class="ss-empty">数据积累中（需 ≥2 个交易日，今日已入库）</span>'}</div>
            <div class="ss-title" style="margin-top:6px;">板块连跌</div>
            <div class="ss-row">${ss.down.length ? ss.down.map((s) => `<span class="ss-chip ss-down" data-streak-sector="${esc(s.name)}">${s.name}<b>${s.days}天</b></span>`).join('') : '<span class="ss-empty">数据积累中（需 ≥2 个交易日，今日已入库）</span>'}</div>
          </div>
        </div>
      </div>
      <div class="panel panel-watch">
        <div class="watch-head">
          <span class="watch-title">自选监控</span>
          <span class="watch-add">
            <input id="watch-input" type="text" maxlength="6" inputmode="numeric" placeholder="代码" aria-label="自选股代码" />
            <button id="watch-add-btn" type="button">添加</button>
          </span>
        </div>
        <div class="watch-body" id="watch-body">${watchRows || '<div class="ss-empty">暂无自选股</div>'}</div>
      </div>
    </div>`;
  dataPageDirty = false;
}

/* ================= 页面切换 ================= */
let gameRef = null;
export function setGame(game) { gameRef = game; }

/* ================= M5 三级钻取（集团 → 板块 → 个股） ================= */
let drillStack = [];               // [{type:'zone',id,name} | {type:'sector',zone,sector,name} | {type:'stock',code,name}]
let drillBusy = false;

const drillEl = () => $('#drill');
const drillBody = () => $('#drill-body');
const drillCrumb = () => $('#drill-crumb');

function drillOpen() { return drillStack.length > 0; }

function drillCrumbHTML() {
  const crumbs = [{ type: 'root', name: '主战场' }, ...drillStack];
  return crumbs.map((c, i) => {
    const last = i === crumbs.length - 1;
    const cls = last ? 'dc-last' : '';
    const label = c.type === 'root' ? c.name : c.name || c.code || c.id || c.sector || '';
    return `<button class="dc ${cls}" data-crumb="${i}" ${last ? 'disabled' : ''}>${esc(label)}</button>`;
  }).join('<span class="dc-sep">›</span>');
}

function drillBackdropNote() {
  // 各级顶部固定：全市场总成交额 + 与昨日对比（需求 4.3）
  const m = vm?.market;
  const chg = m && m.chg != null ? `<span class="${chgCls(m.chg)}">${(m.chg > 0 ? '+' : '') + m.chg.toFixed(2)}% vs 昨</span>` : '';
  return m ? `<span class="drill-market">全市场 ${fmtYi(m.totalYi)} <span class="drill-chg">${chg}</span></span>` : '';
}

function openDrill(item) {
  drillStack = [item];
  drillOpenRender();
}
function pushDrill(item) {
  drillStack.push(item);
  drillOpenRender();
}
function popDrill() {
  drillStack.pop();
  if (drillStack.length === 0) drillClose();
  else drillOpenRender();
}
function drillClose() {
  drillStack = [];
  drillEl()?.classList.remove('active');
  drillEl()?.setAttribute('aria-hidden', 'true');
  if (gameRef) gameRef.scene.resume('Starfield');
  requestAnimationFrame(drawFlowLines);
}

function drillOpenRender() {
  const el = drillEl();
  el.classList.add('active');
  el.setAttribute('aria-hidden', 'false');
  if (gameRef) gameRef.scene.pause('Starfield');
  renderDrill();
}

function zoneItem() { return drillStack.find((x) => x.type === 'zone'); }
function sectorItem() { return drillStack.find((x) => x.type === 'sector'); }
function stockItem() { return drillStack.find((x) => x.type === 'stock'); }

async function renderDrill() {
  if (drillBusy) return;
  const top = drillStack[drillStack.length - 1];
  drillCrumb().innerHTML = drillCrumbHTML();
  drillBody().innerHTML = `<div class="drill-load">加载中…</div>`;
  drillBusy = true;
  try {
    if (top.type === 'zone') await renderZoneDrill(top.id);
    else if (top.type === 'sector') await renderSectorDrill(top.zone, top.sector);
    else if (top.type === 'stock') await renderStockDrill(top.code);
    drillCrumb().innerHTML = drillCrumbHTML();
  } catch (e) {
    drillBody().innerHTML = `<div class="drill-load drill-err">加载失败：${esc(e.message || e)}</div>`;
  } finally {
    drillBusy = false;
  }
}

/* ---- 第一级：集团详情（板块列表 + 攻防） ---- */
async function renderZoneDrill(zoneId) {
  const z = vm?.zones?.find((x) => x.id === zoneId);
  if (!z) { drillBody().innerHTML = `<div class="drill-load drill-err">未找到集团</div>`; return; }
  const units = (vm?.units || {});
  const zoneUnits = (k) => (units[k] || []).filter((u) => u.zone === zoneId);
  const sectors = z.sectors.map((s, i) => `
    <tr data-drill-sector="${z.id}|${esc(s.name)}" data-sector="${esc(s.name)}">
      <td><span class="rt-name">${i + 1}. ${esc(s.name)}</span></td>
      <td class="num ${chgCls(s.pct)}">${fmtPct(s.pct)}</td>
      <td class="num">${fmtYuan(s.amount)}</td>
      <td class="num">${s.limitN || 0}</td>
      <td class="num">${s.n || 0}</td>
    </tr>`).join('');
  drillBody().innerHTML = `
    <div class="drill-zone-head">
      <div class="dz-title">${esc(z.name)} <span class="dz-idx ${chgCls(z.pct)}">${z.idx != null ? z.idx.toFixed(2) : '—'}</span></div>
      <div class="dz-stats">
        <span>${fmtPct(z.pct)}</span><span>成交 ${fmtYuan(z.amount)}</span><span>换手 ${z.turnover != null ? z.turnover.toFixed(2) + '%' : '—'}</span>
        <span>涨停 ${z.limitN || 0}</span><span class="dz-ratio">${z.up ?? 0}↑ ${z.down ?? 0}↓</span>
      </div>
      <div class="dz-legend">兵种（该集团）· 驱逐舰 ${zoneUnits('destroyers').length} · 航母 ${zoneUnits('carriers').length} · 歼击机 ${zoneUnits('fighters').length} · 点击板块钻取</div>
      ${drillBackdropNote()}
    </div>
    <div class="drill-table-wrap">
      <table class="rank-table drill-table">
        <thead><tr><th>板块</th><th class="num">涨跌幅</th><th class="num">成交额</th><th class="num">涨停</th><th class="num">家数</th></tr></thead>
        <tbody>${sectors || '<tr><td colspan="5" class="ss-empty">暂无板块</td></tr>'}</tbody>
      </table>
    </div>`;
}

/* ---- 第二级：板块详情（个股列表） ---- */
async function renderSectorDrill(zone, sector) {
  const qs = new URLSearchParams({ zone, sector });
  const d = await apiCall(`/api/sector?${qs}`);
  const rows = d.stocks.map((s, i) => `
    <tr data-drill-stock="${esc(s.code)}" data-name="${esc(s.name)}">
      <td><span class="rt-name">${i + 1}. ${esc(s.name)}</span><span class="rt-code">${esc(s.code)}</span>${s.is_limit ? '<span class="limit-mark">停</span>' : ''}</td>
      <td class="num">${s.price != null ? s.price.toFixed(2) : '—'}</td>
      <td class="num ${chgCls(s.pct)}">${fmtPct(s.pct)}</td>
      <td class="num">${fmtYuan(s.amount)}</td>
      <td class="num">${s.turnover != null ? s.turnover.toFixed(2) + '%' : '—'}</td>
    </tr>`).join('');
  const un = d.units || {};
  const unTxt = [
    un.destroyers?.length ? `驱逐舰 ${un.destroyers.length}` : '',
    un.carriers?.length ? `航母 ${un.carriers.length}` : '',
    un.fighters?.length ? `歼击机 ${un.fighters.length}` : '',
  ].filter(Boolean).join(' · ') || '暂无兵种';
  const flowTxt = d.flow ? `超大单 ${fmtYuan(d.flow.elg_net)} · 小单 ${fmtYuan(d.flow.sm_net)}（${(d.flow.as_of || '').slice(0, 8)}）` : '资金流收盘后更新';
  drillBody().innerHTML = `
    <div class="drill-sector-head">
      <div class="dsx-title">${esc(d.zone_name)} · ${esc(d.sector)} <span class="dsx-pct ${chgCls(d.pct)}">${fmtPct(d.pct)}</span></div>
      <div class="dsx-stats">
        <span>成交 ${fmtYuan(d.amount)}</span><span>涨停 ${d.limit_n}</span><span>${d.up}↑ ${d.down}↓ ${d.flat}—</span><span>共 ${d.n} 只</span>
        <span>${unTxt}</span><span>${flowTxt}</span>
      </div>
      ${drillBackdropNote()}
    </div>
    <div class="drill-table-wrap">
      <table class="rank-table drill-table">
        <thead><tr><th>名称 / 代码</th><th class="num">最新价</th><th class="num">涨跌幅</th><th class="num">成交额</th><th class="num">换手</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="5" class="ss-empty">暂无个股（板块数据未入库）</td></tr>'}</tbody>
      </table>
    </div>`;
}

/* ---- 第三级：个股详情 ---- */
async function renderStockDrill(code) {
  const d = await apiCall(`/api/stock?code=${encodeURIComponent(code)}`);
  const chg = d.pct;
  const flags = (d.flags || []).map((f) => `<span class="w-flags ${FLAG_KIND[f] || ''}">${f}</span>`).join('');
  const inWatch = vm?.watchlist?.some((w) => w.code === code);
  const flowTxt = d.flow
    ? `<div class="sd-flow-item">超大单 <b class="${chgCls(d.flow.elg_net)}">${fmtYuan(d.flow.elg_net)}</b></div>
       <div class="sd-flow-item">大单 <b class="${chgCls(d.flow.lg_net)}">${fmtYuan(d.flow.lg_net)}</b></div>
       <div class="sd-flow-item">小单 <b class="${chgCls(d.flow.sm_net)}">${fmtYuan(d.flow.sm_net)}</b></div>
       <div class="sd-flow-note">${(d.flow.as_of || '').slice(0, 8)} 收盘 · 主力净额</div>`
    : '<div class="sd-flow-note">资金流收盘后更新</div>';
  const trendSvg = stockTrendSvg(d.trends);
  const klineSvg = stockKlineSvg(d.kline);
  const news = (d.news || []).map((n) => `
    <a class="sd-news" href="${esc(n.url)}" target="_blank" rel="noopener">
      <span class="sd-news-t">${esc(n.text)}</span>
      <span class="sd-news-m">${esc(n.media || '')} · ${esc((n.time || '').slice(5, 16))}</span>
    </a>`).join('');
  drillBody().innerHTML = `
    <div class="drill-stock-head">
      <div class="sd-title">
        <span class="sd-name">${esc(d.name)}</span><span class="rt-code">${esc(d.code)}</span>
        <span class="sd-price ${chgCls(chg)}">${d.price != null ? d.price.toFixed(2) : '—'}</span>
        <span class="sd-pct ${chgCls(chg)}">${fmtPct(chg)}</span>${flags}
        <button class="sd-watch ${inWatch ? 'on' : ''}" data-watch="${esc(code)}" data-name="${esc(d.name)}" type="button">${inWatch ? '取消自选' : '+ 加自选'}</button>
      </div>
      <div class="sd-stats">
        <span>${esc(d.zone_name || '')}${d.sector ? ' · ' + esc(d.sector) : ''}</span>
        <span>高 ${d.high != null ? d.high.toFixed(2) : '—'} 低 ${d.low != null ? d.low.toFixed(2) : '—'}</span>
        <span>成交 ${fmtYuan(d.amount)}</span><span>换手 ${d.turnover != null ? d.turnover.toFixed(2) + '%' : '—'}</span>
        <span>流通 ${d.nmc != null ? (d.nmc / 1e8).toFixed(1) + '亿' : '—'}</span>
      </div>
      ${drillBackdropNote()}
    </div>
    <div class="drill-stock-grid">
      <div class="drill-card sd-chart-card">
        <div class="dc-title">分时（今日）</div>
        <div class="sd-chart">${trendSvg || '<div class="ss-empty">分时未接入</div>'}</div>
      </div>
      <div class="drill-card sd-chart-card">
        <div class="dc-title">日K · 近60日</div>
        <div class="sd-chart">${klineSvg || '<div class="ss-empty">日K未接入</div>'}</div>
      </div>
      <div class="drill-card sd-flow-card">
        <div class="dc-title">资金流</div>
        <div class="sd-flow">${flowTxt}</div>
      </div>
      <div class="drill-card sd-news-card">
        <div class="dc-title">相关新闻</div>
        <div class="sd-news-list">${news || '<div class="ss-empty">暂无相关新闻</div>'}</div>
      </div>
    </div>`;
}

function stockTrendSvg(trends) {
  if (!trends || trends.length < 2) return '';
  const W = 420, H = 150, P = 8;
  const closes = trends.map((t) => t.close);
  const min = Math.min(...closes), max = Math.max(...closes);
  const span = max - min || 1;
  const x = (i) => P + (i / (trends.length - 1)) * (W - 2 * P);
  const y = (v) => P + (1 - (v - min) / span) * (H - 2 * P);
  const pts = trends.map((t, i) => `${x(i).toFixed(1)},${y(t.close).toFixed(1)}`).join(' ');
  const up = (trends[trends.length - 1].close >= trends[0].close);
  const color = up ? 'var(--red)' : 'var(--green)';
  const first = trends[0], last = trends[trends.length - 1];
  return `<svg viewBox="0 0 ${W} ${H}" class="sd-svg" preserveAspectRatio="none">
    <line x1="${P}" y1="${y(min)}" x2="${W - P}" y2="${y(min)}" stroke="rgba(140,200,255,0.12)"/>
    <line x1="${P}" y1="${y(max)}" x2="${W - P}" y2="${y(max)}" stroke="rgba(140,200,255,0.12)"/>
    <polyline points="${pts}" fill="none" stroke="${color}" stroke-width="1.6"/>
    <text x="${P}" y="${y(min) + 10}" class="sd-axis">${min.toFixed(2)}</text>
    <text x="${P}" y="${y(max) - 4}" class="sd-axis">${max.toFixed(2)}</text>
    <text x="${W - P}" y="${H - 3}" class="sd-axis" text-anchor="end">${last.minute}</text>
  </svg>`;
}

function stockKlineSvg(kline) {
  if (!kline || kline.length < 2) return '';
  const W = 420, H = 150, P = 8;
  const closes = kline.map((k) => k.close);
  const min = Math.min(...closes), max = Math.max(...closes);
  const span = max - min || 1;
  const bw = (W - 2 * P) / kline.length;
  const up = closes[closes.length - 1] >= closes[0];
  const color = up ? 'var(--red)' : 'var(--green)';
  const rects = kline.map((k, i) => {
    const x0 = P + i * bw;
    const h = Math.max(2, (k.close - min) / span * (H - 2 * P));
    return `<rect x="${x0.toFixed(1)}" y="${(H - P - h).toFixed(1)}" width="${(bw * 0.6).toFixed(1)}" height="${h.toFixed(1)}" fill="${color}" opacity="${0.55 + 0.45 * i / kline.length}"/>`;
  }).join('');
  const last = kline[kline.length - 1];
  return `<svg viewBox="0 0 ${W} ${H}" class="sd-svg" preserveAspectRatio="none">
    ${rects}
    <text x="${W - P}" y="${H - 3}" class="sd-axis" text-anchor="end">${last.date.slice(0, 4)}-${last.date.slice(4, 6)}-${last.date.slice(6, 8)}</text>
  </svg>`;
}


function bindTabs() {
  const tabs = { battle: $('#tab-battle'), data: $('#tab-data') };
  const dataPage = $('#data-page');
  const switchTo = (v) => {
    view = v;
    tabs.battle.classList.toggle('active', v === 'battle');
    tabs.data.classList.toggle('active', v === 'data');
    dataPage.classList.toggle('active', v === 'data');
    if (gameRef) {
      if (v === 'data') gameRef.scene.pause('Starfield');
      else gameRef.scene.resume('Starfield');
    }
    if (v === 'data' && dataPageDirty && vm) renderDataPage();
    if (v === 'battle') requestAnimationFrame(drawFlowLines);
  };
  tabs.battle.addEventListener('click', () => switchTo('battle'));
  tabs.data.addEventListener('click', () => switchTo('data'));
}

/* ================= 交互（事件委托，重渲染后无需重绑） ================= */
function toast(msg) {
  let el = document.querySelector('.drill-toast');
  if (!el) { el = document.createElement('div'); el.className = 'drill-toast'; document.body.appendChild(el); }
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove('show'), 1600);
}

/* 自选股增删后：先让服务端补拉一次报价（新代码不在快层缓存里），再立刻补拉快照，不用等下一个 15 分钟 */
async function afterWatchChange() {
  try { await apiCall('/api/admin/run?job=fast', { method: 'POST' }); } catch { /* 报价拉取失败也无妨，等下一轮 */ }
  pollerRef.current?.refresh();
}

function bindInteractions() {
  $('#tree-region').addEventListener('click', (e) => {
    const hex = e.target.closest('.hex');
    if (hex) {
      const [m, name] = (hex.dataset.node || '').split('|');
      const z = vm?.zones?.find((x) => x.id === m);
      openDrill({ type: 'sector', zone: m, sector: name, name, zoneName: z?.name });
      return;
    }
    const title = e.target.closest('.layer-title');
    if (title) {
      const id = title.dataset.hub;
      const z = vm?.zones?.find((x) => x.id === id);
      openDrill({ type: 'zone', id, name: z?.name || id });
    }
  });

  // 自选监视条：点格子到数据总览页查看详情（增删在那里）
  $('#ws-body')?.addEventListener('click', async (e) => {
    if (e.target.closest('a')) return;
    const del = e.target.closest('[data-del]');
    if (del) {
      e.stopPropagation();
      try { await apiCall(`/api/watchlist/${del.dataset.del}`, { method: 'DELETE' }); toast(`已移出自选：${del.dataset.del}`); await afterWatchChange(); }
      catch (err) { toast(`移出失败：${err.message}`); }
      return;
    }
    const cell = e.target.closest('.ws-cell');
    if (cell) $('#tab-data')?.click();
  });

  $('#data-page').addEventListener('click', async (e) => {
    const del = e.target.closest('[data-del]');
    if (del) {
      try { await apiCall(`/api/watchlist/${del.dataset.del}`, { method: 'DELETE' }); toast(`已移出自选：${del.dataset.del}`); await afterWatchChange(); }
      catch (err) { toast(`移出失败：${err.message}`); }
      return;
    }
    if (e.target.closest('#watch-add-btn')) {
      const code = ($('#watch-input')?.value || '').trim();
      try {
        const r = await apiCall(`/api/watchlist?code=${encodeURIComponent(code)}`, { method: 'POST' });
        toast(`已加入自选：${r.name} ${r.code}`);
        await afterWatchChange();
      } catch (err) { toast(`添加失败：${err.message}`); }
      return;
    }
    // 连板统计·板块连涨跌：板块名 → 板块详情；股票名 → 个股详情
    const ssChip = e.target.closest('[data-streak-sector]');
    if (ssChip) {
      const sector = ssChip.dataset.streakSector;
      const z = vm?.zones?.find((x) => x.sectors.some((s) => s.name === sector));
      if (z) openDrill({ type: 'sector', zone: z.id, sector, name: sector, zoneName: z.name });
      return;
    }
    const ssStock = e.target.closest('[data-streak-code]');
    if (ssStock) {
      openDrill({ type: 'stock', code: ssStock.dataset.streakCode, name: ssStock.dataset.streakName || ssStock.dataset.streakCode });
      return;
    }
    const row = e.target.closest('.rank-table tbody tr, .watch-row');
    if (row && !e.target.closest('button, input, a')) {
      const code = row.dataset.code || row.dataset.stock || '';
      openDrill({ type: 'stock', code, name: row.dataset.name || code });
    }
  });
  $('#data-page').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && e.target.id === 'watch-input') $('#watch-add-btn')?.click();
  });

  // M5 详情层：面包屑逐级返回 / 板块行→个股 / 个股行→个股 / 加自选
  $('#drill').addEventListener('click', async (e) => {
    const crumb = e.target.closest('.dc[data-crumb]');
    if (crumb) {
      const n = +crumb.dataset.crumb;          // 面包屑索引（0=主战场，i=栈中第 i 项）
      while (drillStack.length > n) drillStack.pop();   // 返回到该层级（保留前 n 项）
      if (drillStack.length === 0) drillClose(); else renderDrill();
      return;
    }
    const sectorRow = e.target.closest('[data-drill-sector]');
    if (sectorRow) {
      const [zone, sector] = sectorRow.dataset.drillSector.split('|');
      pushDrill({ type: 'sector', zone, sector, name: sector });
      return;
    }
    const stockRow = e.target.closest('[data-drill-stock]');
    if (stockRow) {
      pushDrill({ type: 'stock', code: stockRow.dataset.drillStock, name: stockRow.dataset.name });
      return;
    }
    const wbtn = e.target.closest('[data-watch]');
    if (wbtn) {
      const code = wbtn.dataset.watch, name = wbtn.dataset.name;
      try {
        if (wbtn.classList.contains('on')) { await apiCall(`/api/watchlist/${code}`, { method: 'DELETE' }); toast(`已移出自选：${name}`); }
        else { await apiCall(`/api/watchlist?code=${encodeURIComponent(code)}`, { method: 'POST' }); toast(`已加入自选：${name}`); }
        await afterWatchChange();
        renderDrill();                          // 重绘让按钮态刷新
      } catch (err) { toast(`操作失败：${err.message}`); }
    }
  });
  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && drillOpen()) drillClose();
  });
}

/* ================= 入口 ================= */
export function applySnapshot(next) {
  vm = next;
  dataPageDirty = true;
  if (next.mode !== 'live') { moodIdx = 2; moodPct = null; }   // 切到演示数据时档位从头判断
  renderMood();
  renderTopbar();
  renderCsrc();
  renderTree();
  renderTickers();
  renderFund();
  renderTradeChart();
  renderWatchDock();
  renderStatus();
  if (view === 'data') renderDataPage();
}

export function buildOverlay() {
  bindTooltip();
  renderCityLights();
  $('#bs-segs').innerHTML = Array.from({ length: FUND_SEGS }, () => '<span class="bs-seg"></span>').join('');
  bindTabs();
  bindInteractions();
}

let resizeTimer = null;
window.addEventListener('resize', () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => {
    if (!vm) return;
    // 窗口高度变化影响每层可用高度：六边形需要重排；否则只重画光线
    if (treeSignature() !== treeSig) buildTree(); else drawFlowLines();
  }, 150);
});

if (document.fonts?.ready) document.fonts.ready.then(() => { if (vm) drawFlowLines(); });
