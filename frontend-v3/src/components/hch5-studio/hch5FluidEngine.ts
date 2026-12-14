// High-DPI 60 FPS Canvas fluid & thermal particle engine mapped 1:1 in world coordinates
// to the 2.5D Dantherm HCH5 diagram (viewBox "-150 80 1210 422").

export const STAGE_X = -150;
export const STAGE_Y = 80;
export const STAGE_W = 1210;
export const STAGE_H = 422;

const PTS_SUPPLY: [number, number][] = [
  [1095, 175], [1025, 189], [950, 205], [884, 205], [828, 209], [770, 212],
  [660, 216], [590, 239], [520, 262], [450, 285], [380, 308], [342, 324],
  [316, 352], [278, 365], [164, 365], [105, 365], [57, 365], [-30, 365],
  [-109, 365], [-175, 365],
];

const PTS_EXTRACT_CORE: [number, number][] = [
  [-175, 205], [-60, 205], [30, 205], [164, 205], [262, 205], [322, 205],
  [380, 216], [450, 239], [520, 262], [590, 285], [660, 308], [726, 326],
  [800, 330], [848, 344], [884, 365], [950, 365], [1025, 349], [1095, 335],
];

const PTS_EXTRACT_BYPASS: [number, number][] = [
  [-175, 205], [-60, 205], [30, 205], [164, 205], [262, 205], [284, 211],
  [294, 236], [294, 360], [308, 384], [330, 388], [540, 388], [766, 388],
  [794, 380], [800, 356], [800, 330], [848, 344], [884, 365], [950, 365],
  [1025, 349], [1095, 335],
];

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

interface ArcTable {
  raw: [number, number][];
  dists: number[];
  total: number;
}

function toArcTable(raw: [number, number][]): ArcTable {
  const dists = [0];
  let total = 0;
  for (let i = 1; i < raw.length; i += 1) {
    total += Math.hypot(raw[i][0] - raw[i - 1][0], raw[i][1] - raw[i - 1][1]);
    dists.push(total);
  }
  return { raw, dists, total };
}

function buildSplineTable(pts: [number, number][], stepsPerSeg = 16): ArcTable {
  const raw: [number, number][] = [];
  const n = pts.length;
  for (let i = 0; i < n - 1; i += 1) {
    const p0 = pts[Math.max(0, i - 1)];
    const p1 = pts[i];
    const p2 = pts[i + 1];
    const p3 = pts[Math.min(n - 1, i + 2)];
    for (let s = 0; s < stepsPerSeg; s += 1) {
      const t = s / stepsPerSeg;
      const t2 = t * t;
      const t3 = t2 * t;
      const x =
        0.5 *
        (2 * p1[0] +
          (-p0[0] + p2[0]) * t +
          (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2 +
          (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3);
      const y =
        0.5 *
        (2 * p1[1] +
          (-p0[1] + p2[1]) * t +
          (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2 +
          (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3);
      raw.push([x, y]);
    }
  }
  raw.push(pts[n - 1]);
  return toArcTable(raw);
}

function sampleAt(table: ArcTable, u: number) {
  const target = clamp(u, 0, 1) * table.total;
  const d = table.dists;
  let lo = 0;
  let hi = d.length - 1;
  while (lo < hi - 1) {
    const mid = (lo + hi) >> 1;
    if (d[mid] <= target) lo = mid;
    else hi = mid;
  }
  const span = d[hi] - d[lo] || 1;
  const f = (target - d[lo]) / span;
  const a = table.raw[lo];
  const b = table.raw[hi];
  const x = a[0] + (b[0] - a[0]) * f;
  const y = a[1] + (b[1] - a[1]) * f;
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const len = Math.hypot(dx, dy) || 1;
  return { x, y, nx: -dy / len, ny: dx / len };
}

type Rgb = [number, number, number];
type ColorStop = [number, Rgb];

function parseRgb(str: string, fallback: Rgb = [56, 189, 248]): Rgb {
  const hex = str.match(/^#([0-9a-f]{6})$/i);
  if (hex) {
    const v = parseInt(hex[1], 16);
    return [(v >> 16) & 255, (v >> 8) & 255, v & 255];
  }
  const m = str.match(/(\d+)\D+(\d+)\D+(\d+)/);
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : fallback;
}

function lerpColor(stops: ColorStop[], u: number): Rgb {
  const t = clamp(u, 0, 1);
  if (t <= stops[0][0]) return stops[0][1];
  for (let i = 1; i < stops.length; i += 1) {
    if (t <= stops[i][0]) {
      const [p0, c0] = stops[i - 1];
      const [p1, c1] = stops[i];
      const k = (t - p0) / (p1 - p0 || 1);
      return [
        Math.round(c0[0] + (c1[0] - c0[0]) * k),
        Math.round(c0[1] + (c1[1] - c0[1]) * k),
        Math.round(c0[2] + (c1[2] - c0[2]) * k),
      ];
    }
  }
  return stops[stops.length - 1][1];
}

const SPLINE_SUPPLY = buildSplineTable(PTS_SUPPLY, 16);
const SPLINE_EXT_CORE = buildSplineTable(PTS_EXTRACT_CORE, 16);
const SPLINE_EXT_BYP = buildSplineTable(PTS_EXTRACT_BYPASS, 14);

interface Seed {
  phase: number;
  offset: number;
  freq: number;
  size: number;
  speedMul: number;
}

function makeSeeds(count: number, spread = 8): Seed[] {
  const out: Seed[] = [];
  for (let i = 0; i < count; i += 1) {
    out.push({
      phase: i / count,
      offset: (((i * 37) % 100) / 100 - 0.5) * 2 * spread,
      freq: 2.1 + ((i * 19) % 10) * 0.24,
      size: 1.7 + ((i * 13) % 10) * 0.2,
      speedMul: 0.92 + ((i * 29) % 10) * 0.018,
    });
  }
  return out;
}

const SUPPLY_SEEDS = makeSeeds(42, 7.5);
const EXTRACT_SEEDS = makeSeeds(42, 7.5);

function inCenterMedallion(x: number, y: number): boolean {
  return Math.hypot(x - 520, y - 262) < 74;
}

function inSolidCore(x: number, y: number): boolean {
  if (x < 340 || x > 700 || y < 178 || y > 346) return false;
  const dx = Math.abs(x - 520);
  const dy = Math.abs(y - 262);
  return dy <= 84 && dx <= 180 - dy * 0.95;
}

function inAfterheatCoil(x: number, y: number): boolean {
  return (x >= 7 && x <= 107 && y >= 295 && y <= 435) || Math.hypot(x - 57, y - 365) < 54;
}

export interface Hch5FluidUpdate {
  running?: boolean;
  speed?: number;
  bypassShare?: number;
  xray?: boolean;
  showAfterheat?: boolean;
  lightMode?: boolean;
  colors?: {
    out: string;
    bef: string;
    sup: string;
    ext: string;
    exh: string;
  };
}

export class Hch5FluidEngine {
  private canvas: HTMLCanvasElement;
  private ctx: CanvasRenderingContext2D | null;
  private raf = 0;
  private lastTs = 0;
  private time = 0;
  private visible = true;
  private io: IntersectionObserver | null = null;
  private onVis: () => void;
  private state = {
    running: true,
    speed: 1,
    bypassShare: 0,
    curBypass: 0,
    xray: false,
    showAfterheat: true,
    lightMode: false,
    supplyStops: [[0, [74, 191, 255]], [0.55, [107, 210, 188]], [1, [249, 115, 22]]] as ColorStop[],
    extractStops: [[0, [255, 113, 113]], [0.55, [255, 174, 90]], [1, [129, 140, 248]]] as ColorStop[],
    bypassStops: [[0, [255, 113, 113]], [1, [255, 159, 90]]] as ColorStop[],
  };

  constructor(canvas: HTMLCanvasElement) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d", { alpha: true });
    this.onVis = () => this.syncRunning();
    document.addEventListener("visibilitychange", this.onVis);

    if (typeof IntersectionObserver !== "undefined") {
      this.io = new IntersectionObserver(
        entries => {
          this.visible = entries.some(e => e.isIntersecting);
          this.syncRunning();
        },
        { threshold: 0.05 },
      );
      this.io.observe(canvas);
    }

    this.resize();
    this.syncRunning();
  }

  update(next: Hch5FluidUpdate) {
    const s = this.state;
    if (next.running !== undefined) s.running = Boolean(next.running);
    if (typeof next.speed === "number" && Number.isFinite(next.speed)) s.speed = clamp(next.speed, 0.35, 2.2);
    if (typeof next.bypassShare === "number" && Number.isFinite(next.bypassShare)) s.bypassShare = clamp(next.bypassShare, 0, 1);
    if (next.xray !== undefined) s.xray = Boolean(next.xray);
    if (next.showAfterheat !== undefined) s.showAfterheat = Boolean(next.showAfterheat);
    if (next.lightMode !== undefined) s.lightMode = Boolean(next.lightMode);
    if (next.colors) {
      const c = next.colors;
      s.supplyStops = [
        [0, parseRgb(c.out)],
        [0.42, parseRgb(c.out)],
        [0.68, parseRgb(c.bef)],
        [0.86, parseRgb(c.sup)],
        [1, parseRgb(c.sup)],
      ];
      s.extractStops = [
        [0, parseRgb(c.ext)],
        [0.45, parseRgb(c.ext)],
        [0.75, parseRgb(c.exh)],
        [1, parseRgb(c.exh)],
      ];
      s.bypassStops = [
        [0, parseRgb(c.ext)],
        [1, parseRgb(c.ext)],
      ];
    }
    this.syncRunning();
  }

  private resize() {
    if (!this.ctx) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.round(STAGE_W * dpr);
    const h = Math.round(STAGE_H * dpr);
    if (this.canvas.width !== w || this.canvas.height !== h) {
      this.canvas.width = w;
      this.canvas.height = h;
    }
    this.ctx.setTransform(dpr, 0, 0, dpr, -STAGE_X * dpr, -STAGE_Y * dpr);
  }

  private shouldAnimate(): boolean {
    if (document.hidden || !this.visible) return false;
    if (document.documentElement.classList.contains("motion-paused")) return false;
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches) return false;
    return true;
  }

  private syncRunning() {
    if (this.shouldAnimate()) {
      if (!this.raf) {
        this.lastTs = performance.now();
        this.raf = requestAnimationFrame(ts => this.tick(ts));
      }
    } else {
      if (this.raf) {
        cancelAnimationFrame(this.raf);
        this.raf = 0;
      }
      this.renderFrame();
    }
  }

  private tick(ts: number) {
    const dt = Math.min(0.05, Math.max(0.001, (ts - this.lastTs) / 1000));
    this.lastTs = ts;
    const s = this.state;
    if (s.running) this.time += dt * s.speed;
    s.curBypass += (s.bypassShare - s.curBypass) * Math.min(1, dt * 3.0);
    this.renderFrame();
    if (this.shouldAnimate()) {
      this.raf = requestAnimationFrame(t => this.tick(t));
    } else {
      this.raf = 0;
    }
  }

  private drawAirStream(table: ArcTable, seeds: Seed[], stops: ColorStop[], alphaScale: number, speedFactor: number) {
    if (!this.ctx || alphaScale <= 0.02) return;
    const ctx = this.ctx;
    const t = this.time * speedFactor;
    const s = this.state;
    const maskCore = !s.xray;

    ctx.lineCap = "round";
    for (let i = 0; i < seeds.length; i += 1) {
      const sd = seeds[i];
      const u = (sd.phase + t * sd.speedMul) % 1;
      const tailLen = 0.026 + sd.size * 0.004;
      const u0 = Math.max(0, u - tailLen);
      const uMid = (u0 + u) * 0.5;

      const wave = Math.sin(u * Math.PI * 2 * sd.freq + sd.phase * 14) * 2.4;
      const p0 = sampleAt(table, u0);
      const pm = sampleAt(table, uMid);
      const p1 = sampleAt(table, u);

      const x0 = p0.x + p0.nx * (sd.offset + wave);
      const y0 = p0.y + p0.ny * (sd.offset + wave);
      const xm = pm.x + pm.nx * (sd.offset + wave * 0.7);
      const ym = pm.y + pm.ny * (sd.offset + wave * 0.7);
      const x1 = p1.x + p1.nx * (sd.offset + wave);
      const y1 = p1.y + p1.ny * (sd.offset + wave);

      if (inCenterMedallion(x1, y1) || inCenterMedallion(xm, ym)) continue;
      if (s.showAfterheat && (inAfterheatCoil(x1, y1) || inAfterheatCoil(xm, ym))) continue;
      if (maskCore && (inSolidCore(x1, y1) || inSolidCore(xm, ym))) continue;

      let edgeFade = 1;
      if (x1 < -92) edgeFade = clamp((x1 - -148) / 56, 0, 1);
      else if (x1 > 965) edgeFade = clamp((1055 - x1) / 90, 0, 1);
      if (edgeFade <= 0.03) continue;

      const [r, g, b] = lerpColor(stops, u);
      const a = alphaScale * edgeFade * (s.running ? 0.9 : 0.25);

      const grad = ctx.createLinearGradient(x0, y0, x1, y1);
      grad.addColorStop(0, `rgba(${r},${g},${b},0)`);
      grad.addColorStop(0.55, `rgba(${r},${g},${b},${(a * 0.45).toFixed(3)})`);
      grad.addColorStop(1, `rgba(${r},${g},${b},${(a * 0.96).toFixed(3)})`);

      ctx.strokeStyle = grad;
      ctx.lineWidth = sd.size * 1.45;
      ctx.beginPath();
      ctx.moveTo(x0, y0);
      ctx.quadraticCurveTo(xm, ym, x1, y1);
      ctx.stroke();

      ctx.fillStyle = `rgba(255,255,255,${(a * (s.lightMode ? 0.55 : 0.85)).toFixed(3)})`;
      ctx.beginPath();
      ctx.arc(x1, y1, sd.size * 0.72, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  private renderFrame() {
    if (!this.ctx) return;
    const ctx = this.ctx;
    const s = this.state;
    ctx.clearRect(STAGE_X - 20, STAGE_Y - 20, STAGE_W + 40, STAGE_H + 40);

    ctx.save();
    ctx.globalCompositeOperation = s.lightMode ? "source-over" : "lighter";

    this.drawAirStream(SPLINE_SUPPLY, SUPPLY_SEEDS, s.supplyStops, 0.95, 0.21);

    const coreShare = clamp(1 - s.curBypass, 0, 1);
    const bypShare = clamp(s.curBypass, 0, 1);
    if (coreShare > 0.03) {
      this.drawAirStream(SPLINE_EXT_CORE, EXTRACT_SEEDS, s.extractStops, 0.95 * coreShare, 0.2);
    }
    if (bypShare > 0.03) {
      this.drawAirStream(SPLINE_EXT_BYP, EXTRACT_SEEDS, s.bypassStops, 1.0 * bypShare, 0.22);
    }

    ctx.restore();
  }

  destroy() {
    if (this.raf) cancelAnimationFrame(this.raf);
    this.raf = 0;
    document.removeEventListener("visibilitychange", this.onVis);
    this.io?.disconnect();
    this.io = null;
  }
}
