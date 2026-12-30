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

function simulate({ url = site, enabled = true, framed = false, privacy = {}, ready = 'complete' } = {}) {
  const window = new EventTarget();
  window.top = framed ? {} : window;
  const scripts = [];
  const calls = [];
  const document = {
    readyState: ready,
    querySelector: () => scripts[0],
    createElement: () => ({ dataset: {} }),
    head: { appendChild: tag => scripts.push(tag) },
  };
  // 测试开关只改内存中的副本。没有浏览器、网络或持久存储。
  const code = enabled ? entry.replace('const enabled = false;', 'const enabled = true;') : entry;
  const context = vm.createContext({ window, document, navigator: privacy, location: new URL(url) });
  function init() { vm.runInContext(code, context); }
  function load(overrides = {}) {
    window.Io011Tracker = {
      projectId, base, track: async data => { calls.push({ ...data }); }, ...overrides,
    };
    scripts[0].onload?.();
  }
  init();
  return { init, load, scripts, calls, window };
}

test('发布默认关闭，非正式页面、嵌套页面和隐私拒绝都不请求脚本', () => {
  assert.match(entry, /const enabled = false;/);
  for (const opts of [
    { enabled: false }, { framed: true }, { privacy: { globalPrivacyControl: true } },
    { privacy: { doNotTrack: '1' } }, { url: 'http://localhost:5177/' },
    { url: 'http://127.0.0.1:51006/' }, { url: site + ':51006/' },
    { url: 'https://preview.io011.com/' }, { url: site + '/callback' }, { url: site + '/admin' },
  ]) assert.equal(simulate(opts).scripts.length, 0);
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
