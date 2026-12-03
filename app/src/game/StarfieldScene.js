// ============================================================
// 星空底景：三层视差星幕 + 星云（战场元素已移入 DOM 六边形塔体系）
// ============================================================
export default class StarfieldScene extends Phaser.Scene {
  constructor() {
    super({ key: 'Starfield' });
  }

  create() {
    this.W = this.scale.gameSize.width;
    this.H = this.scale.gameSize.height;
    this.stars = [];
    this.nebulas = [];

    this.makeTextures();

    // 星云（深蓝 / 紫 / 青，低透明）
    this.addNebula(0.24, 0.26, 620, 0x1a3a6e, 0.10);
    this.addNebula(0.74, 0.18, 540, 0x2e1a5e, 0.09);
    this.addNebula(0.50, 0.40, 700, 0x0e3a4e, 0.07);
    this.makeStars(150);

    this.scale.on('resize', this.handleResize, this);
    this.events.once('shutdown', () => {
      this.scale.off('resize', this.handleResize, this);
    });
  }

  makeTextures() {
    if (!this.textures.exists('dot-star')) {
      const c = document.createElement('canvas');
      c.width = c.height = 10;
      const ctx = c.getContext('2d');
      const g = ctx.createRadialGradient(5, 5, 0, 5, 5, 5);
      g.addColorStop(0, 'rgba(255,255,255,1)');
      g.addColorStop(0.35, 'rgba(200,220,255,0.9)');
      g.addColorStop(1, 'rgba(200,220,255,0)');
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, 10, 10);
      this.textures.addCanvas('dot-star', c);
    }
  }

  addNebula(fx, fy, size, color, alpha) {
    const key = this.nebulaTexture('neb-' + fx + '-' + fy, size, color, alpha);
    const s = this.add.image(fx * this.W, fy * this.H, key)
      .setBlendMode(Phaser.BlendModes.ADD).setAlpha(0.9).setDepth(-10);
    this.nebulas.push({ img: s, fx, fy, drift: Phaser.Math.FloatBetween(2, 6) });
  }

  nebulaTexture(key, size, color, alpha) {
    if (!this.textures.exists(key)) {
      const c = document.createElement('canvas');
      c.width = c.height = size;
      const ctx = c.getContext('2d');
      const g = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
      g.addColorStop(0, `rgba(${(color >> 16) & 255},${(color >> 8) & 255},${color & 255},${alpha})`);
      g.addColorStop(0.55, `rgba(${(color >> 16) & 255},${(color >> 8) & 255},${color & 255},${alpha * 0.4})`);
      g.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, size, size);
      this.textures.addCanvas(key, c);
    }
    return key;
  }

  /** M2 大盘映射：左侧红雾 / 右侧绿雾随档位淡入淡出（由 overlay 的 renderMood 调用）
   *  alphas = [红, 绿] 目标透明度；分档变化用 1.8 秒过渡，避免画面突变 */
  setMood(mood, alphas) {
    if (!this.sys || !this.sys.isActive()) return;
    if (!this.moods) {
      const mk = (fx, color) => this.add.image(fx * this.W, this.H * 0.5, this.nebulaTexture('mood-' + fx, 760, color, 0.5))
        .setBlendMode(Phaser.BlendModes.ADD).setDepth(-9).setAlpha(0);
      this.moods = { red: mk(0.14, 0xff2a3a), green: mk(0.86, 0x00e676) };
    }
    const targets = [[this.moods.red, alphas[0]], [this.moods.green, alphas[1]]];
    for (const [img, a] of targets) {
      this.tweens.killTweensOf(img);
      this.tweens.add({ targets: img, alpha: a, duration: 1800, ease: 'Sine.easeInOut' });
    }
    this.mood = mood;
  }

  makeStars(count) {
    for (let i = 0; i < count; i++) {
      const layer = Phaser.Math.Between(1, 3); // 三层视差
      const s = this.add.image(
        Phaser.Math.Between(0, this.W), Phaser.Math.Between(80, this.H - 100), 'dot-star'
      ).setDisplaySize(layer === 3 ? 3 : layer === 2 ? 2 : 1.4, layer === 3 ? 3 : layer === 2 ? 2 : 1.4)
        .setDepth(-9);
      this.stars.push({
        img: s, layer,
        speed: layer * 0.014,
        phase: Math.random() * Math.PI * 2,
        twinkle: 0.5 + Math.random() * 0.5,
      });
    }
  }

  update(time, delta) {
    const dt = delta / 1000;
    const prefersReduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    for (const s of this.stars) {
      if (!prefersReduced) s.img.x -= s.speed * delta;
      if (s.img.x < -4) { s.img.x = this.W + 4; s.img.y = Phaser.Math.Between(80, this.H - 100); }
      const tw = prefersReduced ? 0.8 : 0.45 + 0.55 * Math.abs(Math.sin(time * 0.001 * s.twinkle + s.phase));
      s.img.setAlpha(tw);
    }
    if (!prefersReduced) {
      for (const n of this.nebulas) {
        n.img.x -= n.drift * dt * 0.4;
        if (n.img.x < -n.img.width / 2) n.img.x = this.W + n.img.width / 2;
      }
    }
  }

  handleResize(gameSize) {
    this.W = gameSize.width;
    this.H = gameSize.height;
    this.cameras.main.setSize(this.W, this.H);
    for (const s of this.stars) {
      if (s.img.x > this.W) s.img.x = Phaser.Math.Between(0, this.W);
      if (s.img.y > this.H - 100) s.img.y = Phaser.Math.Between(80, this.H - 100);
    }
    for (const n of this.nebulas) n.img.setPosition(n.fx * this.W, n.fy * this.H);
    if (this.moods) {
      this.moods.red.setPosition(0.14 * this.W, this.H * 0.5);
      this.moods.green.setPosition(0.86 * this.W, this.H * 0.5);
    }
  }
}
