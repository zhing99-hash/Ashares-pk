// 只在无网络的 VM 中模拟脚本加载，不访问统计服务。运行 node --test scripts/test-io011-visits.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const source = readFileSync(new URL('../app/src/main.js', import.meta.url), 'utf8');
const marker = ';(function io011PageView()';
assert.equal(source.split(marker).length, 2);
const entry = source.slice(source.indexOf(marker));
const site = 'https://agu.io011.com';
const base = 'https://io011.com';
const projectId = 'ashares-pk';

function simulate({ url = site, enabled = true, framed = false, privacy = {}, ready = 'complete', choice = 'allow' } = {}) {
  const window = new EventTarget();
  window.top = framed ? {} : window;
  const scripts = [];
  const calls = [];
  const allow = new EventTarget();
  const deny = new EventTarget();
  const summary = { focus() {} };
  const settings = { hidden: true, querySelector: () => summary };
  const localStorage = {
    getItem: () => choice,
    setItem: (key, value) => { choice = value; },
  };
  const document = {
    readyState: ready,
    getElementById: id => ({ 'visit-settings': settings, 'visit-allow': allow, 'visit-deny': deny })[id],
    querySelector: () => scripts[0],
    createElement: () => ({ dataset: {} }),
    head: { appendChild: tag => scripts.push(tag) },
  };
  // 正常路径运行实际代码，仅在回退测试中临时关闭开关。
  const code = enabled ? entry : entry.replace('const enabled = true;', 'const enabled = false;');
  const context = vm.createContext({ window, document, localStorage, navigator: privacy, location: new URL(url) });
  function init() { vm.runInContext(code, context); }
  function load(overrides = {}) {
    window.Io011Tracker = {
      projectId, base, track: async data => { calls.push({ ...data }); }, ...overrides,
    };
    scripts[0].onload?.();
  }
  init();
  return { init, load, scripts, calls, window, allow, deny, settings, saved: () => choice };
}

test('正式开关开启，非正式页面、嵌套页面和隐私拒绝都不请求脚本', () => {
  assert.match(entry, /const enabled = true;/);
  for (const opts of [
    { enabled: false }, { framed: true }, { privacy: { globalPrivacyControl: true } },
    { privacy: { doNotTrack: '1' } }, { url: 'http://localhost:5177/' },
    { url: 'http://127.0.0.1:51006/' }, { url: site + ':51006/' },
    { url: 'https://preview.io011.com/' }, { url: site + '/callback' }, { url: site + '/admin' },
  ]) {
    const p = simulate(opts);
    assert.equal(p.scripts.length, 0);
    assert.equal(p.settings.hidden, true);
  }
});

test('未选择和拒绝都不加载，明确允许后仅发送一次', () => {
  const p = simulate({ choice: null });
  assert.equal(p.settings.open, true);
  assert.equal(p.scripts.length, 0);
  p.deny.dispatchEvent(new Event('click'));
  assert.equal(p.saved(), 'deny');
  assert.equal(p.scripts.length, 0);
  const next = simulate({ choice: p.saved() });
  assert.equal(next.settings.open, false);
  assert.equal(next.scripts.length, 0);
  next.allow.dispatchEvent(new Event('click'));
  next.allow.dispatchEvent(new Event('click'));
  assert.equal(next.saved(), 'allow');
  assert.equal(next.scripts.length, 1);
  next.load();
  assert.equal(next.calls.length, 1);
  next.deny.dispatchEvent(new Event('click'));
  assert.equal(simulate({ choice: next.saved() }).scripts.length, 0);
});

test('脚本加载期间撤回、其他标签页拒绝或浏览器更改隐私信号，均取消发送', () => {
  const p = simulate();
  p.deny.dispatchEvent(new Event('click'));
  p.load();
  assert.equal(p.calls.length, 0);
  const q = simulate();
  q.window.dispatchEvent(Object.assign(new Event('storage'), { key: 'ashares-pk:visits', newValue: 'deny' }));
  q.load();
  assert.equal(q.calls.length, 0);
  const privacy = {};
  const r = simulate({ privacy });
  privacy.doNotTrack = '1';
  r.load();
  assert.equal(r.calls.length, 0);
});

test('完整加载仅一次，首页两种入口归一，忽略查询串、片段和来源', () => {
  for (const path of ['/', '/index.html']) {
    const p = simulate({ url: site + path + '?sample=private#fragment', ready: 'loading' });
    p.init();
    assert.equal(p.scripts.length, 0);
    p.window.dispatchEvent(new Event('load'));
    p.window.dispatchEvent(new Event('load'));
    assert.equal(p.scripts.length, 1);
    const tag = p.scripts[0];
    assert.equal(tag.src, base + '/tracker.js');
    assert.equal(tag.integrity, 'sha384-JD65KGX9xsGpGHbiecfSEqEH9e5j6bf6Qzco0KVfA7KP2qtAlFIZf150Sjq5Tz6F');
    assert.equal(tag.crossOrigin, 'anonymous');
    assert.equal(tag.referrerPolicy, 'no-referrer');
    assert.deepEqual(tag.dataset, { project: projectId, auto: 'off', path: '/' });
    p.load();
    p.load();
    p.init();
    assert.deepEqual(p.calls, [{ path: '/', referrer: '' }]);
  }
});

test('项目或接收端不匹配时跳过，故障不抛错也不重试', async () => {
  for (const overrides of [{ projectId: 'other' }, { base: 'https://other.invalid' }]) {
    const p = simulate();
    p.load(overrides);
    assert.equal(p.calls.length, 0);
  }
  for (const result of [() => { throw Error('offline'); }, async () => { throw Error('offline'); }, async () => null]) {
    let attempts = 0;
    const p = simulate();
    p.load({ track: () => { attempts++; return result(); } });
    p.init();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(attempts, 1);
    assert.equal(p.scripts.length, 1);
  }
});
