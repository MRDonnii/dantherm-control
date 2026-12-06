import type { CSSProperties, KeyboardEvent } from "react";
import { fmtInt, fmtTemp, num, type Dict, type InspectorZone } from "../types";

interface UnitCutawayProps {
  unit: Dict;
  controller: Dict;
  activeZone: InspectorZone;
  onSelectZone: (zone: InspectorZone) => void;
}

function fanSpinDuration(percent: number | null, paused: boolean): string {
  if (paused || percent === null || percent <= 0) return "0s";
  const clamped = Math.max(15, Math.min(100, percent));
  const seconds = 2.1 - ((clamped - 15) / 85) * 1.45;
  return `${seconds.toFixed(2)}s`;
}

function FanImpeller({
  cx,
  cy,
  r,
  duration,
  paused,
  color,
}: {
  cx: number;
  cy: number;
  r: number;
  duration: string;
  paused: boolean;
  color: string;
}) {
  const spinning = !paused && duration !== "0s";
  return (
    <g>
      <circle
        cx={cx}
        cy={cy}
        r={r}
        fill="var(--unit-chamber-fill)"
        stroke={color}
        strokeWidth="1.6"
        strokeOpacity="0.6"
      />
      <g
        style={{
          transformOrigin: `${cx}px ${cy}px`,
          animation: spinning ? `dtFanSpin ${duration} linear infinite` : "none",
        }}
      >
        {[0, 60, 120, 180, 240, 300].map(angle => (
          <path
            key={angle}
            d={`M ${cx} ${cy} Q ${cx + r * 0.48} ${cy - r * 0.42} ${cx + r * 0.8} ${cy - r * 0.08}`}
            fill="none"
            stroke={color}
            strokeWidth="2.1"
            strokeLinecap="round"
            transform={`rotate(${angle} ${cx} ${cy})`}
            opacity={paused ? 0.45 : 0.95}
          />
        ))}
        <circle cx={cx} cy={cy} r={3.8} fill={color} />
      </g>
    </g>
  );
}

function TempBadge({
  x,
  y,
  label,
  value,
  accent,
  align = "middle",
}: {
  x: number;
  y: number;
  label: string;
  value: string;
  accent: string;
  align?: "start" | "middle" | "end";
}) {
  const width = 94;
  const rx = align === "start" ? x : align === "end" ? x - width : x - width / 2;
  return (
    <g>
      <rect
        x={rx}
        y={y}
        width={width}
        height={38}
        rx={9}
        fill="var(--bg-surface-solid)"
        stroke={accent}
        strokeOpacity="0.45"
        strokeWidth="1.2"
      />
      <text
        x={rx + width / 2}
        y={y + 14}
        textAnchor="middle"
        fontSize="9.5"
        fontWeight="600"
        fill="var(--text-secondary)"
      >
        {label}
      </text>
      <text
        x={rx + width / 2}
        y={y + 30}
        textAnchor="middle"
        fontSize="12.5"
        fontWeight="700"
        fill="var(--text-primary)"
        style={{ fontVariantNumeric: "tabular-nums" }}
      >
        {value}
      </text>
    </g>
  );
}

export function UnitCutaway({ unit, controller, activeZone, onSelectZone }: UnitCutawayProps) {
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

  const flowTemp = num(unit.flow_temperature);
  const returnTemp = num(unit.return_temperature);

  const recoveryPct =
    num(controller.supply_recovery_percent) ?? num(unit.heat_recovery_efficiency);
  const bypassOpen = controller.actual_bypass === true || unit.bypass_active === true;

  const filterSat = num(controller.filter_saturation_percent);
  const filterLife = num(controller.filter_life_percent) ?? num(unit.filter_life_percent);

  const supplyPct =
    num(controller.actual_fan_supply_percent) ?? num(unit.fan_supply_percent);
  const supplyRpm =
    num(controller.actual_fan_supply_rpm) ?? num(unit.fan_supply_rpm);
  const extractPct =
    num(controller.actual_fan_extract_percent) ?? num(unit.fan_extract_percent);
  const extractRpm =
    num(controller.actual_fan_extract_rpm) ?? num(unit.fan_extract_rpm);

  const afterheatLevel = num(controller.afterheat_level);
  const afterheatW = num(controller.afterheat_power_w);
  const afterheatActive =
    controller.actual_afterheat === true ||
    unit.afterheat_active === true ||
    (afterheatLevel !== null && afterheatLevel > 0);

  const paused =
    controller.standby_active === true || controller.bonfire_active === true;

  const avgFanPct =
    supplyPct !== null && extractPct !== null
      ? (supplyPct + extractPct) / 2
      : supplyPct ?? extractPct ?? 45;
  const flowSpeed = Math.max(0.85, Math.min(2.8, 2.7 - (avgFanPct / 100) * 1.8));
  const streamStyle = { "--flow-speed": `${flowSpeed.toFixed(2)}s` } as CSSProperties;
  const streamClass = paused ? "air-stream paused" : "air-stream";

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
      ? { stroke: accent, strokeWidth: 2.2, strokeOpacity: 0.95 }
      : { stroke: "var(--border-strong)", strokeWidth: 1.1, strokeOpacity: 0.55 };

  const filterBadgeText =
    filterSat !== null
      ? `${Math.round(filterSat)}% mættet`
      : filterLife !== null
        ? `${Math.round(filterLife)}% rest`
        : "Filter";
  const filterAccent =
    filterSat !== null && filterSat >= 75
      ? "var(--accent-amber)"
      : "var(--accent-teal)";

  return (
    <div className="cutaway-wrap">
      <svg
        viewBox="0 0 880 430"
        className="cutaway-svg"
        role="img"
        aria-label="Interaktiv principskitse af Dantherm HCH 5 MK1 og HAC 1 eftervarmeflade"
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
          <linearGradient id="dtWarmAir" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0%" stopColor="var(--accent-cyan)" />
            <stop offset="100%" stopColor="var(--accent-amber)" />
          </linearGradient>
        </defs>

        {/* Subtle technical grid */}
        <rect x="0" y="0" width="880" height="430" rx="16" fill="url(#dtGrid)" />

        {/* Outdoor & House boundary headers */}
        <text
          x="16"
          y="30"
          fontSize="10.5"
          fontWeight="680"
          letterSpacing="0.06em"
          fill="var(--text-muted)"
        >
          UDENDØRS
        </text>
        <text
          x="354"
          y="30"
          textAnchor="middle"
          fontSize="10.5"
          fontWeight="680"
          letterSpacing="0.06em"
          fill="var(--text-muted)"
        >
          DANTHERM HCH 5 MK1 · VARMEGENVINDING
        </text>
        <text
          x="696"
          y="30"
          textAnchor="middle"
          fontSize="10.5"
          fontWeight="680"
          letterSpacing="0.06em"
          fill="var(--text-muted)"
        >
          HAC 1 + 1-WIRE
        </text>
        <text
          x="864"
          y="30"
          textAnchor="end"
          fontSize="10.5"
          fontWeight="680"
          letterSpacing="0.06em"
          fill="var(--text-muted)"
        >
          BOLIG
        </text>

        {/* External Ducts */}
        {/* T1 Outdoor intake duct */}
        <rect
          x="10"
          y="96"
          width="84"
          height="50"
          rx="8"
          fill="var(--unit-chamber-fill)"
          stroke="var(--unit-shell-stroke)"
          strokeWidth="1.4"
        />
        {/* T4 Exhaust out duct */}
        <rect
          x="10"
          y="292"
          width="84"
          height="50"
          rx="8"
          fill="var(--unit-chamber-fill)"
          stroke="var(--unit-shell-stroke)"
          strokeWidth="1.4"
        />
        {/* Bridge duct HCH5 -> HAC 1 */}
        <rect
          x="608"
          y="96"
          width="46"
          height="50"
          fill="var(--unit-chamber-fill)"
          stroke="var(--unit-shell-stroke)"
          strokeWidth="1.4"
        />
        {/* T2AH Supply into house */}
        <rect
          x="742"
          y="96"
          width="40"
          height="50"
          fill="var(--unit-chamber-fill)"
          stroke="var(--unit-shell-stroke)"
          strokeWidth="1.4"
        />
        {/* T3 Extract from house */}
        <rect
          x="608"
          y="292"
          width="174"
          height="50"
          fill="var(--unit-chamber-fill)"
          stroke="var(--unit-shell-stroke)"
          strokeWidth="1.4"
        />

        {/* Main HCH 5 MK1 Cabinet */}
        <rect
          x="90"
          y="52"
          width="522"
          height="332"
          rx="22"
          fill="url(#dtShellGrad)"
          stroke="var(--unit-shell-stroke)"
          strokeWidth="1.8"
        />
        <text
          x="110"
          y="74"
          fontSize="10"
          fontWeight="650"
          fill="var(--text-muted)"
          letterSpacing="0.04em"
        >
          KABINET · MODSTRØMSVEKSLER
        </text>

        {/* Animated Air Streams (behind interactive badges, inside ducts) */}
        {/* Supply air: T1 -> Filter -> Exchanger (or Bypass) -> Supply Fan -> T2 -> HAC1 -> T2AH */}
        <path
          d={
            bypassOpen
              ? "M 16 121 L 235 121 L 430 112 L 540 121 L 648 121"
              : "M 16 121 L 210 121 C 245 121, 255 182, 333 212 C 410 242, 435 121, 488 121 L 648 121"
          }
          fill="none"
          stroke="var(--accent-cyan)"
          strokeWidth="3.2"
          strokeLinecap="round"
          className={streamClass}
          style={streamStyle}
        />
        {/* Heated Supply air out of HAC1 into House */}
        <path
          d="M 738 121 L 814 121"
          fill="none"
          stroke={afterheatActive ? "var(--accent-amber)" : "var(--accent-teal)"}
          strokeWidth="3.4"
          strokeLinecap="round"
          className={streamClass}
          style={streamStyle}
        />
        {/* Extract air: House T3 -> Exchanger -> Extract Fan -> Exhaust T4 */}
        <path
          d="M 814 317 L 455 317 C 410 317, 395 256, 333 226 C 270 196, 245 317, 200 317 L 16 317"
          fill="none"
          stroke="var(--accent-purple)"
          strokeWidth="3"
          strokeLinecap="round"
          className={streamClass}
          style={streamStyle}
        />

        {/* ZONE 1: FILTER */}
        <g {...zoneProps("filter", "Filterstatus og modstand")}>
          <rect
            x="104"
            y="84"
            width="86"
            height="86"
            rx="13"
            fill="var(--unit-chamber-fill)"
            {...zoneHighlight("filter", "var(--accent-teal)")}
          />
          {/* Pleated filter zig-zag */}
          <path
            d="M 124 98 L 132 142 L 140 98 L 148 142 L 156 98 L 164 142 L 172 98"
            fill="none"
            stroke={filterAccent}
            strokeWidth="2.2"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <text
            x="147"
            y="156"
            textAnchor="middle"
            fontSize="10"
            fontWeight="700"
            fill="var(--text-primary)"
          >
            {filterBadgeText}
          </text>
          <text
            x="147"
            y="166"
            textAnchor="middle"
            fontSize="8.5"
            fontWeight="600"
            fill="var(--text-muted)"
          >
            T1-FILTER
          </text>
        </g>

        {/* ZONE 2: EXCHANGER + BYPASS */}
        <g {...zoneProps("exchanger", "Modstrømsveksler og bypass-klap")}>
          <rect
            x="208"
            y="82"
            width="250"
            height="284"
            rx="16"
            fill="var(--unit-chamber-fill)"
            fillOpacity="0.55"
            {...zoneHighlight("exchanger", "var(--accent-teal)")}
          />

          {/* Bypass channel & moving damper */}
          <rect
            x="222"
            y="92"
            width="222"
            height="34"
            rx="8"
            fill="var(--bg-inset)"
            stroke="var(--border-subtle)"
            strokeWidth="1"
          />
          <line
            x1="244"
            y1="117"
            x2="394"
            y2="117"
            stroke={bypassOpen ? "var(--accent-cyan)" : "var(--text-muted)"}
            strokeWidth="3.2"
            strokeLinecap="round"
            transform={bypassOpen ? "rotate(-16 244 117)" : undefined}
            style={{ transition: "transform 0.45s ease" }}
          />
          <circle cx="244" cy="117" r="4" fill="var(--accent-cyan)" />
          <text
            x="436"
            y="112"
            textAnchor="end"
            fontSize="9.5"
            fontWeight="680"
            fill={bypassOpen ? "var(--accent-cyan)" : "var(--text-secondary)"}
          >
            {bypassOpen ? "Bypass ÅBEN" : "Bypass lukket"}
          </text>

          {/* Hexagonal counter-flow core */}
          <polygon
            points="333,138 430,185 430,285 333,332 236,285 236,185"
            fill="var(--unit-shell-fill)"
            stroke="var(--accent-teal)"
            strokeOpacity="0.65"
            strokeWidth="1.8"
          />
          {/* Heat transfer plate lines */}
          {[-42, -28, -14, 0, 14, 28, 42].map(offset => (
            <line
              key={offset}
              x1={276 + offset * 0.55}
              y1={194 + Math.abs(offset) * 0.25}
              x2={390 + offset * 0.55}
              y2={276 - Math.abs(offset) * 0.25}
              stroke="var(--accent-teal)"
              strokeOpacity="0.26"
              strokeWidth="1.3"
            />
          ))}
          {/* Recovery badge inside core */}
          <rect
            x="283"
            y="214"
            width="100"
            height="44"
            rx="11"
            fill="var(--bg-surface-solid)"
            stroke="var(--accent-teal)"
            strokeOpacity="0.55"
            strokeWidth="1.2"
          />
          <text
            x="333"
            y="231"
            textAnchor="middle"
            fontSize="9.5"
            fontWeight="600"
            fill="var(--text-secondary)"
          >
            GENVINDING
          </text>
          <text
            x="333"
            y="249"
            textAnchor="middle"
            fontSize="14"
            fontWeight="740"
            fill="var(--accent-teal)"
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {fmtInt(recoveryPct, "%")}
          </text>
        </g>

        {/* ZONE 3: FANS (Supply top-right + Extract bottom-left) */}
        <g {...zoneProps("fans", "Indblæsnings- og udsugningsblæser")}>
          {/* Supply fan box */}
          <rect
            x="476"
            y="84"
            width="122"
            height="86"
            rx="13"
            fill="var(--unit-chamber-fill)"
            {...zoneHighlight("fans", "var(--accent-blue)")}
          />
          <FanImpeller
            cx={512}
            cy={125}
            r={23}
            duration={supplyFanDur}
            paused={paused}
            color="var(--accent-blue)"
          />
          <text
            x="544"
            y="113"
            fontSize="9.5"
            fontWeight="640"
            fill="var(--text-secondary)"
          >
            Indblæs
          </text>
          <text
            x="544"
            y="130"
            fontSize="13"
            fontWeight="720"
            fill="var(--text-primary)"
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {fmtInt(supplyPct, "%")}
          </text>
          <text
            x="544"
            y="146"
            fontSize="9.5"
            fontWeight="580"
            fill="var(--text-muted)"
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {fmtInt(supplyRpm, "rpm")}
          </text>

          {/* Extract fan box */}
          <rect
            x="104"
            y="268"
            width="122"
            height="86"
            rx="13"
            fill="var(--unit-chamber-fill)"
            {...zoneHighlight("fans", "var(--accent-purple)")}
          />
          <FanImpeller
            cx={140}
            cy={309}
            r={23}
            duration={extractFanDur}
            paused={paused}
            color="var(--accent-purple)"
          />
          <text
            x="172"
            y="297"
            fontSize="9.5"
            fontWeight="640"
            fill="var(--text-secondary)"
          >
            Udsug
          </text>
          <text
            x="172"
            y="314"
            fontSize="13"
            fontWeight="720"
            fill="var(--text-primary)"
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {fmtInt(extractPct, "%")}
          </text>
          <text
            x="172"
            y="330"
            fontSize="9.5"
            fontWeight="580"
            fill="var(--text-muted)"
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {fmtInt(extractRpm, "rpm")}
          </text>
        </g>

        {/* T2 Probe between HCH5 and HAC 1 */}
        <circle cx="626" cy="121" r="4" fill="var(--accent-cyan)" />
        <line
          x1="626"
          y1="121"
          x2="626"
          y2="160"
          stroke="var(--accent-cyan)"
          strokeOpacity="0.6"
          strokeDasharray="2 2"
        />
        <TempBadge
          x={598}
          y={186}
          label="Før flade (T2)"
          value={fmtTemp(t2Temp)}
          accent="var(--accent-cyan)"
          align="middle"
        />
        <line
          x1="626"
          y1="160"
          x2="598"
          y2="186"
          stroke="var(--accent-cyan)"
          strokeOpacity="0.45"
          strokeWidth="1"
        />

        {/* ZONE 4: AFTERHEAT COIL (HAC 1) */}
        <g {...zoneProps("afterheat", "Eftervarmeflade HAC 1")}>
          <rect
            x="644"
            y="66"
            width="106"
            height="112"
            rx="14"
            fill="var(--unit-chamber-fill)"
            {...zoneHighlight("afterheat", "var(--accent-amber)")}
          />
          <text
            x="697"
            y="84"
            textAnchor="middle"
            fontSize="9.5"
            fontWeight="700"
            fill="var(--text-secondary)"
          >
            EFTERVARME · HAC 1
          </text>
          {/* Copper/amber fins */}
          {[0, 1, 2, 3, 4, 5, 6, 7].map(i => (
            <rect
              key={i}
              x={661 + i * 9.5}
              y={94}
              width="4.5"
              height="48"
              rx="2"
              fill={afterheatActive ? "var(--accent-amber)" : "var(--text-muted)"}
              fillOpacity={afterheatActive ? 0.85 : 0.35}
            />
          ))}
          {/* Power & level readout */}
          <text
            x="697"
            y="159"
            textAnchor="middle"
            fontSize="11.5"
            fontWeight="720"
            fill={afterheatActive ? "var(--accent-amber)" : "var(--text-primary)"}
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {afterheatLevel !== null ? `Trin ${Math.round(afterheatLevel)}/10` : "HAC 1"}
            {afterheatW !== null ? ` · ${Math.round(afterheatW)} W` : ""}
          </text>
          <text
            x="697"
            y="171"
            textAnchor="middle"
            fontSize="8.5"
            fill="var(--text-muted)"
          >
            {afterheatActive ? "Varmer aktivt" : "Passiv / stand-by"}
          </text>
        </g>

        {/* ZONE 5: 1-WIRE WATER LOOP */}
        <g {...zoneProps("water", "1-Wire vandkreds fremløb og retur")}>
          {/* Clean vertical riser pipes between coil (y=178) and water card (y=198) */}
          <line x1="680" y1="178" x2="680" y2="198" stroke="var(--accent-orange)" strokeWidth="3.2" strokeLinecap="round" />
          <polygon points="680,179 676,187 684,187" fill="var(--accent-orange)" />
          <line x1="724" y1="178" x2="724" y2="198" stroke="var(--accent-blue)" strokeWidth="3.2" strokeLinecap="round" />
          <polygon points="724,197 720,189 728,189" fill="var(--accent-blue)" />
          <rect
            x="644"
            y="198"
            width="116"
            height="84"
            rx="13"
            fill="var(--unit-chamber-fill)"
            {...zoneHighlight("water", "var(--accent-orange)")}
          />
          <text
            x="702"
            y="216"
            textAnchor="middle"
            fontSize="9"
            fontWeight="680"
            fill="var(--text-muted)"
          >
            1-WIRE VANDKREDS
          </text>
          <text
            x="654"
            y="241"
            fontSize="10"
            fontWeight="640"
            fill="var(--accent-orange)"
          >
            Frem:
          </text>
          <text
            x="750"
            y="241"
            textAnchor="end"
            fontSize="10.5"
            fontWeight="700"
            fill="var(--text-primary)"
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {fmtTemp(flowTemp)}
          </text>
          <text
            x="654"
            y="266"
            fontSize="10"
            fontWeight="640"
            fill="var(--accent-blue)"
          >
            Retur:
          </text>
          <text
            x="750"
            y="266"
            textAnchor="end"
            fontSize="10.5"
            fontWeight="700"
            fill="var(--text-primary)"
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {fmtTemp(returnTemp)}
          </text>
        </g>

        {/* ZONE 6: INDOOR / HOUSE */}
        <g {...zoneProps("indoor", "Indeklima og rum i boligen")}>
          <rect
            x="778"
            y="52"
            width="92"
            height="332"
            rx="18"
            fill="var(--unit-chamber-fill)"
            {...zoneHighlight("indoor", "var(--accent-teal)")}
          />
          {/* Simple house roof accent */}
          <path
            d="M 796 196 L 824 174 L 852 196"
            fill="none"
            stroke="var(--accent-teal)"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <text
            x="824"
            y="214"
            textAnchor="middle"
            fontSize="10"
            fontWeight="700"
            fill="var(--text-primary)"
          >
            BOLIG
          </text>
          <text
            x="824"
            y="234"
            textAnchor="middle"
            fontSize="11.5"
            fontWeight="700"
            fill="var(--accent-teal)"
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {fmtInt(co2, "ppm")}
          </text>
          <text
            x="824"
            y="251"
            textAnchor="middle"
            fontSize="10.5"
            fontWeight="640"
            fill="var(--text-secondary)"
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            RH {fmtInt(indoorRh, "%")}
          </text>
        </g>

        {/* 4 Port Temperature Badges */}
        <TempBadge
          x={14}
          y={44}
          label="Udeluft (T1)"
          value={fmtTemp(outdoorTemp)}
          accent="var(--accent-cyan)"
          align="start"
        />
        <TempBadge
          x={14}
          y={352}
          label="Afkast (T4)"
          value={fmtTemp(exhaustTemp)}
          accent="var(--accent-purple)"
          align="start"
        />
        <TempBadge
          x={866}
          y={60}
          label="Indblæs (T2AH)"
          value={fmtTemp(supplyTemp)}
          accent={afterheatActive ? "var(--accent-amber)" : "var(--accent-teal)"}
          align="end"
        />
        <TempBadge
          x={866}
          y={340}
          label="Udsugning (T3)"
          value={fmtTemp(extractTemp)}
          accent="var(--accent-purple)"
          align="end"
        />

        {/* Paused banner overlay if standby or bonfire */}
        {paused && (
          <g>
            <rect
              x="268"
              y="344"
              width="130"
              height="26"
              rx="13"
              fill="var(--accent-amber-soft)"
              stroke="var(--accent-amber)"
              strokeWidth="1.2"
            />
            <text
              x="333"
              y="361"
              textAnchor="middle"
              fontSize="10.5"
              fontWeight="700"
              fill="var(--accent-amber)"
            >
              {controller.bonfire_active === true ? "BÅLSTOP AKTIV" : "STANDBY AKTIV"}
            </text>
          </g>
        )}
      </svg>

      <p
        style={{
          margin: "10px 0 0",
          fontSize: "0.78rem",
          color: "var(--text-muted)",
          textAlign: "center",
        }}
      >
        Klik på en del af anlægget (filter, veksler, blæsere, varmeflade eller vandkreds) for live-detaljer
      </p>
    </div>
  );
}
