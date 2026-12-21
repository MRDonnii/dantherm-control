import { useState } from "react";
import {
  AlertTriangle,
  Droplets,
  Fan,
  Filter,
  Flame,
  Gauge,
  Leaf,
  Wind,
} from "lucide-react";
import type { CSSProperties } from "react";
import { AnimatedNumber } from "../components/AnimatedNumber";
import { ControlDock } from "../components/ControlDock";
import { InspectorDrawer } from "../components/InspectorDrawer";
import { SensorChartModal } from "../components/SensorChartModal";
import { UnitCutaway } from "../components/UnitCutaway";
import { Hch5StudioCutaway } from "../components/hch5-studio/Hch5StudioCutaway";
import { afterheatDriverMode, afterheatKpiTitle, hardwareProfile, plantSubtitle } from "../hardware";
import {
  extractRooms,
  fmt,
  fmtInt,
  fmtTemp,
  num,
  str,
  type AlarmItem,
  type DiagramStyle,
  type Dict,
  type InspectorZone,
  type RoomStatusRow,
  type SensorChartKey,
  type ViewId,
  valveInfo,
} from "../types";

interface OverviewViewProps {
  unit: Dict;
  controller: Dict;
  csrf?: string | null;
  diagramStyle: DiagramStyle;
  onChangeDiagramStyle: (style: DiagramStyle) => void;
  onUpdated: (next?: Dict) => void;
  onNavigate: (view: ViewId, tab?: string) => void;
  /** Må brugeren åbne siden? (Genveje til sider, rollen ikke ser, skjules.) */
  canOpen?: (view: ViewId) => boolean;
}

function ComfortRing({ loadPercent }: { loadPercent: number }) {
  const r = 21;
  const circumference = 2 * Math.PI * r;
  const clamped = Math.max(4, Math.min(100, loadPercent));
  const dash = (clamped / 100) * circumference;

  const strokeColor =
    loadPercent >= 100
      ? "var(--accent-red)"
      : loadPercent >= 80
        ? "var(--accent-amber)"
        : "var(--accent-teal)";

  return (
    <div style={{ position: "relative", width: "54px", height: "54px", flexShrink: 0 }}>
      <svg width="54" height="54" viewBox="0 0 54 54" aria-hidden="true">
        <circle
          cx="27"
          cy="27"
          r={r}
          fill="none"
          stroke="var(--border-subtle)"
          strokeWidth="4.5"
        />
        <circle
          cx="27"
          cy="27"
          r={r}
          fill="none"
          stroke={strokeColor}
          strokeWidth="4.5"
          strokeLinecap="round"
          strokeDasharray={`${dash.toFixed(1)} ${circumference.toFixed(1)}`}
          transform="rotate(-90 27 27)"
          style={{ transition: "stroke-dasharray 0.35s ease, stroke 0.35s ease" }}
        />
      </svg>
      <span
        className="tabular"
        style={{
          position: "absolute",
          inset: 0,
          display: "grid",
          placeItems: "center",
          fontSize: "0.73rem",
          fontWeight: 700,
          color: "var(--text-primary)",
        }}
      >
        {Math.round(loadPercent)}%
      </span>
    </div>
  );
}

function RoomStatusCard({
  room,
  onInspect,
}: {
  room: RoomStatusRow;
  onInspect: () => void;
}) {
  const bathDrying = room.isBathroom && room.bathroomState === "drying";

  return (
    <button
      type="button"
      className={`room-card${room.isDriver ? " driver" : ""}`}
      onClick={onInspect}
      style={{
        textAlign: "left",
        cursor: "pointer",
        width: "100%",
        transition: "transform 0.15s ease, border-color 0.15s ease",
      }}
    >
      <ComfortRing loadPercent={room.loadPercent} />

      <div style={{ minWidth: 0, flex: 1, display: "flex", flexDirection: "column", gap: "4px" }}>
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "6px",
          }}
        >
          <strong
            style={{
              fontSize: "0.9rem",
              fontWeight: 650,
              whiteSpace: "nowrap",
              overflow: "hidden",
              textOverflow: "ellipsis",
            }}
          >
            {room.name}
          </strong>
          {room.isDriver && (
            <span
              style={{
                fontSize: "0.66rem",
                fontWeight: 680,
                padding: "2px 7px",
                borderRadius: "999px",
                background: "var(--accent-blue-soft)",
                color: "var(--accent-blue)",
                whiteSpace: "nowrap",
              }}
            >
              Styrer lige nu
            </span>
          )}
        </div>

        <div
          className="tabular"
          style={{
            display: "flex",
            alignItems: "center",
            gap: "8px",
            fontSize: "0.78rem",
            color: "var(--text-secondary)",
            flexWrap: "wrap",
          }}
        >
          <span>{room.temperature !== null ? fmtTemp(room.temperature) : "—"}</span>
          <span>·</span>
          <span style={{ display: "inline-flex", alignItems: "center", gap: "3px" }}>
            <Droplets size={12} style={{ color: "var(--accent-cyan)" }} />
            {fmtInt(room.humidity, "%")}
          </span>
        </div>

        <div
          className="tabular"
          style={{
            fontSize: "0.74rem",
            color: "var(--text-muted)",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "6px",
          }}
        >
          <span>
            {room.co2 !== null
              ? `CO₂ ${fmtInt(room.co2)} / ${fmtInt(room.co2Limit, "ppm")}`
              : room.isBathroom
                ? "Badeværelse"
                : "Ingen CO₂-måler"}
          </span>
          {bathDrying && (
            <span
              style={{
                fontSize: "0.67rem",
                fontWeight: 650,
                padding: "1px 6px",
                borderRadius: "999px",
                background: "var(--accent-amber-soft)",
                color: "var(--accent-amber)",
              }}
            >
              Udtørrer
            </span>
          )}
        </div>
      </div>
    </button>
  );
}

/** Lille måler nederst i et nøgletal (0..1). Glider med transform, så den er billig at animere. */
function KpiMeter({ value, color }: { value: number | null; color?: string }) {
  const f = value === null ? 0 : Math.max(0, Math.min(1, value));
  return (
    <span className="kpi-meter" aria-hidden="true">
      <i style={{ transform: `scaleX(${f.toFixed(3)})`, ...(color ? { background: color } : {}) }} />
    </span>
  );
}

const accent = (color: string) => ({ "--kpi-accent": color }) as CSSProperties;

/** CO₂-farve: grøn under 800, gul under 1200, ellers rød. */
function co2Color(ppm: number | null): string {
  if (ppm === null || ppm < 800) return "var(--accent-teal)";
  return ppm < 1200 ? "var(--accent-amber)" : "var(--accent-red)";
}

export function OverviewView({
  unit,
  controller,
  csrf,
  diagramStyle,
  onChangeDiagramStyle,
  onUpdated,
  onNavigate,
  canOpen = () => true,
}: OverviewViewProps) {
  const [zone, setZone] = useState<InspectorZone>(null);
  const [chartKey, setChartKey] = useState<SensorChartKey>(null);

  const rooms = extractRooms(controller);
  const hw = hardwareProfile(controller);

  // KPI 1: Blæser & Luftmængde
  const standby = controller.standby_active === true;
  const level = num(controller.effective_level);
  const supplyAirflow = num(controller.supply_airflow_estimate_m3h);
  const supplyPct =
    num(controller.actual_fan_supply_percent) ?? num(unit.fan_supply_percent);
  const extractPct =
    num(controller.actual_fan_extract_percent) ?? num(unit.fan_extract_percent);

  // KPI 2: Indeklima (CO2 & Fugt)
  const roomCo2Values = rooms
    .map(r => r.co2)
    .filter((v): v is number => v !== null);
  const highestCo2 =
    roomCo2Values.length > 0
      ? Math.max(...roomCo2Values)
      : num(controller.max_room_co2) ?? num(unit.co2);
  const indoorRh =
    num(controller.indoor_rh_average) ??
    num(controller.dry_protection_indoor_rh) ??
    num(unit.humidity);
  const driverRoom = rooms.find(r => r.isDriver)?.name ?? str(controller.max_room_co2_room);

  // KPI 3: Varmegenvinding
  const recoveryPct =
    num(controller.supply_recovery_percent) ?? num(unit.heat_recovery_efficiency);
  const recoveredW = num(controller.recovered_heat_w);
  const recoveredTodayKwh = num(controller.recovered_energy_today_kwh);

  // KPI 4: Eftervarme & Filter
  const supplyTemp =
    num(controller.actual_supply_air_temperature) ??
    num(unit.heating_coil_after_temperature) ??
    num(unit.supply_temp);
  const frostLock =
    controller.afterheat_frost_lock === true || controller.frost_lock_active === true;
  const afterheatEnabled = frostLock || controller.afterheat_enabled !== false;
  const afterheatSetpoint = frostLock
    ? Math.max(
        num(controller.afterheat_setpoint) ?? 20,
        num(controller.afterheat_frost_lock_floor) ?? num(controller.frost_lock_min_setpoint_c) ?? 18,
      )
    : num(controller.afterheat_setpoint);
  const afterheatTodayKwh = num(controller.afterheat_energy_today_kwh);
  const valve = valveInfo(controller);
  const driverMode = afterheatDriverMode(valve);
  const valvePct = valve.pct;
  const driverBadgeText =
    valve.controller === "shelly"
      ? "0–10 V Shelly"
      : valve.controller === "starting"
        ? "0–10 V starter"
        : valve.takeover
          ? "HAC 1 har overtaget"
          : hw.hac1
            ? "HAC 1"
            : null;
  const filterSat = num(controller.filter_saturation_percent);
  const filterLife = num(controller.filter_life_percent) ?? num(unit.filter_life_percent);
  const filterText =
    filterSat !== null
      ? `${fmtInt(filterSat, "%")} mættet`
      : filterLife !== null
        ? `${fmtInt(filterLife, "%")} rest`
        : "—";

  // Alarms
  const alarms = (
    Array.isArray(controller.diagnostics_alarms) ? controller.diagnostics_alarms : []
  ) as AlarmItem[];

  // Optional I2C house differential pressure (indoor minus outdoor, Pa)
  const pressurePa = num(controller.house_pressure_pa);
  const pressure10sPa = num(controller.house_pressure_10s_pa);
  const pressureRawPa = num(controller.house_pressure_raw_pa);
  const pressureCompensated = controller.house_pressure_compensated === true;
  const pressureTemp = num(controller.house_pressure_temperature);
  const pressureStatus = str(controller.house_pressure_status);
  const hasPressure = pressureStatus === "ok" || pressurePa !== null;
  const fmtSignedPa = (v: number | null) => {
    if (v === null) return "—";
    const digits = Math.abs(v) < 1 ? 2 : 1;
    const text = Math.abs(v).toLocaleString("da-DK", { minimumFractionDigits: digits, maximumFractionDigits: digits });
    return `${v > 0 ? "+" : v < 0 ? "−" : ""}${text}`;
  };
  const pressureAccent =
    pressurePa === null
      ? "var(--accent-blue)"
      : Math.abs(pressurePa) > 5
        ? "var(--accent-amber)"
        : pressurePa > 0.2
          ? "var(--accent-amber)"
          : "var(--accent-teal)";
  const pressureLabel =
    pressurePa === null
      ? "Venter på måling"
      : pressurePa > 0.2
        ? "Overtryk i huset"
        : pressurePa < -0.2
          ? "Undertryk i huset"
          : pressurePa < -0.02
            ? "Svagt undertryk"
            : pressurePa > 0.02
              ? "Svagt overtryk"
              : "I balance";

  return (
    <>
      {/* Top KPI tiles (4 standard, 5 when I2C pressure meter is active) */}
      <section className={hasPressure ? "kpi-strip has-5" : "kpi-strip"} aria-label="Nøgletal">
        <button type="button" className="kpi-tile" style={accent("var(--accent-blue)")} onClick={() => setZone("fans")}>
          <div className="kpi-label">
            <span>Blæser &amp; Luftmængde</span>
            <span className="kpi-icon"><Fan size={15} className={!standby && (supplyPct ?? 0) > 0 ? "kpi-fan-spin" : undefined} /></span>
          </div>
          <div className="kpi-value">
            {standby ? (
              "Standby"
            ) : level !== null ? (
              <>
                Trin {fmtInt(level)}
                {supplyAirflow !== null && <small><AnimatedNumber value={supplyAirflow} format={v => fmtInt(v, "m³/h")} /></small>}
              </>
            ) : (
              "—"
            )}
          </div>
          <div className="kpi-sub">
            Ind {fmtInt(supplyPct, "%")} · Ud {fmtInt(extractPct, "%")}
          </div>
          <KpiMeter value={standby ? 0 : ((supplyPct ?? 0) + (extractPct ?? 0)) / 200} />
        </button>

        <button type="button" className="kpi-tile" style={accent(co2Color(highestCo2))} onClick={() => setZone("indoor")}>
          <div className="kpi-label">
            <span>Indeklima (CO₂ &amp; Fugt)</span>
            <span className="kpi-icon"><Wind size={15} /></span>
          </div>
          <div className="kpi-value">
            <AnimatedNumber value={highestCo2} format={v => fmtInt(v)} />
            <small>ppm</small>
          </div>
          <div className="kpi-sub">
            Fugt {fmtInt(indoorRh, "%")}
            {driverRoom ? ` · ${driverRoom}` : ""}
          </div>
          <KpiMeter value={highestCo2 === null ? null : (highestCo2 - 400) / 1000} />
        </button>

        <button type="button" className="kpi-tile" style={accent("var(--accent-cyan)")} onClick={() => setZone("exchanger")}>
          <div className="kpi-label">
            <span>Varmegenvinding</span>
            <span className="kpi-icon"><Leaf size={15} /></span>
          </div>
          <div className="kpi-value">
            <AnimatedNumber value={recoveryPct} format={v => fmtInt(v)} />
            <small>%</small>
          </div>
          <div className="kpi-sub">
            {fmtInt(recoveredW, "W")} sparet nu · {fmt(recoveredTodayKwh, 1, "kWh")} i dag
          </div>
          <KpiMeter value={recoveryPct === null ? null : recoveryPct / 100} />
        </button>

        {hw.afterheat ? (
          <button type="button" className="kpi-tile" style={accent("var(--accent-amber)")} onClick={() => setZone("afterheat")}>
            <div className="kpi-label">
              <span>{afterheatKpiTitle(hw)}</span>
              <span className="kpi-icon"><Flame size={15} className={afterheatEnabled && (valvePct ?? 0) > 0 ? "kpi-flame" : undefined} /></span>
            </div>
            <div className="kpi-value">
              <AnimatedNumber value={supplyTemp} format={v => fmtTemp(v)} />
              <small>
                / {afterheatEnabled ? fmtTemp(afterheatSetpoint, 0) : "Fra"}
              </small>
            </div>
            <div className="kpi-sub">
              {driverBadgeText ? `${driverBadgeText} · ` : ""}
              {fmt(afterheatTodayKwh, 1, "kWh")} i dag · Filter {filterText}
            </div>
            <KpiMeter value={valvePct === null ? null : valvePct / 100} />
          </button>
        ) : (
          <button type="button" className="kpi-tile" style={accent("var(--accent-amber)")} onClick={() => setZone("filter")}>
            <div className="kpi-label">
              <span>{afterheatKpiTitle(hw)}</span>
              <span className="kpi-icon"><Filter size={15} /></span>
            </div>
            <div className="kpi-value">
              {filterSat !== null ? fmtInt(filterSat) : filterLife !== null ? fmtInt(filterLife) : "—"}
              {(filterSat !== null || filterLife !== null) && <small>% {filterSat !== null ? "mættet" : "rest"}</small>}
            </div>
            <div className="kpi-sub">Indblæsning {fmtTemp(supplyTemp)}</div>
            <KpiMeter value={filterSat !== null ? filterSat / 100 : filterLife !== null ? filterLife / 100 : null} />
          </button>
        )}

        {hasPressure && (
          <button
            type="button"
            className="kpi-tile"
            style={accent(pressureAccent)}
            onClick={() => setChartKey("pressure")}
            title="Klik for at se graf over hustryk (inde − ude)"
          >
            <div className="kpi-label">
              <span>Hustryk (inde − ude)</span>
              <span className="kpi-icon"><Gauge size={15} /></span>
            </div>
            <div className="kpi-value">
              <AnimatedNumber value={pressurePa} format={v => fmtSignedPa(v)} />
              <small>Pa</small>
            </div>
            <div className="kpi-sub">
              {pressureLabel}
              {pressure10sPa !== null ? ` · 10s ${fmtSignedPa(pressure10sPa)} Pa` : ""}
              {pressureCompensated && pressureRawPa !== null
                ? ` · rå ${fmtSignedPa(pressureRawPa)} Pa`
                : pressureTemp !== null
                  ? ` · ${fmtTemp(pressureTemp, 1)}`
                  : ""}
            </div>
            <KpiMeter value={pressurePa === null ? null : Math.min(1, Math.max(0, (pressurePa + 5) / 10))} />
          </button>
        )}
      </section>

      {/* Main Cutaway + ControlDock grid */}
      <div className="overview-grid">
        <section className="s-card overview-unit-card">
          <div className="s-card-head">
            <div>
              <h2>Anlæg &amp; Luftstrømme</h2>
              <p>{plantSubtitle(hw, driverMode)}</p>
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
              <button
                type="button"
                className="chip mobile-diagram-toggle"
                style={{ cursor: "pointer" }}
                onClick={() => onChangeDiagramStyle(diagramStyle === "hch5" ? "classic" : "hch5")}
                title="Skift mellem samlet 3D HCH5-kort og klassisk tegning"
              >
                {diagramStyle === "hch5" ? "Vis Klassisk" : "Vis HCH5 3D"}
              </button>
              <span className="chip">
                {controller.actual_bypass === true || unit.bypass_active === true
                  ? "Bypass åben"
                  : "Varmegenvinding"}
              </span>
            </div>
          </div>

          {alarms.length > 0 && (
            <div
              role="alert"
              style={{
                display: "flex",
                flexDirection: "column",
                gap: "6px",
                marginBottom: "14px",
                padding: "11px 14px",
                borderRadius: "12px",
                background: "var(--accent-amber-soft)",
                border: "1px solid var(--accent-amber)",
                fontSize: "0.82rem",
              }}
            >
              {alarms.map(alarm => (
                <div
                  key={alarm.code}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: "8px",
                    color:
                      alarm.severity === "critical"
                        ? "var(--accent-red)"
                        : "var(--accent-amber)",
                    fontWeight: 600,
                  }}
                >
                  <AlertTriangle size={15} style={{ flexShrink: 0 }} />
                  <span>{alarm.text}</span>
                </div>
              ))}
            </div>
          )}

          {diagramStyle === "hch5" ? (
            <Hch5StudioCutaway
              unit={unit}
              controller={controller}
              activeZone={zone}
              onSelectZone={setZone}
              onOpenChart={setChartKey}
            />
          ) : (
            <UnitCutaway
              unit={unit}
              controller={controller}
              activeZone={zone}
              onSelectZone={setZone}
              onOpenChart={setChartKey}
            />
          )}
        </section>

        <ControlDock
          unit={unit}
          controller={controller}
          csrf={csrf}
          onUpdated={onUpdated}
          onOpenAfterheat={hw.afterheat && canOpen("setup") ? () => onNavigate("setup", "afterheat") : undefined}
        />
      </div>

      {/* Room comfort rings */}
      {rooms.length > 0 && (
        <section style={{ marginTop: "22px" }} aria-label="Luften i rummene lige nu">
          <div
            style={{
              display: "flex",
              alignItems: "baseline",
              justifyContent: "space-between",
              gap: "12px",
              flexWrap: "wrap",
            }}
          >
            <div>
              <h2 style={{ margin: 0, fontSize: "1.05rem", fontWeight: 650 }}>
                Luften i rummene lige nu
              </h2>
              <p
                style={{
                  margin: "3px 0 0",
                  fontSize: "0.8rem",
                  color: "var(--text-secondary)",
                }}
              >
                Ringen viser, hvor tæt hvert rum er på grænsen for automatisk opjustering
              </p>
            </div>
          </div>

          <div className="rooms-grid">
            {rooms.map(room => (
              <RoomStatusCard
                key={room.name}
                room={room}
                onInspect={() => setZone("indoor")}
              />
            ))}
          </div>
        </section>
      )}

      <InspectorDrawer
        zone={zone}
        unit={unit}
        controller={controller}
        onClose={() => setZone(null)}
        onNavigate={onNavigate}
        canOpen={canOpen}
      />

      <SensorChartModal
        sensorKey={chartKey}
        unit={unit}
        controller={controller}
        onClose={() => setChartKey(null)}
      />
    </>
  );
}
