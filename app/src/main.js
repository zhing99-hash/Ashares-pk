import './styles.css';
import Phaser from 'phaser';
import StarfieldScene from './game/StarfieldScene.js';
import { applySnapshot, buildOverlay, setGame } from './ui/overlay.js';
import { normalizeApi, normalizeMock, startPolling } from './data/client.js';

const game = new Phaser.Game({
  type: Phaser.AUTO,
  parent: 'game-host',
  backgroundColor: '#05070f',
  scale: {
    mode: Phaser.Scale.RESIZE,
    width: '100%',
    height: '100%',
  },
  render: {
    antialias: true,
    powerPreference: 'high-performance',
  },
  scene: [StarfieldScene],
});

buildOverlay();
setGame(game);

// 数据接入：优先轮询数据服务 /api/snapshot；服务不可达 → 自动回退演示数据，恢复后自动切回
startPolling({
  onLive: (snapshot) => applySnapshot(snapshot),
  onFallback: () => applySnapshot(normalizeMock()),
});

// 调试入口：控制台可用 __jrxq.apply(视图模型) 注入数据验证档位映射；normalizeApi 把接口快照转成视图模型
Object.defineProperty(window, '__jrxq', { value: { apply: applySnapshot, normalizeApi }, enumerable: false });

window.addEventListener('beforeunload', () => game.destroy(true));

// 仅在正式首页获得许可后加载统计脚本，与行情轮询和场景渲染无关。
;(function io011PageView() {
  const enabled = true;
  const projectId = 'ashares-pk';
  const origin = 'https://agu.io011.com';
  const page = '/';
  const preference = 'ashares-pk:visits';
  if (!enabled || typeof window === 'undefined' || window.top !== window) return;

  function eligible() {
    return location.origin === origin && [page, page + 'index.html'].includes(location.pathname)
      && !navigator.globalPrivacyControl && navigator.doNotTrack !== '1';
  }

  let choice;
  function trackOnce() {
    try {
      if (choice !== 'allow' || !eligible()) return;
      if (window.Io011Tracker || document.querySelector('script[data-project][src*="tracker.js"]')) return;

      const tag = document.createElement('script');
      tag.async = true;
      tag.src = 'https://io011.com/tracker.js';
      tag.crossOrigin = 'anonymous';
      tag.integrity = 'sha384-JD65KGX9xsGpGHbiecfSEqEH9e5j6bf6Qzco0KVfA7KP2qtAlFIZf150Sjq5Tz6F';
      tag.referrerPolicy = 'no-referrer';
      tag.dataset.project = projectId;
      tag.dataset.auto = 'off';
      tag.dataset.path = page;
      tag.onload = function () {
        tag.onload = null;
        try {
          if (choice !== 'allow' || !eligible()) return;
          const api = window.Io011Tracker;
          if (api?.projectId !== projectId || api.base !== 'https://io011.com') return;
          void api.track({ path: page, referrer: '' }).catch(() => {});
        } catch { /* 统计失败不影响页面 */ }
      };
      document.head.appendChild(tag);
    } catch { /* 不重试，不阻塞业务 */ }
  }

  function start() {
    if (!eligible()) return;
    const settings = document.getElementById('visit-settings');
    if (!settings?.hidden) return;
    const deny = document.getElementById('visit-deny');
    const allow = document.getElementById('visit-allow');
    const summary = settings.querySelector('summary');

    function display(value) {
      choice = value;
      settings.open = value !== 'allow' && value !== 'deny';
      summary.textContent = settings.open ? '访问统计' : value === 'allow' ? '访问统计 · 已允许' : '访问统计 · 已拒绝';
      deny.textContent = value === 'allow' ? '撤回许可' : '拒绝';
    }
    function choose(value) {
      display(value);
      try { localStorage.setItem(preference, value); } catch { /* 本页仍遵循选择 */ }
      summary.focus();
      if (value === 'allow') trackOnce();
    }

    try { choice = localStorage.getItem(preference); } catch { /* 未知时先询问 */ }
    display(choice);
    deny.addEventListener('click', () => choose('deny'));
    allow.addEventListener('click', () => choose('allow'));
    window.addEventListener('storage', (event) => {
      if (event.key === preference || event.key === null) display(event.newValue);
    });
    settings.hidden = false;
    if (choice === 'allow') trackOnce();
  }

  if (document.readyState === 'complete') start();
  else window.addEventListener('load', start, { once: true });
})();
