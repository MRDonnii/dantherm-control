// 2.5D Dantherm HCH5 cutaway SVG + relative thermal palette helpers for Studio v3 WebUI.
// Mirrors ha-dantherm-studio-card 1:1 (classic 2.6s bypass, 4-port heat map, filter wear/pulse,
// overlaid motor valve with zoomed pulse range band, and 6 architectural leader lines).

const OPENING = { x: 211, y: 151, width: 692, height: 263 };
const REAR_FADE = { from: 985, to: 1055 };
const CORE_POINTS = "340,262 430,178 610,178 700,262 610,346 430,346";
const CORE_TOP_FACE = "340,262 430,178 446,166 626,166 610,178 430,178";
const CORE_RIGHT_FACE = "610,178 626,166 716,250 700,262";
const CORE_LOWER_FACE = "700,262 716,250 626,334 610,346";

export const ROUTE_SUPPLY = "M1095 175 L950 205 H770 L660 216 L380 308 L295 365 H-180";
export const ROUTE_EXTRACT_CORE = "M-180 205 H336 L660 308 L800 330 L884 365 H950 L1095 335";
export const ROUTE_EXTRACT_BYPASS = "M-180 205 H280 Q294 205 294 220 V372 Q294 388 310 388 H786 Q800 388 800 374 V330 L884 365 H950 L1095 335";

const AIR_PALETTE: [number, number, number, number][] = [
  [0.0, 56, 189, 248],
  [0.25, 14, 165, 233],
  [0.5, 45, 212, 191],
  [0.72, 245, 158, 11],
  [0.9, 249, 115, 22],
  [1.0, 244, 63, 94],
];

export function airRange(temps: (number | null)[]): { lo: number; hi: number } {
  const valid = temps.filter((t): t is number => t !== null && Number.isFinite(t));
  if (!valid.length) return { lo: -5, hi: 30 };
  let lo = Math.min(...valid);
  let hi = Math.max(...valid);
  if (hi - lo < 5) {
    const mid = (lo + hi) / 2;
    lo = mid - 2.5;
    hi = mid + 2.5;
  }
  return { lo, hi };
}

export function airColour(temp: number | null, fallback: string, range: { lo: number; hi: number }): string {
  if (temp === null || !Number.isFinite(temp)) return fallback;
  const share = Math.max(0, Math.min(1, (temp - range.lo) / (range.hi - range.lo || 1)));
  const idx = AIR_PALETTE.findIndex(([at]) => share <= at);
  if (idx <= 0) return `rgb(${AIR_PALETTE[0].slice(1).join(",")})`;
  const [p0, ...a] = AIR_PALETTE[idx - 1];
  const [p1, ...b] = AIR_PALETTE[idx];
  const k = (share - p0) / (p1 - p0 || 1);
  return `rgb(${a.map((c, j) => Math.round(c + (b[j] - c) * k)).join(",")})`;
}

function ductCollar(x: number, y: number, uid: string): string {
  return `<g class="hch-duct-collar" transform="translate(${x} ${y})">
    <path class="hch-duct-pipe" d="M-24 -26 H16 A10 26 0 0 1 16 26 H-24 A10 26 0 0 1 -24 -26 Z" fill="url(#${uid}-ductPipe)"/>
    <ellipse class="hch-duct-rim" cx="-24" cy="0" rx="10" ry="26" fill="url(#${uid}-ductRim)"/>
    <ellipse class="hch-duct-inner" cx="-24" cy="0" rx="6.6" ry="20"/>
  </g>`;
}

function rearDuct(y: number, uid: string): string {
  const r1 = 27;
  const r2 = 22;
  const x1 = 918;
  const x2 = 1098;
  const y2 = y - 24;
  return `<g class="hch-rear-duct" mask="url(#${uid}-rearDuctFade)">
    <path class="hch-rear-duct-body" d="M${x1} ${y - r1} L${x2} ${y2 - r2} A8 ${r2} 0 0 1 ${x2} ${y2 + r2} L${x1} ${y + r1} A10 ${r1} 0 0 1 ${x1} ${y - r1} Z" fill="url(#${uid}-ductPipe)"/>
    <path class="hch-rear-duct-shine" d="M${x1 + 8} ${y - r1 + 7} L${x2 - 4} ${y2 - r2 + 6}"/>
    <path class="hch-rear-duct-shade" d="M${x1 + 8} ${y + r1 - 7} L${x2 - 4} ${y2 + r2 - 6}"/>
    <path class="hch-rear-duct-seam" d="M${x1 + 52} ${y - r1 - 3} A8 24 0 0 1 ${x1 + 52} ${y + r1 - 9}"/>
    <ellipse class="hch-rear-duct-flange" cx="${x1 + 4}" cy="${y}" rx="10" ry="${r1 + 4}" fill="url(#${uid}-ductRim)"/>
  </g>`;
}

function cabinetFastener(x: number, y: number): string {
  return `<g class="hch-cabinet-fastener" transform="translate(${x} ${y})"><circle r="4.3"/><path d="M-2.2 -1.2 L2.2 1.2"/></g>`;
}

function filterCassette(
  x: number,
  y: number,
  angle: number,
  label: string,
  labelX: number,
  labelY: number,
  uid: string,
  side: string,
): string {
  const lines = label.split("\n");
  const pleats = Array.from({ length: 13 }, (_, i) => {
    const py = -42 + i * 7;
    return `<path d="M-14 ${py} L14 ${py + 3}"/>`;
  }).join("");
  const dx = angle > 0 ? 11 : -11;
  const dy = -9;
  const edge = angle > 0 ? 16 : -16;
  const textSvg =
    lines.length === 1
      ? `<text class="hch-part-label" x="${labelX}" y="${labelY}" text-anchor="middle">${label}</text>`
      : `<text class="hch-part-label" x="${labelX}" y="${labelY}" text-anchor="middle">${lines
          .map((l, i) => `<tspan x="${labelX}" dy="${i === 0 ? 0 : 24}">${l}</tspan>`)
          .join("")}</text>`;
  return `<g class="hch-filter hch-filter-${side}" data-zone="filter" style="cursor:pointer">
    <g transform="translate(${x} ${y}) rotate(${angle})">
      <rect class="hch-filter-pulse-halo" x="-21" y="-51" width="42" height="102" rx="7"/>
      <polygon class="filter-face-top" points="-16,-46 ${-16 + dx},${-46 + dy} ${16 + dx},${-46 + dy} 16,-46"/>
      <polygon class="filter-face-side" points="${edge},-46 ${edge + dx},${-46 + dy} ${edge + dx},${46 + dy} ${edge},46"/>
      <rect class="hch-filter-face" x="-16" y="-46" width="32" height="92" rx="3" fill="url(#${uid}-filterMesh)"/>
      <rect class="hch-filter-tint" x="-16" y="-46" width="32" height="92" rx="3"/>
      <g class="hch-filter-pleats">${pleats}</g>
      <circle class="hch-filter-led" cx="0" cy="-37" r="3.4"/>
    </g>
    ${textSvg}
  </g>`;
}

function fanUnit(
  cx: number,
  cy: number,
  label: string,
  cls: string,
  labelX: number,
  labelY: number,
  uid: string,
): string {
  const blades = Array.from({ length: 7 }, (_, i) => {
    const a = (i * 360) / 7;
    return `<path d="M0 -4 C7 -14 17 -19 25 -15 C22 -6 14 -1 4 0 Z" transform="rotate(${a})"/>`;
  }).join("");
  return `<g class="hch-fan" data-zone="fans" style="cursor:pointer" transform="translate(${cx} ${cy})">
    <g transform="rotate(14) scale(0.76 1)">
      <circle class="hch-fan-back" cx="-18" cy="0" r="33"/>
      <path class="hch-fan-drum" d="M-18 -33 L0 -35 A35 35 0 0 1 0 35 L-18 33 A33 33 0 0 0 -18 -33 Z" fill="url(#${uid}-fanDrum)"/>
      <path class="hch-fan-motor" d="M-33 -14 L-19 -17 A17 17 0 0 1 -19 17 L-33 14 A14 14 0 0 1 -33 -14 Z"/>
      <circle class="hch-fan-ring" cx="0" cy="0" r="35"/>
      <circle class="hch-fan-shroud" cx="0" cy="0" r="29"/>
      <circle class="hch-fan-blur" cx="0" cy="0" r="26" fill="url(#${uid}-fanBlur)"/>
      <g class="hch-fan-rotor dt-rotor ${cls}">${blades}<circle class="hch-fan-hub" cx="0" cy="0" r="8"/></g>
      <ellipse class="hch-fan-cap" cx="4" cy="0" rx="11" ry="12" fill="url(#${uid}-fanCap)"/>
      <circle class="hch-fan-cap-centre" cx="5" cy="0" r="4"/>
    </g>
    <text class="hch-part-label" x="${labelX}" y="${labelY}" text-anchor="middle">${label}</text>
  </g>`;
}

function probeDot(x: number, y: number, color: string, label: string, dx: number, dy: number): string {
  return `<g class="hch5s-probe">
    <circle cx="${x}" cy="${y}" r="8.5" fill="${color}" opacity="0.24"/>
    <circle cx="${x}" cy="${y}" r="4.2" fill="${color}" stroke="#ffffff" stroke-width="1.5"/>
    <text class="dt-probe-lbl" x="${x + dx}" y="${y + dy}" fill="${color}" text-anchor="middle">${label}</text>
  </g>`;
}

export function buildHch5StudioSvg(
  uid: string,
  opts: { showAfterheat?: boolean; showWater?: boolean; showBus?: boolean } = {},
): string {
  const showAfterheat = opts.showAfterheat !== false;
  const showWater = opts.showWater !== false;
  const showBus = opts.showBus !== false;
  const { x: ox, y: oy, width: ow, height: oh } = OPENING;

  const corePlates = Array.from({ length: 17 }, (_, i) => {
    const d = -124 + i * 15.5;
    return `<path d="M${352 + d} 166 L${508 + d} 356"/>`;
  }).join("");

  const topPlateEdges = Array.from({ length: 13 }, (_, i) => {
    const px = 442 + i * 14;
    return `<path class="core-plate-edge" d="M${px} 178 L${px + 16} 166"/>`;
  }).join("");

  const piGpio = Array.from({ length: 8 }, (_, i) => `<rect class="pi-gpio" x="${674 + i * 12}" y="447" width="6" height="5" rx="1"/>`).join("");

  return `
<svg class="hch5s-unit-svg" viewBox="-150 80 1210 422" preserveAspectRatio="none" role="img" aria-label="Dantherm HCH5 varmeveksler, bypass, filtre og eftervarmeventil">
  <defs>
    <linearGradient id="${uid}-cabinetFront" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#3c505b"/><stop offset="0.45" stop-color="#263842"/><stop offset="1" stop-color="#15222b"/>
    </linearGradient>
    <linearGradient id="${uid}-cabinetTop" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#617884"/><stop offset="1" stop-color="#334752"/>
    </linearGradient>
    <linearGradient id="${uid}-cabinetSide" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" stop-color="#22333d"/><stop offset="1" stop-color="#0e1a22"/>
    </linearGradient>
    <linearGradient id="${uid}-ductPipe" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#5d7380"/><stop offset="0.35" stop-color="#30434e"/><stop offset="0.8" stop-color="#1b2b34"/><stop offset="1" stop-color="#3a505d"/>
    </linearGradient>
    <linearGradient id="${uid}-ductRim" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#879da9"/><stop offset="0.5" stop-color="#405561"/><stop offset="1" stop-color="#243540"/>
    </linearGradient>
    <linearGradient id="${uid}-coreMetal" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#76858d"/><stop offset="0.5" stop-color="#4d5e67"/><stop offset="1" stop-color="#2d3c44"/>
    </linearGradient>
    <radialGradient id="${uid}-fanBlur">
      <stop offset="0" stop-color="#62c3ff" stop-opacity="0.28"/><stop offset="0.65" stop-color="#62c3ff" stop-opacity="0.1"/><stop offset="1" stop-color="#62c3ff" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="${uid}-fanDrum" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#354d5a"/><stop offset="0.5" stop-color="#162833"/><stop offset="1" stop-color="#283d49"/>
    </linearGradient>
    <radialGradient id="${uid}-fanCap" cx="35%" cy="35%">
      <stop offset="0" stop-color="#87a6b6"/><stop offset="0.6" stop-color="#3b5665"/><stop offset="1" stop-color="#182b36"/>
    </radialGradient>
    <linearGradient id="${uid}-air-supply" x1="1" y1="0" x2="0" y2="1">
      <stop data-grad-stop="sup-0" offset="0%" stop-color="#4abfff"/>
      <stop data-grad-stop="sup-1" offset="48%" stop-color="#6bd2bc"/>
      <stop data-grad-stop="sup-2" offset="74%" stop-color="#fb923c"/>
      <stop data-grad-stop="sup-3" offset="100%" stop-color="#f97316"/>
    </linearGradient>
    <linearGradient id="${uid}-air-extract" x1="0" y1="0" x2="1" y2="1">
      <stop data-grad-stop="ext-0" offset="0%" stop-color="#ff7171"/>
      <stop data-grad-stop="ext-1" offset="45%" stop-color="#ffae5a"/>
      <stop data-grad-stop="ext-2" offset="76%" stop-color="#818cf8"/>
      <stop data-grad-stop="ext-3" offset="100%" stop-color="#4abfff"/>
    </linearGradient>
    <linearGradient id="${uid}-air-bypass" x1="0" y1="0" x2="1" y2="0">
      <stop data-grad-stop="byp-0" offset="0%" stop-color="#ff7171"/>
      <stop data-grad-stop="byp-1" offset="50%" stop-color="#ffae5a"/>
      <stop data-grad-stop="byp-2" offset="100%" stop-color="#ff9345"/>
    </linearGradient>
    <linearGradient id="${uid}-hm-base" x1="0" y1="0.2" x2="1" y2="0.8">
      <stop data-grad-stop="hm-base-l" offset="0%" stop-color="#f43f5e"/>
      <stop data-grad-stop="hm-base-m" offset="48%" stop-color="#f59e0b"/>
      <stop data-grad-stop="hm-base-r" offset="100%" stop-color="#0ea5e9"/>
    </linearGradient>
    <radialGradient id="${uid}-hm-p3" cx="50%" cy="50%" r="55%">
      <stop data-grad-stop="hm-p3" offset="0%" stop-color="#f43f5e" stop-opacity="0.92"/>
      <stop data-grad-stop="hm-p3-mid" offset="58%" stop-color="#f43f5e" stop-opacity="0.35"/>
      <stop data-grad-stop="hm-p3-end" offset="100%" stop-color="#f43f5e" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="${uid}-hm-p1" cx="50%" cy="50%" r="55%">
      <stop data-grad-stop="hm-p1" offset="0%" stop-color="#38bdf8" stop-opacity="0.92"/>
      <stop data-grad-stop="hm-p1-mid" offset="58%" stop-color="#38bdf8" stop-opacity="0.35"/>
      <stop data-grad-stop="hm-p1-end" offset="100%" stop-color="#38bdf8" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="${uid}-hm-p2" cx="50%" cy="50%" r="55%">
      <stop data-grad-stop="hm-p2" offset="0%" stop-color="#fb923c" stop-opacity="0.88"/>
      <stop data-grad-stop="hm-p2-mid" offset="58%" stop-color="#fb923c" stop-opacity="0.32"/>
      <stop data-grad-stop="hm-p2-end" offset="100%" stop-color="#fb923c" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="${uid}-hm-p4" cx="50%" cy="50%" r="55%">
      <stop data-grad-stop="hm-p4" offset="0%" stop-color="#6366f1" stop-opacity="0.88"/>
      <stop data-grad-stop="hm-p4-mid" offset="58%" stop-color="#6366f1" stop-opacity="0.32"/>
      <stop data-grad-stop="hm-p4-end" offset="100%" stop-color="#6366f1" stop-opacity="0"/>
    </radialGradient>
    <pattern id="${uid}-filterMesh" width="8" height="8" patternUnits="userSpaceOnUse">
      <rect width="8" height="8" fill="#1a2d37"/>
      <path d="M0 8L8 0M-2 2L2-2M6 10L10 6" stroke="#aab9c1" stroke-width="1" opacity=".6"/>
    </pattern>
    <linearGradient id="${uid}-rearDuctFadeGradient" gradientUnits="userSpaceOnUse" x1="${REAR_FADE.from}" x2="${REAR_FADE.to}">
      <stop offset="0" stop-color="#fff" stop-opacity="1"/><stop offset="1" stop-color="#fff" stop-opacity="0"/>
    </linearGradient>
    <mask id="${uid}-rearDuctFade" maskUnits="userSpaceOnUse" x="900" y="80" width="170" height="422">
      <rect x="900" y="80" width="170" height="422" fill="url(#${uid}-rearDuctFadeGradient)"/>
    </mask>
    <linearGradient id="${uid}-leftFadeGrad" gradientUnits="userSpaceOnUse" x1="-148" x2="-92">
      <stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset="1" stop-color="#fff" stop-opacity="1"/>
    </linearGradient>
    <mask id="${uid}-leftFadeMask" maskUnits="userSpaceOnUse" x="-150" y="80" width="1210" height="422">
      <rect x="-150" y="80" width="60" height="422" fill="url(#${uid}-leftFadeGrad)"/>
      <rect x="-90" y="80" width="1062" height="422" fill="#fff"/>
      <rect x="972" y="80" width="90" height="422" fill="url(#${uid}-rearDuctFadeGradient)"/>
    </mask>
    <clipPath id="${uid}-coreClip"><polygon points="${CORE_POINTS}"/></clipPath>
    <clipPath id="${uid}-cabinetOpening"><rect x="${ox}" y="${oy}" width="${ow}" height="${oh}" rx="5"/></clipPath>
  </defs>

  <ellipse class="hch-floor-shadow" cx="560" cy="462" rx="370" ry="24"/>
  ${rearDuct(205, uid)}
  ${rearDuct(365, uid)}

  <g class="hch-left-ducts" mask="url(#${uid}-leftFadeMask)">
    <rect x="-180" y="182" width="302" height="46" rx="8" fill="url(#${uid}-ductPipe)" opacity="0.26"/>
    <rect x="-180" y="342" width="302" height="46" rx="8" fill="url(#${uid}-ductPipe)" opacity="0.26"/>
  </g>

  <g class="dt-house-flame" transform="translate(-74, 152)">
    <g class="dt-house-flame-inner">
      <path d="M0,-24 C10,-12 16,-4 16,6 C16,15 9,22 0,22 C-9,22 -16,15 -16,6 C-16,-4 -10,-12 0,-24 Z" fill="#f97316"/>
      <path d="M0,-12 C6,-4 9,1 9,7 C9,12 5,16 0,16 C-5,16 -9,12 -9,7 C-9,1 -6,-4 0,-12 Z" fill="#fde047"/>
    </g>
  </g>

  <g class="hch-unit">
    <polygon class="hch-top-panel" points="195,134 221,115 944,115 918,134" fill="url(#${uid}-cabinetTop)"/>
    <path class="hch-top-fold" d="M222 117 L941 117"/>
    <polygon class="hch-side-panel" points="918,134 944,115 944,415 918,434" fill="url(#${uid}-cabinetSide)"/>
    <path class="hch-side-inset" d="M926 146 V421"/>
    <path class="hch-side-seam" d="M918 134 V434"/>
    <rect class="hch-cabinet" x="195" y="134" width="723" height="300" rx="10" fill="url(#${uid}-cabinetFront)"/>
    <rect class="hch-opening-gasket" x="${ox - 3}" y="${oy - 3}" width="${ow + 6}" height="${oh + 6}" rx="7"/>
    ${cabinetFastener(203, 143)}${cabinetFastener(910, 143)}${cabinetFastener(203, 424)}${cabinetFastener(910, 424)}
    <rect class="hch-inner" x="${ox}" y="${oy}" width="${ow}" height="${oh}" rx="5"/>
    <path class="hch-cavity-edge" d="M${ox + 2} ${oy + 12} H${ox + ow - 2}"/>
    <path class="hch-cavity-rail" d="M222 158 V408 M892 158 V408"/>
    ${ductCollar(184, 205, uid)}
    ${ductCollar(184, 365, uid)}

    <g clip-path="url(#${uid}-cabinetOpening)">
      <rect class="hch-service-box" x="218" y="370" width="90" height="40" rx="4"/>
      <text class="hch-part-label" x="263" y="397" text-anchor="middle">Styring</text>

      <rect class="hch-bypass-channel" x="314" y="373" width="466" height="33" rx="6"/>
      <rect class="hch-bypass-channel-glow" x="314" y="373" width="466" height="33" rx="6"/>
      <text class="hch-channel-label" data-svg-text="bypass_channel_lbl" x="546" y="397" text-anchor="middle">Bypass-kanal</text>

      ${filterCassette(286, 206, 26, "Filter\nudsugning", 290, 286, uid, "extract")}
      ${filterCassette(840, 206, -26, "Filter\nudeluft", 862, 272, uid, "supply")}

      ${fanUnit(770, 212, "Tilluft", "dt-rotor-supply", -14, 70, uid)}
      ${fanUnit(800, 330, "Fraluft", "dt-rotor-extract", -64, 28, uid)}

      <g class="hch-bypass" data-zone="exchanger" style="cursor:pointer">
        <rect class="damper-frame" x="783" y="352" width="34" height="60" rx="4"/>
        <rect class="bypass-blade" x="797" y="357" width="6" height="46" rx="2"/>
        <rect class="bypass-actuator" x="789" y="400" width="22" height="12" rx="2"/>
      </g>

      <g class="hch-exchanger" data-zone="exchanger" style="cursor:pointer">
        <polygon class="core-face-top" points="${CORE_TOP_FACE}"/>
        <polygon class="core-face-side" points="${CORE_RIGHT_FACE}"/>
        <polygon class="core-face-side" points="${CORE_LOWER_FACE}"/>
        ${topPlateEdges}
        <polygon points="${CORE_POINTS}" fill="url(#${uid}-coreMetal)"/>
        <g clip-path="url(#${uid}-coreClip)">
          <g class="hch-heatmap-layer">
            <rect x="340" y="178" width="360" height="168" fill="url(#${uid}-hm-base)" opacity="0.72"/>
            <ellipse cx="418" cy="212" rx="145" ry="102" fill="url(#${uid}-hm-p3)"/>
            <ellipse cx="622" cy="212" rx="145" ry="102" fill="url(#${uid}-hm-p1)"/>
            <ellipse cx="418" cy="312" rx="145" ry="102" fill="url(#${uid}-hm-p2)"/>
            <ellipse cx="622" cy="312" rx="145" ry="102" fill="url(#${uid}-hm-p4)"/>
          </g>
          ${corePlates}
        </g>
        <text class="hch-core-port" x="436" y="210" text-anchor="middle">P3</text>
        <text class="hch-core-port" x="604" y="210" text-anchor="middle">P1</text>
        <text class="hch-core-port" x="436" y="330" text-anchor="middle">P2</text>
        <text class="hch-core-port" x="604" y="330" text-anchor="middle">P4</text>
      </g>

      <g class="dt-hx-frost" transform="translate(520, 200)">
        <g class="dt-hx-frost-inner" stroke="#7dd3fc" stroke-width="2.4" stroke-linecap="round">
          <path d="M0,-12 V12 M-10,-6 L10,6 M10,-6 L-10,6"/>
        </g>
      </g>

      <g class="dt-hx-center-gauge" data-zone="exchanger" transform="translate(520, 262)" style="cursor:pointer">
        <circle cx="0" cy="0" r="72" fill="var(--hch5s-medallion-bg)" stroke="rgba(148,163,184,0.34)" stroke-width="1.8"/>
        <circle cx="0" cy="0" r="61" fill="none" stroke="var(--hch5s-hx-ring-bg)" stroke-width="8"/>
        <circle class="dt-hx-ring" cx="0" cy="0" r="61" fill="none" stroke="#22c55e" stroke-width="8" stroke-linecap="round" stroke-dasharray="0 400" transform="rotate(-90)"/>
        <text class="dt-hx-pct" data-svg-text="hx_eff" x="0" y="3" text-anchor="middle">—%</text>
        <text class="dt-hx-sub" data-svg-text="hx_watts" x="0" y="24" text-anchor="middle">— W</text>
        <text class="dt-hx-micro" data-svg-text="hx_micro" x="0" y="40" text-anchor="middle">GENVINDING</text>
      </g>
    </g>
  </g>

  ${showAfterheat ? `
  <g class="hch-external-coil" transform="translate(57, 365)">
    <g class="hch-coil-backdrop" data-zone="afterheat" style="cursor:pointer">
      <rect class="coil-case" x="-48" y="-66" width="96" height="132" rx="10"/>
      <rect class="coil-duct" x="-48" y="-26" width="96" height="52"/>
      ${showWater ? `
      <g class="coil-pipes">
        <path class="coil-pipe" d="M-24 -52 V-36 H22 V-20 H-22 V-4 H22 V12 H-22 V28 H22 V52"/>
        <circle class="water-port" cx="-24" cy="-52" r="4"/>
        <circle class="water-port" cx="22" cy="52" r="4"/>
      </g>` : `
      <g class="coil-pipes">
        <path class="coil-pipe" d="M-24 -44 L-12 -18 L0 -44 L12 -18 L24 -44"/>
        <path class="coil-pipe" d="M-24 18 L-12 44 L0 18 L12 44 L24 18"/>
      </g>`}
    </g>

    <g class="dt-valve-widget" data-zone="afterheat" style="cursor:pointer">
      <circle class="dt-valve-pulse-ring" cx="0" cy="0" r="56" fill="none" stroke="#fb923c" stroke-width="3.2"/>
      <circle class="dt-valve-body" cx="0" cy="0" r="50" fill="rgba(10, 20, 34, 0.93)" stroke="rgba(148,163,184,0.44)" stroke-width="2.2"/>
      <g class="dt-valve-vane" opacity="0.28">
        <line x1="-26" y1="0" x2="26" y2="0" stroke="#fb923c" stroke-width="8" stroke-linecap="round"/>
      </g>
      <circle cx="0" cy="0" r="42" fill="none" stroke="rgba(148,163,184,0.24)" stroke-width="6.5"/>
      <circle class="dt-valve-band" data-el="valve_band" cx="0" cy="0" r="42" fill="none" stroke="#fbbf24" stroke-width="9.5" stroke-linecap="butt" stroke-dasharray="0 280" stroke-dashoffset="0" transform="rotate(-90)" opacity="0"/>
      <circle class="dt-valve-arc" cx="0" cy="0" r="42" fill="none" stroke="#f97316" stroke-width="6.2" stroke-linecap="round" stroke-dasharray="0 280" transform="rotate(-90)"/>
      <g class="dt-valve-now-wrap" data-el="valve_now_wrap" opacity="0">
        <circle class="dt-valve-now-dot" cx="0" cy="-42" r="5" fill="#ffffff" stroke="#fb923c" stroke-width="2.2"/>
      </g>
      <text class="dt-valve-pct" data-el="valve_pct_txt" data-svg-text="valve_mini" x="0" y="6" text-anchor="middle">—%</text>
      <text class="dt-valve-cap" data-el="valve_cap_txt" data-svg-text="valve_cap" x="0" y="26" text-anchor="middle">VENTIL</text>
    </g>

    <g class="dt-ah-info-pill" data-zone="afterheat" transform="translate(0, 88)" style="cursor:pointer">
      <rect x="-146" y="-18" width="292" height="36" rx="18" fill="rgba(10,20,34,0.94)" stroke="rgba(251,146,60,0.52)" stroke-width="1.6"/>
      <text class="dt-ah-info-txt" data-svg-text="afterheat_info" x="0" y="5.5" text-anchor="middle">—</text>
    </g>

    <g class="dt-frost-shield" data-chart="frost" transform="translate(0, -106)" style="cursor:pointer">
      <rect x="-74" y="0" width="148" height="34" rx="17" fill="rgba(14,165,233,0.95)" stroke="rgba(255,255,255,0.38)" stroke-width="1.4"/>
      <text class="dt-shield-txt" x="0" y="23" text-anchor="middle" data-svg-text="frost_pin">❄ —</text>
    </g>

    <g class="hch-lockout-badge" data-el="lockout_badge" hidden>
      <rect x="-64" y="-26" width="128" height="52" rx="10"/>
      <text x="0" y="-4" text-anchor="middle">Sommerstop</text>
      <text x="0" y="16" text-anchor="middle">ude ≥ 15 °C</text>
    </g>
  </g>` : ""}

  ${showBus ? `
  <g class="hch-wiring">
    <path class="hch-bus-cable" d="M352 434 V470 H662"/>
    <path class="hch-bus-core" d="M352 434 V470 H662"/>
    <rect class="hch-cable-gland" x="344" y="428" width="16" height="12" rx="3"/>
    <circle class="hch-bus-joint" cx="352" cy="470" r="4"/>
    <text class="hch-bus-label" x="602" y="460" text-anchor="middle">RS485 · Bus</text>
    <g class="hch-device hch-hac1-box" data-zone="afterheat" style="cursor:pointer">
      <rect class="device-body" x="372" y="443" width="170" height="52" rx="10"/>
      <text data-svg-text="driver_box_title" x="457" y="466" text-anchor="middle">HAC1 styring</text>
      <text data-svg-text="driver_box_sub" class="device-sub" x="457" y="486" text-anchor="middle">Modbus 0x40</text>
    </g>
    <g class="hch-device hch-pi" data-zone="exchanger" style="cursor:pointer">
      <rect class="pi-board" x="662" y="442" width="194" height="54" rx="8"/>
      ${piGpio}
      <rect class="pi-chip" x="674" y="462" width="24" height="24" rx="3"/>
      <text x="774" y="470" text-anchor="middle">Raspberry Pi</text>
      <text class="device-sub" x="774" y="488" text-anchor="middle">Gateway · RS485</text>
    </g>
  </g>` : ""}

  <g fill="none" stroke-linecap="round" mask="url(#${uid}-leftFadeMask)">
    <path d="${ROUTE_SUPPLY}" stroke="url(#${uid}-air-supply)" stroke-width="24" opacity="0.16"/>
    <path class="hch-fog-route dt-route-core" d="${ROUTE_EXTRACT_CORE}" stroke="url(#${uid}-air-extract)" stroke-width="24" opacity="0.16"/>
    <path class="hch-fog-route dt-route-bypass" d="${ROUTE_EXTRACT_BYPASS}" stroke="url(#${uid}-air-bypass)" stroke-width="24" opacity="0.18"/>
  </g>

  <g class="dt-leaders" fill="none" stroke-linecap="round" stroke-linejoin="round">
    <path d="M24,82 V205" stroke="#c084fc" stroke-width="2.6" stroke-dasharray="5 4" opacity="0.92"/>
    <circle cx="24" cy="84" r="4.2" fill="#c084fc"/>
    ${probeDot(24, 205, "#c084fc", "T3", 28, -32)}

    <path d="M630,82 V106 L646,120 H756 L770,134 V170" stroke="#38bdf8" stroke-width="2.6" stroke-dasharray="5 4" opacity="0.92"/>
    <circle cx="630" cy="84" r="4.2" fill="#38bdf8"/>
    <circle cx="770" cy="170" r="8.5" fill="#38bdf8" opacity="0.24"/>
    <circle cx="770" cy="170" r="4.2" fill="#38bdf8" stroke="#ffffff" stroke-width="1.5"/>

    <path d="M986,82 V194" stroke="#38bdf8" stroke-width="2.6" stroke-dasharray="5 4" opacity="0.92"/>
    <circle cx="986" cy="84" r="4.2" fill="#38bdf8"/>
    ${probeDot(986, 194, "#38bdf8", "T1", -34, -36)}

    <path d="M-84,500 V365" stroke="#f97316" stroke-width="2.6" stroke-dasharray="5 4" opacity="0.94"/>
    <circle cx="-84" cy="498" r="4.2" fill="#f97316"/>
    ${probeDot(-84, 365, "#f97316", showAfterheat ? "T2AH" : "T2", 26, -34)}

    ${showAfterheat ? `
    <path d="M360,500 L146,408 V365" stroke="#14b8a6" stroke-width="2.6" stroke-dasharray="5 4" opacity="0.94"/>
    <circle cx="360" cy="498" r="4.2" fill="#14b8a6"/>
    ${probeDot(146, 365, "#14b8a6", "T2", -4, -34)}` : ""}

    <path d="M986,500 V352" stroke="#818cf8" stroke-width="2.6" stroke-dasharray="5 4" opacity="0.92"/>
    <circle cx="986" cy="498" r="4.2" fill="#818cf8"/>
    ${probeDot(986, 352, "#818cf8", "T4", -34, -32)}
  </g>
</svg>`;
}
