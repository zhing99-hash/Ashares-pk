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
