import type { CSSProperties, KeyboardEvent } from "react";
import { hardwareProfile } from "../hardware";
import {
  fmt,
  fmtInt,
  fmtTemp,
  num,
  str,
  type Dict,
  type InspectorZone,
  type SensorChartKey,
  valveInfo,
  fmtValve,
} from "../types";

interface UnitCutawayProps {
  unit: Dict;
  controller: Dict;
  activeZone: InspectorZone;
  onSelectZone: (zone: InspectorZone) => void;
  onOpenChart: (key: SensorChartKey) => void;
}

function fanSpinDuration(percent: number | null, paused: boolean): string {
  if (paused || percent === null || percent <= 0) return "0s";
  const clamped = Math.max(15, Math.min(100, percent));
  const seconds = 2.0 - ((clamped - 15) / 85) * 1.4;
  return `${seconds.toFixed(2)}s`;
}

function resolveAtticTemp(controller: Dict): number | null {
  const direct = num(controller.attic_temperature);
  if (direct !== null) return direct;
  if (Array.isArray(controller.onewire_sensors)) {
    for (const item of controller.onewire_sensors) {
      if (item && typeof item === "object" && (item as Dict).role === "attic") {
        const s = item as Dict;
        return num(s.temp) ?? num(s.temperature) ?? num(s.value);
      }
    }
  }
  return null;
}

/** Mini bar-chart glyph inside clickable SVG telemetry pills. */
function MiniChartIcon({ x, y, color }: { x: number; y: number; color: string }) {
  return (
    <g transform={`translate(${x}, ${y})`} opacity="0.82" aria-hidden="true">
      <rect x="0" y="5" width="2" height="4" rx="0.6" fill={color} />
      <rect x="3" y="2" width="2" height="7" rx="0.6" fill={color} />
      <rect x="6" y="0" width="2" height="9" rx="0.6" fill={color} />
    </g>
  );
}

/** Detailed centrifugal scroll fan housing + rotating multi-blade impeller. */
function ScrollFan({
  cx,
  cy,
  r,
  duration,
  paused,
  color,
  outletSide,
}: {
  cx: number;
  cy: number;
  r: number;
  duration: string;
  paused: boolean;
  color: string;
  outletSide: "left" | "right";
}) {
  const spinning = !paused && duration !== "0s";
  const isRight = outletSide === "right";
  const spinName = isRight ? "dtFanSpin" : "dtFanSpinCCW";
  const bladeSign = isRight ? 1 : -1;
  const volutePath = isRight
    ? `M ${cx} ${cy - r - 4} L ${cx + r + 8} ${cy - r - 4} L ${cx + r + 8} ${cy - 4} A ${r + 4} ${r + 4} 0 1 1 ${cx} ${cy - r - 4} Z`
    : `M ${cx} ${cy - r - 4} L ${cx - r - 8} ${cy - r - 4} L ${cx - r - 8} ${cy - 4} A ${r + 4} ${r + 4} 0 1 0 ${cx} ${cy - r - 4} Z`;

  return (
    <g>
      <path
        d={volutePath}
        fill="var(--bg-inset)"
        stroke={color}
        strokeWidth="1.4"
        strokeOpacity="0.65"
      />
      <circle
        cx={cx}
        cy={cy}
        r={r}
        fill="var(--unit-chamber-fill)"
        stroke={color}
        strokeWidth="1.2"
        strokeOpacity="0.5"
      />
      <g
        style={{
          transformOrigin: `${cx}px ${cy}px`,
          animation: spinning ? `${spinName} ${duration} linear infinite` : "none",
        }}
      >
        {[0, 45, 90, 135, 180, 225, 270, 315].map(angle => (
          <path
            key={angle}
            d={`M ${cx} ${cy} Q ${cx + bladeSign * r * 0.45} ${cy - r * 0.42} ${cx + bladeSign * r * 0.82} ${cy - r * 0.1}`}
            fill="none"
            stroke={color}
            strokeWidth="1.9"
            strokeLinecap="round"
            transform={`rotate(${angle} ${cx} ${cy})`}
            opacity={paused ? 0.4 : 0.95}
          />
        ))}
        <circle cx={cx} cy={cy} r={3.6} fill={color} />
      </g>
    </g>
  );
}

/** Large, easy-to-read key value tile shown under the desktop diagram. */
function FooterTile({
  label,
  value,
  sub,
  accent,
  onClick,
}: {
  label: string;
  value: string;
  sub?: string;
  accent: string;
  onClick?: () => void;
}) {
  const style = { "--tile-accent": accent } as CSSProperties;
  const body = (
    <>
      <span className="cutaway-tile-label">{label}</span>
      <span className="cutaway-tile-value">{value}</span>
      {sub && <span className="cutaway-tile-sub">{sub}</span>}
    </>
  );
  return onClick ? (
    <button type="button" className="cutaway-tile" style={style} onClick={onClick} aria-label={`Åbn 24-timers graf for ${label}`}>
      {body}
    </button>
  ) : (
    <div className="cutaway-tile" style={style}>
      {body}
    </div>
  );
}

/** Clickable temperature/sensor pill that opens the 24h chart pop-up. */
function ClickableTempPill({
  x,
  y,
  width = 100,
  height = 42,
  label,
  value,
  accent,
  align = "start",
  chartKey,
  onOpenChart,
}: {
  x: number;
  y: number;
  width?: number;
  height?: number;
  label: string;
  value: string;
  accent: string;
  align?: "start" | "middle" | "end";
  chartKey: Exclude<SensorChartKey, null>;
  onOpenChart: (key: SensorChartKey) => void;
}) {
  const rx = align === "start" ? x : align === "end" ? x - width : x - width / 2;
  return (
    <g
      className="temp-pill-hit"
      role="button"
      tabIndex={0}
      aria-label={`Åbn 24-timers graf for ${label}`}
      onClick={e => {
        e.stopPropagation();
        onOpenChart(chartKey);
      }}
      onKeyDown={e => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          e.stopPropagation();
          onOpenChart(chartKey);
        }
      }}
    >
      <rect
        x={rx}
        y={y}
        width={width}
        height={height}
        rx={10}
        fill="var(--bg-surface-solid)"
        stroke={accent}
        strokeOpacity="0.58"
        strokeWidth="1.3"
      />
      <MiniChartIcon x={rx + width - 14} y={y + 6} color={accent} />
      <text
        x={rx + (width - 8) / 2}
        y={y + 14.5}
        textAnchor="middle"
        fontSize="10"
        fontWeight="620"
        fill="var(--text-secondary)"
      >
        {label}
      </text>
      <text
        x={rx + width / 2}
        y={y + 34}
        textAnchor="middle"
        fontSize="15.5"
        fontWeight="720"
        fill="var(--text-primary)"
        style={{ fontVariantNumeric: "tabular-nums" }}
      >
        {value}
      </text>
    </g>
  );
}

/** Pleated air filter cassette (F7 or G4) colored by saturation. */
function PleatedFilter({
  x,
  y,
  width,
  height,
  title,
  badge,
  accent,
  highlighted,
  onSelect,
}: {
  x: number;
  y: number;
  width: number;
  height: number;
  title: string;
  badge: string;
  accent: string;
  highlighted: { stroke: string; strokeWidth: number; strokeOpacity: number };
  onSelect: () => void;
}) {
  const pleatLeft = x + 14;
  const pleatRight = x + width - 14;
  const pleatTop = y + 14;
  const pleatBot = y + height - 30;
  const pleats = 7;
  const step = (pleatRight - pleatLeft) / pleats;
  const zigPoints = Array.from({ length: pleats + 1 }, (_, i) => {
    const px = pleatLeft + i * step;
    const py = i % 2 === 0 ? pleatTop : pleatBot;
    return `${i === 0 ? "M" : "L"} ${px.toFixed(1)} ${py.toFixed(1)}`;
  }).join(" ");

  return (
    <g
      className="zone-hit"
      role="button"
      tabIndex={0}
      aria-label={`${title} (${badge})`}
      onClick={onSelect}
      onKeyDown={(e: KeyboardEvent<SVGGElement>) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelect();
        }
      }}
    >
      <rect
        x={x}
        y={y}
        width={width}
        height={height}
        rx={12}
        fill="var(--unit-chamber-fill)"
        {...highlighted}
      />
      <rect
        x={pleatLeft - 4}
        y={pleatTop - 4}
        width={pleatRight - pleatLeft + 8}
        height={pleatBot - pleatTop + 8}
        rx={5}
        fill={accent}
        fillOpacity="0.09"
        stroke={accent}
        strokeOpacity="0.32"
        strokeWidth="1"
      />
      <path
        d={zigPoints}
        fill="none"
        stroke={accent}
        strokeWidth="2.1"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <text
        x={x + width / 2}
        y={y + height - 16}
        textAnchor="middle"
        fontSize="11.5"
        fontWeight="720"
        fill="var(--text-primary)"
        style={{ fontVariantNumeric: "tabular-nums" }}
      >
        {badge}
      </text>
      <text
        x={x + width / 2}
        y={y + height - 5}
        textAnchor="middle"
        fontSize="8.2"
        fontWeight="640"
        fill="var(--text-muted)"
      >
        {title}
      </text>
    </g>
  );
}

export function UnitCutaway({
  unit,
  controller,
  activeZone,
  onSelectZone,
  onOpenChart,
}: UnitCutawayProps) {
  const outdoorTemp = num(controller.outdoor_temperature) ?? num(unit.outdoor_temp);
  const t2Temp =
    num(controller.corrected_t2_temperature) ??
    num(controller.actual_supply_before_heater_temperature);
  const supplyTemp =
    num(controller.actual_supply_air_temperature) ??
    num(unit.heating_coil_after_temperature) ??
    num(unit.supply_temp);
  const extractTemp = num(controller.extract_temperature) ?? num(unit.extract_temp);
  const exhaustTemp = num(controller.exhaust_temperature) ?? num(unit.exhaust_temp);

  const frostTemp =
    num(controller.actual_afterheat_frost_temperature) ??
    num(unit.heating_coil_frost_temperature);
  const flowTemp = num(unit.flow_temperature) ?? num(controller.flow_temperature);
  const returnTemp = num(unit.return_temperature) ?? num(controller.return_temperature);
  const waterDelta =
    flowTemp !== null && returnTemp !== null
      ? flowTemp - returnTemp
      : num(controller.water_delta_t);
  const atticTemp = resolveAtticTemp(controller);
  const hw = hardwareProfile(controller);
  // Loftrummet er en 1-Wire-føler: vis den, når den måler, eller når der er 1-Wire-følere.
  const showAttic = atticTemp !== null || hw.waterSensors;
  // Genvinding, blæsere, elforbrug og RS485 er der altid.
  const footerTiles = 4 + (hw.waterSensors ? 1 : 0) + (showAttic ? 1 : 0);

  const recoveryPct =
    num(controller.supply_recovery_percent) ?? num(unit.heat_recovery_efficiency);
  const bypassOpen = controller.actual_bypass === true || unit.bypass_active === true;
  const bypassTravel = str(controller.actual_bypass_travel_direction).toLowerCase();
  const bypassStatusText =
    bypassTravel === "opening"
      ? "Åbner…"
      : bypassTravel === "closing"
        ? "Lukker…"
        : bypassOpen
          ? "Bypass ÅBEN"
          : "Bypass lukket";
  const bypassMoving = bypassTravel === "opening" || bypassTravel === "closing";

  const filterSat = num(controller.filter_saturation_percent);
  const filterLife = num(controller.filter_life_percent) ?? num(unit.filter_life_percent);
  const filterLearning = controller.filter_reference_learning === true;

  const supplyPct =
    num(controller.actual_fan_supply_percent) ?? num(unit.fan_supply_percent);
  const supplyRpm =
    num(controller.actual_fan_supply_rpm) ?? num(unit.fan_supply_rpm);
  const extractPct =
    num(controller.actual_fan_extract_percent) ?? num(unit.fan_extract_percent);
  const extractRpm =
    num(controller.actual_fan_extract_rpm) ?? num(unit.fan_extract_rpm);

  const afterheatLevel =
    num(controller.afterheat_level) ?? num(controller.actual_afterheat_level);
  const valve = valveInfo(controller);
  const afterheatValvePct = valve.pct;
  const afterheatW = num(controller.afterheat_power_w);
  const afterheatActive =
    controller.actual_afterheat === true ||
    unit.afterheat_active === true ||
    (afterheatLevel !== null && afterheatLevel > 0);

  const unitPowerW = num(controller.unit_power_w);
  const sfpVal = num(controller.specific_fan_power);
  const rs485Healthy = controller.rs485_healthy !== false;

  const paused =
    controller.standby_active === true || controller.bonfire_active === true;
  const condensing = outdoorTemp !== null && outdoorTemp < 8;

  const avgFanPct =
    supplyPct !== null && extractPct !== null
      ? (supplyPct + extractPct) / 2
      : supplyPct ?? extractPct ?? 45;
  const flowSpeed = Math.max(0.85, Math.min(2.7, 2.6 - (avgFanPct / 100) * 1.75));
  const streamStyle = { "--flow-speed": `${flowSpeed.toFixed(2)}s` } as CSSProperties;
  const streamClass = paused ? "air-stream paused" : "air-stream";
  const waterStreamClass = afterheatActive ? "water-stream" : "water-stream paused";

  const supplyFanDur = fanSpinDuration(supplyPct, paused);
  const extractFanDur = fanSpinDuration(extractPct, paused);

  const co2 = num(controller.max_room_co2) ?? num(unit.co2);
  const indoorRh =
    num(controller.indoor_rh_average) ??
    num(controller.dry_protection_indoor_rh) ??
    num(unit.humidity);

  const zoneProps = (zone: Exclude<InspectorZone, null>, label: string) => ({
    className: "zone-hit",
    role: "button" as const,
    tabIndex: 0,
    "aria-label": label,
    "aria-pressed": activeZone === zone,
    onClick: () => onSelectZone(activeZone === zone ? null : zone),
    onKeyDown: (e: KeyboardEvent<SVGGElement>) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        onSelectZone(activeZone === zone ? null : zone);
      }
    },
  });

  const zoneHighlight = (zone: Exclude<InspectorZone, null>, accent: string) =>
    activeZone === zone
      ? { stroke: accent, strokeWidth: 2.2, strokeOpacity: 0.96 }
      : { stroke: "var(--border-strong)", strokeWidth: 1.1, strokeOpacity: 0.52 };

  const filterBadgeText = filterLearning
    ? "Lærer ref."
    : filterSat !== null
      ? `${Math.round(filterSat)}% mæt.`
      : filterLife !== null
        ? `${Math.round(filterLife)}% rest`
        : "Filter";
  const filterAccent =
    filterSat !== null && filterSat >= 85
      ? "var(--accent-red)"
      : filterSat !== null && filterSat >= 60
        ? "var(--accent-amber)"
        : "var(--accent-teal)";

  const supplyStreamPath = bypassOpen
    ? "M 16 333 L 204 333 C 216 333, 218 220, 224 104 L 440 104 C 452 104, 456 126, 466 126 L 672 126"
    : "M 16 333 L 210 333 C 238 333, 256 294, 281 269 L 383 175 C 408 150, 428 126, 466 126 L 672 126";
  // Uden varmeflade løber indblæsningen lige ind i boligen.
  const supplyPath = hw.afterheat ? supplyStreamPath : supplyStreamPath.replace(/L 672 126$/, "L 806 126");
  const extractStreamPath =
    "M 806 333 L 456 333 C 428 333, 408 294, 383 269 L 281 175 C 256 150, 236 126, 202 126 L 16 126";

  // Shelly'en: zoomet skala (0–30 % osv.), så små åbninger kan ses; HAC1: 0–100 %.
  const valveDrives = valve.controller !== "hac1";
  const valveShown = valveDrives ? valve.effective : afterheatValvePct;
  const valveScale = valveDrives ? valve.zTop : 100;
  const valveFraction = valveShown !== null ? Math.max(0, Math.min(valveScale, valveShown)) / valveScale : 0;
  const valveShownText =
    valve.controller === "starting"
      ? "—"
      : valve.pulse && valve.effective !== null
        ? `≈${fmtValve(valve.effective)}`
        : valveDrives
          ? fmtValve(valve.effective)
          : valve.text;

  return (
    <div className="cutaway-wrap">
      <div className="cutaway-desktop">
        <svg
          viewBox="0 0 920 416"
          className="cutaway-svg"
          role="img"
          aria-label={`Interaktiv teknisk principskitse af Dantherm HCH 5 MK1${hw.afterheat ? (hw.hac1 ? ", HAC 1 eftervarmeflade" : ", eftervarmeflade") : ""}${hw.waterSensors ? " og 1-Wire vandkreds" : ""}`}
        >
        <defs>
          <pattern id="dtGrid" width="24" height="24" patternUnits="userSpaceOnUse">
            <path
              d="M 24 0 L 0 0 0 24"
              fill="none"
              stroke="var(--unit-grid-line)"
              strokeWidth="0.8"
            />
          </pattern>
          <linearGradient id="dtShellGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--unit-shell-fill)" />
            <stop offset="100%" stopColor="var(--unit-chamber-fill)" />
          </linearGradient>
          <linearGradient id="dtExchangerGrad" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0%" stopColor="var(--accent-cyan)" stopOpacity="0.24" />
            <stop offset="50%" stopColor="var(--accent-teal)" stopOpacity="0.18" />
            <stop offset="100%" stopColor="var(--accent-amber)" stopOpacity="0.22" />
          </linearGradient>
          <linearGradient id="dtSupplyStreamGrad" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0%" stopColor="var(--accent-cyan)" />
            <stop offset="55%" stopColor="var(--accent-teal)" />
            <stop offset="100%" stopColor="var(--accent-teal)" />
          </linearGradient>
          <linearGradient id="dtExtractStreamGrad" x1="1" y1="0" x2="0" y2="0">
            <stop offset="0%" stopColor="var(--accent-teal)" />
            <stop offset="55%" stopColor="var(--accent-purple)" />
            <stop offset="100%" stopColor="var(--accent-blue)" />
          </linearGradient>
          <radialGradient id="dtCoilAura" cx="50%" cy="50%" r="55%">
            <stop offset="0%" stopColor="var(--accent-amber)" stopOpacity="0.42" />
            <stop offset="100%" stopColor="var(--accent-amber)" stopOpacity="0" />
          </radialGradient>
        </defs>

        {/* Technical grid backdrop */}
        <rect x="0" y="0" width="920" height="416" rx="16" fill="url(#dtGrid)" />

        {/* Section Header Titles */}
        <text
          x="14"
          y="24"
          fontSize="10"
          fontWeight="680"
          letterSpacing="0.06em"
          fill="var(--text-muted)"
        >
          UDENDØRS
        </text>
        <text
          x="336"
          y="24"
          textAnchor="middle"
          fontSize="10"
          fontWeight="680"
          letterSpacing="0.06em"
          fill="var(--text-muted)"
        >
          DANTHERM HCH 5 MK1 · MODSTRØMSVEKSLER
        </text>
        {hw.afterheat && (
        <text
          x="720"
          y="24"
          textAnchor="middle"
          fontSize="10"
          fontWeight="680"
          letterSpacing="0.06em"
          fill="var(--text-muted)"
        >
          {hw.hac1 ? "HAC 1" : "VARMEFLADE"}{hw.waterSensors ? " + 1-WIRE" : ""}
        </text>
        )}
        <text
          x="856"
          y="24"
          textAnchor="middle"
          fontSize="10"
          fontWeight="680"
          letterSpacing="0.06em"
          fill="var(--text-muted)"
        >
          BOLIG
        </text>

        {/* External Ducts */}
        {/* T1 Outdoor intake duct */}
        <rect
          x="14"
          y="103"
          width="84"
          height="46"
          rx="8"
          fill="var(--unit-chamber-fill)"
          stroke="var(--unit-shell-stroke)"
          strokeWidth="1.4"
        />
        {/* T4 Exhaust out duct */}
        <rect
          x="14"
          y="310"
          width="84"
          height="46"
          rx="8"
          fill="var(--unit-chamber-fill)"
          stroke="var(--unit-shell-stroke)"
          strokeWidth="1.4"
        />
        {/* T2 Bridge duct HCH 5 -> HAC 1 */}
        <rect
          x="574"
          y="103"
          width={hw.afterheat ? 98 : 232}
          height="46"
          fill="var(--unit-chamber-fill)"
          stroke="var(--unit-shell-stroke)"
          strokeWidth="1.4"
        />
        {/* T2AH Supply into house */}
        {hw.afterheat && (
        <rect
          x="766"
          y="103"
          width="40"
          height="46"
          fill="var(--unit-chamber-fill)"
          stroke="var(--unit-shell-stroke)"
          strokeWidth="1.4"
        />
        )}

        {/* T3 Extract from house */}
        <rect
          x="574"
          y="310"
          width="232"
          height="46"
          fill="var(--unit-chamber-fill)"
          stroke="var(--unit-shell-stroke)"
          strokeWidth="1.4"
        />

        {/* Main HCH 5 MK1 Insulated Cabinet */}
        <rect
          x="96"
          y="44"
          width="480"
          height="358"
          rx="22"
          fill="url(#dtShellGrad)"
          stroke="var(--unit-shell-stroke)"
          strokeWidth="2"
        />
        {/* Thermal insulation wall */}
        <rect
          x="103"
          y="51"
          width="466"
          height="344"
          rx="17"
          fill="none"
          stroke="var(--border-strong)"
          strokeWidth="4.5"
          strokeOpacity="0.22"
          strokeDasharray="5 3"
        />
        <rect
          x="107"
          y="55"
          width="458"
          height="336"
          rx="14"
          fill="none"
          stroke="var(--border-subtle)"
          strokeWidth="1"
        />
        {/* Corner cabinet rivets */}
        {[
          [104, 52],
          [568, 52],
          [104, 394],
          [568, 394],
        ].map(([rx, ry], idx) => (
          <circle
            key={idx}
            cx={rx}
            cy={ry}
            r="2.1"
            fill="var(--text-muted)"
            opacity="0.55"
          />
        ))}
        <text
          x="118"
          y="71"
          fontSize="9.5"
          fontWeight="680"
          fill="var(--text-muted)"
          letterSpacing="0.05em"
        >
          KABINET · HCH 5 MK1 · ISOKABINET
        </text>

        {/* Top & bottom plenum partition dividers */}
        <line
          x1="114"
          y1="176"
          x2="204"
          y2="176"
          stroke="var(--border-subtle)"
          strokeWidth="1.2"
          strokeDasharray="3 3"
        />
        <line
          x1="460"
          y1="176"
          x2="564"
          y2="176"
          stroke="var(--border-subtle)"
          strokeWidth="1.2"
          strokeDasharray="3 3"
        />
        <line
          x1="114"
          y1="281"
          x2="204"
          y2="281"
          stroke="var(--border-subtle)"
          strokeWidth="1.2"
          strokeDasharray="3 3"
        />
        <line
          x1="460"
          y1="281"
          x2="564"
          y2="281"
          stroke="var(--border-subtle)"
          strokeWidth="1.2"
          strokeDasharray="3 3"
        />

        {/* Soft glowing base duct streams + animated dashes */}
        <path
          d={supplyPath}
          fill="none"
          stroke="url(#dtSupplyStreamGrad)"
          strokeWidth="10"
          strokeOpacity="0.14"
          strokeLinecap="round"
        />
        <path
          d={supplyPath}
          fill="none"
          stroke="url(#dtSupplyStreamGrad)"
          strokeWidth="3.2"
          strokeLinecap="round"
          className={streamClass}
          style={streamStyle}
        />

        {hw.afterheat && (
        <>
        <path
          d="M 764 126 L 808 126"
          fill="none"
          stroke={afterheatActive ? "var(--accent-amber)" : "var(--accent-teal)"}
          strokeWidth="10"
          strokeOpacity="0.16"
          strokeLinecap="round"
        />
        <path
          d="M 764 126 L 808 126"
          fill="none"
          stroke={afterheatActive ? "var(--accent-amber)" : "var(--accent-teal)"}
          strokeWidth="3.4"
          strokeLinecap="round"
          className={streamClass}
          style={streamStyle}
        />
        </>
        )}

        <path
          d={extractStreamPath}
          fill="none"
          stroke="url(#dtExtractStreamGrad)"
          strokeWidth="10"
          strokeOpacity="0.13"
          strokeLinecap="round"
        />
        <path
          d={extractStreamPath}
          fill="none"
          stroke="url(#dtExtractStreamGrad)"
          strokeWidth="3"
          strokeLinecap="round"
          className={streamClass}
          style={streamStyle}
        />

        {/* Directional airflow arrowheads + moving particles */}
        {/* T1 Udeluft (bottom-left, flowing right into F7 filter) */}
        <polygon points="62,333 54,328 54,338" fill="var(--accent-cyan)" opacity="0.9" />
        {/* T4 Afkast (top-left, flowing left out of unit) */}
        <polygon points="52,126 60,121 60,131" fill="var(--accent-blue)" opacity="0.9" />
        {/* T2 Indblæs before & after HAC 1 (top-right, flowing right into home) */}
        <polygon points="654,126 646,121 646,131" fill="var(--accent-teal)" opacity="0.9" />
        <polygon
          points="794,126 786,121 786,131"
          fill={afterheatActive ? "var(--accent-amber)" : "var(--accent-teal)"}
          opacity="0.9"
        />
        {/* T3 Udsugning (bottom-right, flowing left into G4 filter) */}
        <polygon points="654,333 662,328 662,338" fill="var(--accent-purple)" opacity="0.9" />
        {!paused && (
          <>
            <circle r="2.8" fill="var(--accent-cyan)" opacity="0.92">
              <animateMotion dur={flowSpeed * 2.2 + "s"} repeatCount="indefinite" path={supplyPath} />
            </circle>
            <circle r="2.8" fill="var(--accent-purple)" opacity="0.88">
              <animateMotion dur={flowSpeed * 2.4 + "s"} repeatCount="indefinite" path={extractStreamPath} />
            </circle>
          </>
        )}

        {/* ZONE 1A: INTAKE FILTER (F7, bottom-left before exchanger) */}
        <PleatedFilter
          x={114}
          y={290}
          width={86}
          height={86}
          title="INDBLÆS · F7"
          badge={filterBadgeText}
          accent={filterAccent}
          highlighted={zoneHighlight("filter", filterAccent)}
          onSelect={() => onSelectZone(activeZone === "filter" ? null : "filter")}
        />

        {/* ZONE 1B: EXTRACT FILTER (G4, bottom-right before exchanger) */}
        <PleatedFilter
          x={466}
          y={290}
          width={100}
          height={86}
          title="UDSUG · G4"
          badge={filterBadgeText}
          accent={filterAccent}
          highlighted={zoneHighlight("filter", filterAccent)}
          onSelect={() => onSelectZone(activeZone === "filter" ? null : "filter")}
        />

        {/* ZONE 2: COUNTER-FLOW HEAT EXCHANGER + BYPASS + CONDENSATE PAN */}
        <g {...zoneProps("exchanger", "Modstrømsveksler, bypass-klap og kondensbakke")}>
          <rect
            x="208"
            y="80"
            width="248"
            height="306"
            rx="15"
            fill="var(--unit-chamber-fill)"
            fillOpacity="0.58"
            {...zoneHighlight("exchanger", "var(--accent-teal)")}
          />

          {/* Motorized Bypass Damper Channel */}
          <rect
            x="218"
            y="86"
            width="228"
            height="34"
            rx="8"
            fill="var(--bg-inset)"
            stroke="var(--border-subtle)"
            strokeWidth="1"
          />
          <rect
            x="222"
            y="92"
            width="18"
            height="22"
            rx="4"
            fill="var(--unit-shell-fill)"
            stroke={bypassOpen || bypassMoving ? "var(--accent-cyan)" : "var(--border-strong)"}
            strokeWidth="1.1"
          />
          <line
            x1="240"
            y1="112"
            x2="352"
            y2="112"
            stroke={bypassOpen || bypassMoving ? "var(--accent-cyan)" : "var(--text-muted)"}
            strokeWidth="3.2"
            strokeLinecap="round"
            transform={bypassOpen ? "rotate(-18 240 112)" : undefined}
            style={{ transition: "transform 0.45s ease" }}
          />
          <circle
            cx="240"
            cy="112"
            r="3.8"
            fill={bypassOpen || bypassMoving ? "var(--accent-cyan)" : "var(--text-muted)"}
          />
          <text
            x="438"
            y="107"
            textAnchor="end"
            fontSize="9.5"
            fontWeight="680"
            fill={
              bypassMoving
                ? "var(--accent-amber)"
                : bypassOpen
                  ? "var(--accent-cyan)"
                  : "var(--text-secondary)"
            }
          >
            {bypassStatusText}
          </text>

          {/* Diamond Counter-Flow Core */}
          <polygon
            points="332,128 434,222 332,316 230,222"
            fill="url(#dtExchangerGrad)"
            stroke="var(--accent-teal)"
            strokeOpacity="0.72"
            strokeWidth="1.8"
          />

          {/* Cross-Flow Thermal Plates along BOTH diagonals */}
          {[0.15, 0.3, 0.45, 0.6, 0.75, 0.9].map((f, idx) => {
            const ax1 = 230 + 102 * f;
            const ay1 = 222 - 94 * f;
            const ax2 = 332 + 102 * f;
            const ay2 = 316 - 94 * f;
            const bx1 = 230 + 102 * f;
            const by1 = 222 + 94 * f;
            const bx2 = 332 + 102 * f;
            const by2 = 128 + 94 * f;
            return (
              <g key={idx}>
                <line
                  x1={ax1.toFixed(1)}
                  y1={ay1.toFixed(1)}
                  x2={ax2.toFixed(1)}
                  y2={ay2.toFixed(1)}
                  stroke="var(--accent-purple)"
                  strokeOpacity="0.22"
                  strokeWidth="1.1"
                />
                <line
                  x1={bx1.toFixed(1)}
                  y1={by1.toFixed(1)}
                  x2={bx2.toFixed(1)}
                  y2={by2.toFixed(1)}
                  stroke={idx < 3 ? "var(--accent-cyan)" : "var(--accent-teal)"}
                  strokeOpacity="0.26"
                  strokeWidth="1.15"
                />
              </g>
            );
          })}

          {/* Clickable Center Recovery Pill */}
          <g
            className="temp-pill-hit"
            role="button"
            tabIndex={0}
            aria-label="Åbn 24-timers graf for varmegenvinding"
            onClick={e => {
              e.stopPropagation();
              onOpenChart("recovery");
            }}
            onKeyDown={e => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                e.stopPropagation();
                onOpenChart("recovery");
              }
            }}
          >
            <rect
              x="277"
              y="199"
              width="110"
              height="46"
              rx="11"
              fill="var(--bg-surface-solid)"
              stroke="var(--accent-teal)"
              strokeOpacity="0.68"
              strokeWidth="1.4"
            />
            <MiniChartIcon x={371} y={206} color="var(--accent-teal)" />
            <text
              x="328"
              y="216"
              textAnchor="middle"
              fontSize="10"
              fontWeight="650"
              fill="var(--text-secondary)"
            >
              GENVINDING
            </text>
            <text
              x="332"
              y="236"
              textAnchor="middle"
              fontSize="17"
              fontWeight="750"
              fill="var(--accent-teal)"
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {fmtInt(recoveryPct, "%")}
            </text>
          </g>

          {/* Condensate Drain Pan + Animated Drop when outdoor < 8°C */}
          <path
            d="M 252 332 L 262 348 L 402 348 L 412 332"
            fill="none"
            stroke={condensing ? "var(--accent-blue)" : "var(--border-strong)"}
            strokeWidth="2"
            strokeLinejoin="round"
          />
          <line
            x1="332"
            y1="348"
            x2="332"
            y2="362"
            stroke={condensing ? "var(--accent-blue)" : "var(--border-strong)"}
            strokeWidth="3"
            strokeLinecap="round"
          />
          {condensing && (
            <>
              <rect
                x="265"
                y="343"
                width="134"
                height="4"
                rx="2"
                fill="var(--accent-blue)"
                fillOpacity="0.45"
              />
              <circle cx="332" cy="322" r="2.6" fill="var(--accent-cyan)">
                <animate
                  attributeName="cy"
                  values="320;343;343"
                  dur="2.1s"
                  repeatCount="indefinite"
                />
                <animate
                  attributeName="opacity"
                  values="0;1;0"
                  dur="2.1s"
                  repeatCount="indefinite"
                />
              </circle>
            </>
          )}
          <text
            x="332"
            y="376"
            textAnchor="middle"
            fontSize="8.5"
            fontWeight="620"
            fill={condensing ? "var(--accent-blue)" : "var(--text-muted)"}
          >
            {condensing ? "Kondensafledning aktiv (< 8 °C)" : "Kondensbakke (tør)"}
          </text>
        </g>

        {/* ZONE 3: FANS (Supply top-right + Extract bottom-left) */}
        <g {...zoneProps("fans", "Indblæsnings- og udsugningsblæser")}>
          {/* Supply scroll fan box */}
          <rect
            x="466"
            y="84"
            width="100"
            height="86"
            rx="12"
            fill="var(--unit-chamber-fill)"
            {...zoneHighlight("fans", "var(--accent-blue)")}
          />
          <ScrollFan
            cx={490}
            cy={127}
            r={17}
            duration={supplyFanDur}
            paused={paused}
            color="var(--accent-blue)"
            outletSide="right"
          />
          <g
            className="temp-pill-hit"
            role="button"
            tabIndex={0}
            aria-label="Åbn 24-timers graf for blæserhastighed"
            onClick={e => {
              e.stopPropagation();
              onOpenChart("fans");
            }}
            onKeyDown={e => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                e.stopPropagation();
                onOpenChart("fans");
              }
            }}
          >
            <rect
              x="518"
              y="93"
              width="44"
              height="68"
              rx="8"
              fill="var(--bg-surface-solid)"
              stroke="var(--accent-blue)"
              strokeOpacity="0.38"
              strokeWidth="1"
            />
            <text x="540" y="107" textAnchor="middle" fontSize="8.5" fontWeight="650" fill="var(--text-secondary)">
              Indblæs
            </text>
            <text
              x="540"
              y="126"
              textAnchor="middle"
              fontSize="13.5"
              fontWeight="730"
              fill="var(--text-primary)"
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {fmtInt(supplyPct, "%")}
            </text>
            <text
              x="540"
              y="141"
              textAnchor="middle"
              fontSize="8.2"
              fontWeight="600"
              fill="var(--text-muted)"
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {fmtInt(supplyRpm)}
            </text>
            <text x="540" y="152" textAnchor="middle" fontSize="7.5" fill="var(--text-muted)">
              rpm
            </text>
          </g>

          {/* Extract scroll fan box (top-left, exhausting out to T4 Afkast) */}
          <rect
            x="112"
            y="84"
            width="90"
            height="86"
            rx="12"
            fill="var(--unit-chamber-fill)"
            {...zoneHighlight("fans", "var(--accent-purple)")}
          />
          <ScrollFan
            cx={140}
            cy={127}
            r={16}
            duration={extractFanDur}
            paused={paused}
            color="var(--accent-purple)"
            outletSide="left"
          />
          <g
            className="temp-pill-hit"
            role="button"
            tabIndex={0}
            aria-label="Åbn 24-timers graf for blæserhastighed"
            onClick={e => {
              e.stopPropagation();
              onOpenChart("fans");
            }}
            onKeyDown={e => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                e.stopPropagation();
                onOpenChart("fans");
              }
            }}
          >
            <rect
              x="162"
              y="93"
              width="36"
              height="68"
              rx="8"
              fill="var(--bg-surface-solid)"
              stroke="var(--accent-purple)"
              strokeOpacity="0.38"
              strokeWidth="1"
            />
            <text x="180" y="107" textAnchor="middle" fontSize="8" fontWeight="650" fill="var(--text-secondary)">
              Udsug
            </text>
            <text
              x="180"
              y="125"
              textAnchor="middle"
              fontSize="13"
              fontWeight="730"
              fill="var(--text-primary)"
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {fmtInt(extractPct, "%")}
            </text>
            <text
              x="180"
              y="140"
              textAnchor="middle"
              fontSize="8"
              fontWeight="600"
              fill="var(--text-muted)"
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {fmtInt(extractRpm)}
            </text>
            <text x="180" y="151" textAnchor="middle" fontSize="7.3" fill="var(--text-muted)">
              rpm
            </text>
          </g>
        </g>

        {hw.afterheat && (
        <>
        {/* 1-WIRE T2 Probe between HCH 5 and HAC 1 */}
        <line
          x1="623"
          y1="126"
          x2="623"
          y2="165"
          stroke="var(--accent-cyan)"
          strokeOpacity="0.7"
          strokeDasharray="2 2"
          strokeWidth="1.2"
        />
        <circle cx="623" cy="126" r="4" fill="var(--accent-cyan)" />
        <ClickableTempPill
          x={623}
          y={165}
          width={88}
          height={42}
          label="T2 Før flade"
          value={fmtTemp(t2Temp)}
          accent="var(--accent-cyan)"
          align="middle"
          chartKey="beforeHeater"
          onOpenChart={onOpenChart}
        />
        </>
        )}

        {hw.hac1 && (
        <>
        {/* T-frost water-side sensor pill (cleanly routed outside water box & pipes) */}
        <path
          d="M 667 228 L 667 182 L 682 182 L 682 164"
          fill="none"
          stroke="var(--accent-blue)"
          strokeOpacity="0.65"
          strokeDasharray="3 2"
          strokeWidth="1.2"
        />
        <circle cx="682" cy="164" r="3.4" fill="var(--accent-blue)" />
        <ClickableTempPill
          x={623}
          y={218}
          width={88}
          height={42}
          label="T-frost Vand"
          value={fmtTemp(frostTemp)}
          accent="var(--accent-blue)"
          align="middle"
          chartKey="frost"
          onOpenChart={onOpenChart}
        />
        </>
        )}

        {hw.afterheat && (
        <>
        {/* ZONE 4: HAC 1 AFTERHEAT COIL + 0-10V ACTUATOR VALVE */}
        <g {...zoneProps("afterheat", "Eftervarmeflade HAC 1 og 0-10V ventil")}>
          {/* Motorized 0-10V valve actuator mounted on top */}
          <rect
            x="678"
            y="36"
            width="84"
            height="48"
            rx="9"
            fill="var(--bg-surface-solid)"
            stroke={afterheatActive ? "var(--accent-amber)" : "var(--border-strong)"}
            strokeWidth="1.2"
          />
          <text
            x="720"
            y="50"
            textAnchor="middle"
            fontSize="8.5"
            fontWeight="680"
            fill="var(--text-secondary)"
          >
            0-10V AKTUATOR
          </text>
          <text
            x="720"
            y="64"
            textAnchor="middle"
            fontSize="10.5"
            fontWeight="720"
            fill={afterheatActive ? "var(--accent-amber)" : "var(--text-primary)"}
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {valveDrives || afterheatValvePct !== null ? `Ventil ${valveShownText}` : "Passiv"}
          </text>
          {/* Valve opening bar 0..100% */}
          <rect
            x="688"
            y="71"
            width="64"
            height="6"
            rx="3"
            fill="var(--bg-inset)"
            stroke="var(--border-subtle)"
            strokeWidth="0.8"
          />
          <rect
            x="688"
            y="71"
            width={Math.max(valveFraction > 0 ? 4 : 0, 64 * valveFraction)}
            height="6"
            rx="3"
            fill={afterheatActive ? "var(--accent-amber)" : "var(--accent-teal)"}
          />
          {valve.pulse && (
            <rect
              x={688 + 64 * Math.min(1, valve.pulse.low / valveScale)}
              y="71"
              width={Math.max(1.5, 64 * (Math.min(1, valve.pulse.high / valveScale) - Math.min(1, valve.pulse.low / valveScale)))}
              height="6"
              fill="none"
              stroke="var(--accent-teal)"
              strokeWidth="1"
              strokeDasharray="2 1.5"
            >
              <title>{`Korte varmestød: skifter ${Math.round(valve.pulse.low)}–${Math.round(valve.pulse.high)} %`}</title>
            </rect>
          )}
          {/* Valve stem down into coil */}
          <line
            x1="720"
            y1="84"
            x2="720"
            y2="92"
            stroke="var(--border-strong)"
            strokeWidth="2.5"
          />

          {/* Main coil body */}
          <rect
            x="670"
            y="90"
            width="98"
            height="78"
            rx="13"
            fill="var(--unit-chamber-fill)"
            {...zoneHighlight("afterheat", "var(--accent-amber)")}
          />
          {afterheatActive && (
            <rect
              x="674"
              y="94"
              width="90"
              height="70"
              rx="10"
              fill="url(#dtCoilAura)"
              className="coil-glow-active"
            />
          )}
          <text
            x="719"
            y="104"
            textAnchor="middle"
            fontSize="8.5"
            fontWeight="700"
            fill="var(--text-secondary)"
          >
            {hw.hac1 ? "HAC 1 FLADE" : "VARMEFLADE"}
          </text>
          {/* Copper-tube finned coil */}
          {[0, 1, 2, 3, 4, 5, 6].map(i => (
            <rect
              key={i}
              x={682 + i * 11}
              y={109}
              width="5"
              height="36"
              rx="2"
              fill={afterheatActive ? "var(--accent-amber)" : "var(--accent-orange)"}
              fillOpacity={afterheatActive ? 0.88 : 0.34}
            />
          ))}
          <path
            d="M 684 116 L 754 116 M 684 127 L 754 127 M 684 138 L 754 138"
            stroke={afterheatActive ? "var(--accent-orange)" : "var(--text-muted)"}
            strokeOpacity={afterheatActive ? 0.8 : 0.38}
            strokeWidth="1.4"
          />
          <text
            x="719"
            y="160"
            textAnchor="middle"
            fontSize="9.5"
            fontWeight="700"
            fill={afterheatActive ? "var(--accent-amber)" : "var(--text-muted)"}
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {afterheatW !== null ? `${Math.round(afterheatW)} W` : afterheatActive ? "Aktiv" : "Standby"}
          </text>
        </g>
        </>
        )}

        {hw.waterSensors && (
        <>
        {/* ZONE 5: 1-WIRE WATER LOOP (clean pipes between y=168 and y=198, ZERO text crossings) */}
        <g {...zoneProps("water", "1-Wire vandkreds fremløb, retur og afkøling")}>
          {/* Orange flow riser UP into coil */}
          <line
            x1="702"
            y1="168"
            x2="702"
            y2="198"
            stroke="var(--accent-orange)"
            strokeWidth="3.5"
            strokeLinecap="round"
          />
          <line
            x1="702"
            y1="198"
            x2="702"
            y2="168"
            stroke="#fff"
            strokeOpacity="0.55"
            strokeWidth="1.4"
            className={waterStreamClass}
          />
          <polygon points="702,170 698,178 706,178" fill="var(--accent-orange)" />

          {/* Blue return riser DOWN out of coil + Danfoss RLV 15 symbol */}
          <line
            x1="740"
            y1="168"
            x2="740"
            y2="198"
            stroke="var(--accent-blue)"
            strokeWidth="3.5"
            strokeLinecap="round"
          />
          <line
            x1="740"
            y1="168"
            x2="740"
            y2="198"
            stroke="#fff"
            strokeOpacity="0.55"
            strokeWidth="1.4"
            className={waterStreamClass}
          />
          <polygon points="740,196 736,188 744,188" fill="var(--accent-blue)" />

          {/* Danfoss RLV 15 lockshield symbol on return pipe */}
          <polygon
            points="734,178 746,178 734,186 746,186"
            fill="var(--bg-surface-solid)"
            stroke="var(--accent-blue)"
            strokeWidth="1.2"
          />
          <text x="750" y="185" fontSize="7.5" fontWeight="680" fill="var(--accent-blue)">
            RLV 15
          </text>

          {/* 1-Wire Water Loop Box */}
          <rect
            x="674"
            y="198"
            width="124"
            height="102"
            rx="12"
            fill="var(--unit-chamber-fill)"
            {...zoneHighlight("water", "var(--accent-orange)")}
          />
          <text
            x="736"
            y="212"
            textAnchor="middle"
            fontSize="8.5"
            fontWeight="680"
            fill="var(--text-muted)"
          >
            1-WIRE VANDKREDS
          </text>

          {/* Clickable Fremløb row */}
          <g
            className="temp-pill-hit"
            role="button"
            tabIndex={0}
            aria-label="Åbn 24-timers graf for fremløbstemperatur"
            onClick={e => {
              e.stopPropagation();
              onOpenChart("flowWater");
            }}
            onKeyDown={e => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                e.stopPropagation();
                onOpenChart("flowWater");
              }
            }}
          >
            <rect
              x="680"
              y="218"
              width="112"
              height="23"
              rx="6"
              fill="var(--bg-surface-solid)"
              stroke="var(--accent-orange)"
              strokeOpacity="0.45"
              strokeWidth="1"
            />
            <text x="687" y="233" fontSize="9.8" fontWeight="650" fill="var(--accent-orange)">
              Fremløb
            </text>
            <text
              x="772"
              y="233"
              textAnchor="end"
              fontSize="11.5"
              fontWeight="720"
              fill="var(--text-primary)"
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {fmtTemp(flowTemp)}
            </text>
            <MiniChartIcon x={778} y={225} color="var(--accent-orange)" />
          </g>

          {/* Clickable Retur row */}
          <g
            className="temp-pill-hit"
            role="button"
            tabIndex={0}
            aria-label="Åbn 24-timers graf for returtemperatur"
            onClick={e => {
              e.stopPropagation();
              onOpenChart("returnWater");
            }}
            onKeyDown={e => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                e.stopPropagation();
                onOpenChart("returnWater");
              }
            }}
          >
            <rect
              x="680"
              y="245"
              width="112"
              height="23"
              rx="6"
              fill="var(--bg-surface-solid)"
              stroke="var(--accent-blue)"
              strokeOpacity="0.45"
              strokeWidth="1"
            />
            <text x="687" y="260" fontSize="9.8" fontWeight="650" fill="var(--accent-blue)">
              Retur
            </text>
            <text
              x="772"
              y="260"
              textAnchor="end"
              fontSize="11.5"
              fontWeight="720"
              fill="var(--text-primary)"
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {fmtTemp(returnTemp)}
            </text>
            <MiniChartIcon x={778} y={252} color="var(--accent-blue)" />
          </g>

          {/* Clickable ΔT Afkøling row */}
          <g
            className="temp-pill-hit"
            role="button"
            tabIndex={0}
            aria-label="Åbn 24-timers graf for vandafkøling ΔT"
            onClick={e => {
              e.stopPropagation();
              onOpenChart("waterDelta");
            }}
            onKeyDown={e => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                e.stopPropagation();
                onOpenChart("waterDelta");
              }
            }}
          >
            <rect
              x="680"
              y="272"
              width="112"
              height="23"
              rx="6"
              fill="var(--bg-surface-solid)"
              stroke="var(--accent-teal)"
              strokeOpacity="0.45"
              strokeWidth="1"
            />
            <text x="687" y="287" fontSize="9.8" fontWeight="650" fill="var(--accent-teal)">
              ΔT Afkøl.
            </text>
            <text
              x="772"
              y="287"
              textAnchor="end"
              fontSize="11.5"
              fontWeight="720"
              fill="var(--text-primary)"
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {waterDelta !== null ? `${fmt(waterDelta, 1)} K` : "—"}
            </text>
            <MiniChartIcon x={778} y={279} color="var(--accent-teal)" />
          </g>
        </g>
        </>
        )}

        {/* ZONE 6: INDOOR / HOUSE */}
        <g {...zoneProps("indoor", "Indeklima og rum i boligen")}>
          <rect
            x="806"
            y="90"
            width="102"
            height="286"
            rx="16"
            fill="var(--unit-chamber-fill)"
            {...zoneHighlight("indoor", "var(--accent-teal)")}
          />
          <path
            d="M 829 194 L 857 170 L 885 194"
            fill="none"
            stroke="var(--accent-teal)"
            strokeWidth="2.1"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <text
            x="857"
            y="212"
            textAnchor="middle"
            fontSize="10"
            fontWeight="720"
            fill="var(--text-primary)"
          >
            BOLIG
          </text>

          {/* Clickable CO2 / RH indoor pill */}
          <g
            className="temp-pill-hit"
            role="button"
            tabIndex={0}
            aria-label="Åbn 24-timers graf for bolig CO₂ og fugt"
            onClick={e => {
              e.stopPropagation();
              onOpenChart("indoor");
            }}
            onKeyDown={e => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                e.stopPropagation();
                onOpenChart("indoor");
              }
            }}
          >
            <rect
              x="814"
              y="222"
              width="86"
              height="48"
              rx="10"
              fill="var(--bg-surface-solid)"
              stroke="var(--accent-teal)"
              strokeOpacity="0.55"
              strokeWidth="1.2"
            />
            <MiniChartIcon x={886} y={228} color="var(--accent-teal)" />
            <text
              x="854"
              y="241"
              textAnchor="middle"
              fontSize="13"
              fontWeight="730"
              fill="var(--accent-teal)"
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {fmtInt(co2, "ppm")}
            </text>
            <text
              x="857"
              y="259"
              textAnchor="middle"
              fontSize="10"
              fontWeight="640"
              fill="var(--text-secondary)"
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              RH {fmtInt(indoorRh, "%")}
            </text>
          </g>
        </g>

        {/* 4 Outer Port Clickable Temperature Pills */}
        <ClickableTempPill
          x={6}
          y={50}
          width={88}
          height={42}
          label="T4 Afkast"
          value={fmtTemp(exhaustTemp)}
          accent="var(--accent-blue)"
          align="start"
          chartKey="exhaust"
          onOpenChart={onOpenChart}
        />
        <ClickableTempPill
          x={6}
          y={366}
          width={88}
          height={42}
          label="T1 Udeluft"
          value={fmtTemp(outdoorTemp)}
          accent="var(--accent-cyan)"
          align="start"
          chartKey="outdoor"
          onOpenChart={onOpenChart}
        />
        <ClickableTempPill
          x={908}
          y={36}
          width={116}
          height={44}
          label="Indblæsning"
          value={fmtTemp(supplyTemp)}
          accent={afterheatActive ? "var(--accent-amber)" : "var(--accent-teal)"}
          align="end"
          chartKey="afterHeater"
          onOpenChart={onOpenChart}
        />
        <ClickableTempPill
          x={798}
          y={366}
          width={112}
          height={42}
          label="T3 Udsugning"
          value={fmtTemp(extractTemp)}
          accent="var(--accent-purple)"
          align="end"
          chartKey="extract"
          onOpenChart={onOpenChart}
        />

        {/* Paused banner overlay if standby or bonfire */}
        {paused && (
          <g>
            <rect
              x="442"
              y="60"
              width="122"
              height="22"
              rx="11"
              fill="var(--accent-amber-soft)"
              stroke="var(--accent-amber)"
              strokeWidth="1.2"
            />
            <text
              x="503"
              y="74.5"
              textAnchor="middle"
              fontSize="9.5"
              fontWeight="720"
              fill="var(--accent-amber)"
            >
              {controller.bonfire_active === true ? "BÅLSTOP AKTIV" : "STANDBY AKTIV"}
            </text>
          </g>
        )}

      </svg>
      <div className="cutaway-footer" aria-label="Nøgletal i stor skrift">
        <div className={`cutaway-footer-grid tiles-${footerTiles}`}>
          <FooterTile
            label="Genvinding"
            value={fmtInt(recoveryPct, "%")}
            sub={bypassStatusText}
            accent="var(--accent-teal)"
            onClick={() => onOpenChart("recovery")}
          />
          <FooterTile
            label="Blæsere ind / ud"
            value={`${fmtInt(supplyPct)} / ${fmtInt(extractPct, "%")}`}
            sub={
              controller.actual_unit_frost_protection === true
                ? "Frostsikring skruer ned for tilluften"
                : supplyRpm !== null || extractRpm !== null ? `${fmtInt(supplyRpm)} / ${fmtInt(extractRpm, "rpm")}` : undefined
            }
            accent="var(--accent-purple)"
            onClick={() => onOpenChart("fans")}
          />
          {hw.waterSensors && (
          <FooterTile
            label="Vand afkøling"
            value={waterDelta !== null ? `${fmt(waterDelta, 1)} K` : "—"}
            sub={`Frem ${fmtTemp(flowTemp)} · Retur ${fmtTemp(returnTemp)}`}
            accent="var(--accent-amber)"
            onClick={() => onOpenChart("waterDelta")}
          />
          )}
          {showAttic && (
          <FooterTile
            label="Loftrum"
            value={fmtTemp(atticTemp)}
            sub="1-Wire føler"
            accent="var(--accent-cyan)"
          />
          )}
          <FooterTile
            label="Elforbrug"
            value={fmtInt(unitPowerW, "W")}
            sub={`SFP ${sfpVal !== null ? fmtInt(sfpVal, "J/m³") : "—"}`}
            accent="var(--accent-blue)"
          />
          <div className={`cutaway-tile cutaway-bus${rs485Healthy ? "" : " warn"}`}>
            <span className="cutaway-tile-label">{rs485Healthy ? "RS485 · Aktiv" : "RS485 · Tjek bus"}</span>
            <span className="cutaway-bus-line" aria-hidden="true">
              <b>HCH 5</b><i />{hw.hac1 && (<><b>HAC 1</b><i /></>)}<b>Pi</b>
            </span>
          </div>
        </div>
      </div>
      </div>

      {/* MOBILE TWO-CARD VIEW (<= 720px) */}
      <div className="cutaway-mobile">
        {/* Card 1: HCH 5 MK1 Ventilation & Counter-Flow Exchanger */}
        <div className="mobile-subcard">
          <div className="mobile-subcard-head">
            <span>1 · Dantherm HCH 5 MK1 · Veksler</span>
            <span style={{ color: bypassOpen ? "var(--accent-cyan)" : "var(--text-muted)" }}>
              {bypassStatusText}
            </span>
          </div>
          <svg
            viewBox="90 38 496 372"
            className="cutaway-svg"
            role="img"
            aria-label="Mobil-oversigt af Dantherm HCH 5 MK1 veksler, filtre og blæsere"
          >
            <rect
              x="96"
              y="44"
              width="480"
              height="358"
              rx="20"
              fill="var(--unit-shell-fill)"
              stroke="var(--unit-shell-stroke)"
              strokeWidth="2"
            />
            <rect
              x="105"
              y="53"
              width="462"
              height="340"
              rx="15"
              fill="none"
              stroke="var(--border-subtle)"
              strokeWidth="1.2"
              strokeDasharray="5 3"
            />
            <path
              d={
                bypassOpen
                  ? "M 96 333 L 204 333 C 216 333, 218 220, 224 104 L 440 104 C 452 104, 456 126, 466 126 L 576 126"
                  : "M 96 333 L 210 333 C 238 333, 256 294, 281 269 L 383 175 C 408 150, 428 126, 466 126 L 576 126"
              }
              fill="none"
              stroke="var(--accent-cyan)"
              strokeWidth="4"
              strokeLinecap="round"
              className={streamClass}
              style={streamStyle}
            />
            <path
              d="M 576 333 L 456 333 C 428 333, 408 294, 383 269 L 281 175 C 256 150, 236 126, 202 126 L 96 126"
              fill="none"
              stroke="var(--accent-purple)"
              strokeWidth="3.8"
              strokeLinecap="round"
              className={streamClass}
              style={streamStyle}
            />
            <PleatedFilter
              x={114}
              y={290}
              width={86}
              height={86}
              title="INDBLÆS · F7"
              badge={filterBadgeText}
              accent={filterAccent}
              highlighted={zoneHighlight("filter", filterAccent)}
              onSelect={() => onSelectZone(activeZone === "filter" ? null : "filter")}
            />
            <PleatedFilter
              x={466}
              y={290}
              width={100}
              height={86}
              title="UDSUG · G4"
              badge={filterBadgeText}
              accent={filterAccent}
              highlighted={zoneHighlight("filter", filterAccent)}
              onSelect={() => onSelectZone(activeZone === "filter" ? null : "filter")}
            />
            <g {...zoneProps("exchanger", "Modstrømsveksler og bypass")}>
              <polygon
                points="332,128 434,222 332,316 230,222"
                fill="var(--unit-chamber-fill)"
                stroke="var(--accent-teal)"
                strokeWidth="2"
              />
              <rect
                x="277"
                y="199"
                width="110"
                height="46"
                rx="11"
                fill="var(--bg-surface-solid)"
                stroke="var(--accent-teal)"
                strokeWidth="1.5"
              />
              <text x="332" y="216" textAnchor="middle" fontSize="9.5" fontWeight="680" fill="var(--text-secondary)">
                GENVINDING
              </text>
              <text x="332" y="236" textAnchor="middle" fontSize="15" fontWeight="760" fill="var(--accent-teal)">
                {fmtInt(recoveryPct, "%")}
              </text>
            </g>
            <g {...zoneProps("fans", "Indblæsnings- og udsugningsblæser")}>
              <rect x="112" y="84" width="90" height="86" rx="12" fill="var(--unit-chamber-fill)" {...zoneHighlight("fans", "var(--accent-purple)")} />
              <ScrollFan cx={140} cy={127} r={16} duration={extractFanDur} paused={paused} color="var(--accent-purple)" outletSide="left" />
              <text x="180" y="120" textAnchor="middle" fontSize="9.5" fontWeight="700" fill="var(--text-secondary)">Udsug</text>
              <text x="180" y="138" textAnchor="middle" fontSize="12.5" fontWeight="750" fill="var(--text-primary)">{fmtInt(extractPct, "%")}</text>

              <rect x="466" y="84" width="100" height="86" rx="12" fill="var(--unit-chamber-fill)" {...zoneHighlight("fans", "var(--accent-blue)")} />
              <ScrollFan cx={490} cy={127} r={17} duration={supplyFanDur} paused={paused} color="var(--accent-blue)" outletSide="right" />
              <text x="540" y="120" textAnchor="middle" fontSize="9.5" fontWeight="700" fill="var(--text-secondary)">Indblæs</text>
              <text x="540" y="138" textAnchor="middle" fontSize="12.5" fontWeight="750" fill="var(--text-primary)">{fmtInt(supplyPct, "%")}</text>
            </g>
            <text x="332" y="376" textAnchor="middle" fontSize="10" fontWeight="650" fill={condensing ? "var(--accent-blue)" : "var(--text-muted)"}>
              {condensing ? "Kondensafledning aktiv (< 8 °C)" : "Kondensbakke (tør)"}
            </text>
          </svg>
          <div className="mobile-pill-grid">
            <button type="button" className="mobile-pill" style={{ borderColor: "var(--accent-cyan)" }} onClick={() => onOpenChart("outdoor")}>
              <span className="mobile-pill-label">T1 Udeluft</span>
              <span className="mobile-pill-value">{fmtTemp(outdoorTemp)}</span>
            </button>
            <button type="button" className="mobile-pill" style={{ borderColor: "var(--accent-blue)" }} onClick={() => onOpenChart("exhaust")}>
              <span className="mobile-pill-label">T4 Afkast</span>
              <span className="mobile-pill-value">{fmtTemp(exhaustTemp)}</span>
            </button>
            <button type="button" className="mobile-pill" style={{ borderColor: "var(--accent-teal)" }} onClick={() => onOpenChart("recovery")}>
              <span className="mobile-pill-label">Varmegenvinding</span>
              <span className="mobile-pill-value">{fmtInt(recoveryPct, "%")}</span>
            </button>
            <button type="button" className="mobile-pill" style={{ borderColor: "var(--accent-purple)" }} onClick={() => onOpenChart("fans")}>
              <span className="mobile-pill-label">Blæsere (Ind / Ud)</span>
              <span className="mobile-pill-value">{fmtInt(supplyPct, "%")} / {fmtInt(extractPct, "%")}</span>
            </button>
          </div>
        </div>

        {/* Card 2: HAC 1 Afterheater, Water Loop & Telemetry */}
        <div className="mobile-subcard">
          <div className="mobile-subcard-head">
            <span>{!hw.afterheat ? "2 · Indblæsning & Bolig" : hw.hac1 ? "2 · HAC 1 Eftervarme & Vandkreds" : "2 · Eftervarme & Vandkreds"}</span>
            {hw.afterheat && (
            <span style={{ color: afterheatActive ? "var(--accent-amber)" : "var(--text-muted)" }}>
              {valve.controller === "starting"
                ? "Shelly tager over"
                : valveDrives
                  ? valve.pulse && valve.effective !== null
                    ? `≈${fmtValve(valve.effective)} varmestød`
                    : `Shelly styrer · ${fmtValve(valve.effective)}`
                  : afterheatActive
                    ? `Trin ${afterheatLevel ?? 0}/10 · ${afterheatW !== null ? fmtInt(afterheatW, "W") : "Aktiv"}`
                    : "Slukket"}
            </span>
            )}
          </div>
          {hw.afterheat && (
          <div
            className="mobile-hac-bar"
            role="button"
            tabIndex={0}
            style={{
              borderColor: afterheatActive ? "var(--accent-amber)" : "var(--border-subtle)",
            }}
            onClick={() => onSelectZone(activeZone === "afterheat" ? null : "afterheat")}
            onKeyDown={e => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onSelectZone(activeZone === "afterheat" ? null : "afterheat");
              }
            }}
          >
            <div>
              <div className="mobile-pill-label">{hw.hac1 ? "HAC 1 Varmeflade · 0–10 V" : "Varmeflade · 0–10 V"}</div>
              <div className="mobile-pill-value" style={{ color: afterheatActive ? "var(--accent-amber)" : "var(--text-primary)" }}>
                {valveDrives || afterheatValvePct !== null ? `${valveShownText} ventil` : "Klar"}
                {afterheatW !== null ? ` · ${fmtInt(afterheatW, "W")}` : ""}
              </div>
            </div>
            <span className="chip" style={{ fontSize: "0.74rem" }}>
              {afterheatActive ? "Varmer" : "Standby"}
            </span>
          </div>
          )}
          <div className="mobile-pill-grid">
            {hw.afterheat && (
            <button type="button" className="mobile-pill" style={{ borderColor: "var(--accent-cyan)" }} onClick={() => onOpenChart("beforeHeater")}>
              <span className="mobile-pill-label">T2 Før flade</span>
              <span className="mobile-pill-value">{fmtTemp(t2Temp)}</span>
            </button>
            )}
            <button type="button" className="mobile-pill" style={{ borderColor: afterheatActive ? "var(--accent-amber)" : "var(--accent-teal)" }} onClick={() => onOpenChart("afterHeater")}>
              <span className="mobile-pill-label">Indblæsning</span>
              <span className="mobile-pill-value">{fmtTemp(supplyTemp)}</span>
            </button>
            {hw.waterSensors && (
            <>
            <button type="button" className="mobile-pill" style={{ borderColor: "var(--accent-amber)" }} onClick={() => onOpenChart("flowWater")}>
              <span className="mobile-pill-label">Vand Fremløb</span>
              <span className="mobile-pill-value">{fmtTemp(flowTemp)}</span>
            </button>
            <button type="button" className="mobile-pill" style={{ borderColor: "var(--accent-blue)" }} onClick={() => onOpenChart("returnWater")}>
              <span className="mobile-pill-label">Vand Retur (RLV 15)</span>
              <span className="mobile-pill-value">{fmtTemp(returnTemp)}</span>
            </button>
            <button type="button" className="mobile-pill" style={{ borderColor: "var(--accent-teal)" }} onClick={() => onOpenChart("waterDelta")}>
              <span className="mobile-pill-label">ΔT Afkøling</span>
              <span className="mobile-pill-value">{waterDelta !== null ? `${fmt(waterDelta, 1)} K` : "—"}</span>
            </button>
            </>
            )}
            {hw.hac1 && (
            <button type="button" className="mobile-pill" style={{ borderColor: frostTemp !== null && frostTemp < 8 ? "var(--accent-red)" : "var(--accent-cyan)" }} onClick={() => onOpenChart("frost")}>
              <span className="mobile-pill-label">T-frost Vand</span>
              <span className="mobile-pill-value">{fmtTemp(frostTemp)}</span>
            </button>
            )}
            <button type="button" className="mobile-pill" style={{ borderColor: "var(--accent-purple)" }} onClick={() => onOpenChart("extract")}>
              <span className="mobile-pill-label">T3 Udsugning</span>
              <span className="mobile-pill-value">{fmtTemp(extractTemp)}</span>
            </button>
            <button type="button" className="mobile-pill" style={{ borderColor: "var(--accent-teal)" }} onClick={() => onOpenChart("indoor")}>
              <span className="mobile-pill-label">Bolig CO₂ / RH</span>
              <span className="mobile-pill-value">{fmtInt(co2, "ppm")} · {fmtInt(indoorRh, "%")}</span>
            </button>
          </div>
          <div className="mobile-status-strip">
            {showAttic && <span>Loftrum: <strong>{fmtTemp(atticTemp)}</strong></span>}
            <span style={{ color: rs485Healthy ? "var(--accent-teal)" : "var(--accent-amber)" }}>
              {rs485Healthy ? "RS485 Aktiv" : "RS485 Tjek"}
            </span>
            <span>Effekt: <strong>{fmtInt(unitPowerW, "W")}</strong></span>
          </div>
        </div>
      </div>

      <p
        style={{
          margin: "10px 0 0",
          fontSize: "0.78rem",
          color: "var(--text-muted)",
          textAlign: "center",
        }}
      >
        Klik på en temperatur for 24-timers graf · klik på en komponent for live-inspektør
      </p>
    </div>
  );
}
