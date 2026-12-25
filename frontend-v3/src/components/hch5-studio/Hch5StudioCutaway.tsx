import { useEffect, useId, useMemo, useRef, useState, type CSSProperties } from "react";
import { hardwareProfile } from "../../hardware";
import {
  fmt,
  fmtInt,
  fmtTemp,
  formatRemaining,
  num,
  str,
  valveInfo,
  type Dict,
  type InspectorZone,
  type SensorChartKey,
} from "../../types";
import { Hch5FluidEngine } from "./hch5FluidEngine";
import { airColour, airRange, buildHch5StudioSvg } from "./hch5Geometry";
import "./hch5Studio.css";

export interface Hch5StudioCutawayProps {
  unit: Dict;
  controller: Dict;
  activeZone: InspectorZone;
  onSelectZone: (zone: InspectorZone) => void;
  onOpenChart: (key: SensorChartKey) => void;
}

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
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

function MiniFanIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="M12 12c0-3.6 2.8-6.4 5.5-4.7 2.2 1.4.4 5.5-5.5 4.7zm0 0c3.6 0 6.4 2.8 4.7 5.5-1.4 2.2-5.5.4-4.7-5.5zm0 0c0 3.6-2.8 6.4-5.5 4.7-2.2-1.4-.4-5.5 5.5-4.7zm0 0c-3.6 0-6.4-2.8-4.7-5.5 1.4-2.2 5.5-.4 4.7 5.5z" />
      <circle cx="12" cy="12" r="2.2" fill="var(--bg-surface-solid, #131b2c)" />
    </svg>
  );
}

export function Hch5StudioCutaway({
  unit,
  controller,
  onSelectZone,
  onOpenChart,
}: Hch5StudioCutawayProps) {
  const rawId = useId();
  const uid = useMemo(() => `hch5s${rawId.replace(/[^a-zA-Z0-9]/g, "")}`, [rawId]);
  const [xray, setXray] = useState(false);
  const [simMode, setSimMode] = useState<null | "bypass" | "fireplace">(null);
  const [simFilter, setSimFilter] = useState<null | "warn" | "bad">(null);

  const deckRef = useRef<HTMLDivElement | null>(null);
  const svgHostRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const fluidRef = useRef<Hch5FluidEngine | null>(null);

  const hw = hardwareProfile(controller);
  const showAfterheat = hw.afterheat;
  const showWater =
    str(controller.afterheat_coil) !== "electric" &&
    str(controller.afterheat_coil_type) !== "electric";

  // Build the static SVG shell once per hardware capability so animations never reset on live polls.
  const svgMarkup = useMemo(
    () => buildHch5StudioSvg(uid, { showAfterheat, showWater, showBus: true }),
    [uid, showAfterheat, showWater],
  );

  useEffect(() => {
    if (svgHostRef.current) {
      svgHostRef.current.innerHTML = svgMarkup;
    }
  }, [svgMarkup]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const engine = new Hch5FluidEngine(canvas);
    fluidRef.current = engine;
    return () => {
      engine.destroy();
      fluidRef.current = null;
    };
  }, []);

  // Delegate clicks inside the persistent SVG to Studio v3's InspectorDrawer and SensorChartModal.
  useEffect(() => {
    const host = svgHostRef.current;
    if (!host) return;
    const onClick = (ev: MouseEvent) => {
      const target = ev.target as Element | null;
      const chartEl = target?.closest?.("[data-chart]") as HTMLElement | null;
      if (chartEl?.dataset.chart) {
        onOpenChart(chartEl.dataset.chart as SensorChartKey);
        return;
      }
      const zoneEl = target?.closest?.("[data-zone]") as HTMLElement | null;
      if (zoneEl?.dataset.zone) {
        onSelectZone(zoneEl.dataset.zone as InspectorZone);
      }
    };
    host.addEventListener("click", onClick);
    return () => host.removeEventListener("click", onClick);
  }, [onOpenChart, onSelectZone]);

  // Live telemetry mapped from Dantherm Control gateway/unit payload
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
  const atticTemp = resolveAtticTemp(controller);

  const recoveryPct =
    num(controller.supply_recovery_percent) ?? num(unit.heat_recovery_efficiency);
  const recoveredW = num(controller.recovered_heat_w);
  const supplyAirflow = num(controller.supply_airflow_estimate_m3h);
  const supplyPct = num(controller.actual_fan_supply_percent) ?? num(unit.fan_supply_percent);
  const supplyRpm = num(controller.actual_fan_supply_rpm) ?? num(unit.fan_supply_rpm);
  const extractPct = num(controller.actual_fan_extract_percent) ?? num(unit.fan_extract_percent);
  const extractRpm = num(controller.actual_fan_extract_rpm) ?? num(unit.fan_extract_rpm);
  const unitPowerW = num(controller.unit_power_w);
  const effLevel = num(controller.effective_level) ?? 2;

  const co2 = num(controller.max_room_co2) ?? num(unit.co2);
  const indoorRh =
    num(controller.indoor_rh_average) ??
    num(controller.dry_protection_indoor_rh) ??
    num(unit.humidity);

  const filterSat = num(controller.filter_saturation_percent);
  const filterLife = num(controller.filter_life_percent) ?? num(unit.filter_life_percent);
  const filterRemainingPct = filterLife !== null ? filterLife : filterSat !== null ? Math.max(0, 100 - filterSat) : null;

  const bypassOpen = controller.actual_bypass === true || unit.bypass_active === true;
  const bypassDir = str(controller.actual_bypass_travel_direction).toLowerCase();
  const bypassMoving = bypassDir === "opening" || bypassDir === "closing";
  const bypassSec = num(controller.actual_bypass_travel_seconds);
  const bypassTotal = num(controller.actual_bypass_travel_expected_seconds) ?? 180;
  const bypassTravelPct =
    bypassMoving && bypassSec !== null && bypassTotal > 0
      ? clamp(Math.round((bypassSec / bypassTotal) * 100), 0, 100)
      : null;
  const bypassRemainingS =
    bypassMoving && bypassSec !== null && bypassTotal > 0
      ? Math.max(0, Math.round(bypassTotal - bypassSec))
      : null;

  const realBypassShare = bypassMoving && bypassTravelPct !== null
    ? bypassDir === "opening"
      ? bypassTravelPct / 100
      : 1 - bypassTravelPct / 100
    : bypassOpen
      ? 1
      : 0;

  const simBypass = simMode === "bypass";
  const effBypassOpen = simBypass || bypassOpen;
  const effBypassMoving = !simBypass && bypassMoving;
  const effBypassShare = simBypass ? 1 : realBypassShare;
  const effFireplace =
    simMode === "fireplace" ||
    controller.actual_fireplace === true ||
    controller.fireplace === true ||
    unit.fireplace === true ||
    controller.fireplace_active === true;

  const standby = controller.standby_active === true;
  const running =
    !standby &&
    ((supplyPct !== null && supplyPct > 0) ||
      (extractPct !== null && extractPct > 0) ||
      (unitPowerW !== null && unitPowerW > 4));
  const speedRate = clamp(0.42 + ((effLevel || 2) / 6) * 1.15, 0.4, 1.85);
  const fanDur = running ? `${(2.0 / speedRate).toFixed(2)}s` : "0s";

  const valve = valveInfo(controller);
  const afterheatW = num(controller.afterheat_power_w);
  const afterheatLift =
    num(controller.afterheat_temp_lift_c) ??
    (supplyTemp !== null && t2Temp !== null ? Math.max(0, supplyTemp - t2Temp) : null);
  const frostLock =
    showAfterheat && (controller.afterheat_frost_lock === true || controller.frost_lock_active === true);
  const frostFloor =
    num(controller.afterheat_frost_lock_floor) ?? num(controller.frost_lock_min_setpoint_c) ?? 18;
  const afterheatActive =
    showAfterheat &&
    !simBypass &&
    (controller.actual_afterheat === true ||
      unit.afterheat_active === true ||
      (valve.pct !== null && valve.pct > 1));
  const lockout =
    controller.actual_afterheat_outdoor_lockout === true ||
    controller.afterheat_summer_lockout === true;
  const rs485Healthy = controller.rs485_healthy !== false;
  const hxFrost =
    !effBypassOpen &&
    (controller.actual_unit_frost_protection === true || unit.unit_frost_protection === true);

  const realFilterBad = filterRemainingPct !== null && filterRemainingPct <= 10;
  const realFilterWarn = !realFilterBad && filterRemainingPct !== null && filterRemainingPct <= 30;
  const isFilterBad = simFilter ? simFilter === "bad" : realFilterBad;
  const isFilterWarn = simFilter ? simFilter === "warn" : realFilterWarn;

  // Live temperatures (with simulated bypass preview when "Prøv Bypass" is toggled)
  const tOut = outdoorTemp;
  const tBef = simBypass ? tOut : t2Temp;
  const tSup = simBypass ? tOut : supplyTemp;
  const tExt = extractTemp;
  const tExh = simBypass ? tExt : exhaustTemp;
  const hxLift = tBef !== null && tOut !== null ? Math.max(0, tBef - tOut) : null;
  const exhCool = tExt !== null && tExh !== null ? Math.max(0, tExt - tExh) : null;

  // Patch SVG DOM in place on every state update (preserves smooth CSS transitions & 60 FPS canvas).
  useEffect(() => {
    const deck = deckRef.current;
    const svgRoot = svgHostRef.current;
    if (!deck || !svgRoot) return;

    const setSvgText = (key: string, text: string) => {
      for (const el of svgRoot.querySelectorAll(`[data-svg-text="${key}"]`)) {
        if (el.textContent !== text) el.textContent = text;
      }
    };
    const setStop = (key: string, color: string) => {
      const el = svgRoot.querySelector(`[data-grad-stop="${key}"]`);
      if (el) el.setAttribute("stop-color", color);
    };

    const rng = airRange([tOut, tBef, tSup, tExt, tExh]);
    const cOut = airColour(tOut, "#38bdf8", rng);
    const cBef = airColour(tBef, "#14b8a6", rng);
    const cSup = airColour(tSup, "#f97316", rng);
    const cExt = airColour(tExt, "#f43f5e", rng);
    const cExh = airColour(tExh, "#818cf8", rng);

    deck.style.setProperty("--hch5s-bypass-deg", `${(90 * (1 - effBypassShare)).toFixed(1)}deg`);
    deck.style.setProperty("--hch5s-bypass-open", effBypassShare.toFixed(3));
    deck.style.setProperty("--hch5s-core-share", (1 - effBypassShare).toFixed(3));

    const supDur = running ? `${(1.85 / speedRate).toFixed(2)}s` : "0s";
    const extDur = running ? `${(1.85 / (effFireplace ? speedRate * 0.45 : speedRate)).toFixed(2)}s` : "0s";
    const rSup = svgRoot.querySelector(".dt-rotor-supply") as HTMLElement | null;
    const rExt = svgRoot.querySelector(".dt-rotor-extract") as HTMLElement | null;
    if (rSup) rSup.style.animationDuration = supDur;
    if (rExt) rExt.style.animationDuration = extDur;

    setStop("sup-0", cOut);
    setStop("sup-1", cBef);
    setStop("sup-2", cSup);
    setStop("sup-3", cSup);
    setStop("ext-0", cExt);
    setStop("ext-1", cExt);
    setStop("ext-2", cExh);
    setStop("ext-3", cExh);
    setStop("byp-0", cExt);
    setStop("byp-1", cExt);
    setStop("byp-2", cExt);

    // 4-port live thermal heat map
    const setHm = (key: string, col: string) => {
      setStop(key, col);
      setStop(`${key}-mid`, col);
      setStop(`${key}-end`, col);
    };
    setHm("hm-p3", effBypassOpen ? cOut : cExt);
    setHm("hm-p1", cOut);
    setHm("hm-p2", effBypassOpen ? cOut : cBef);
    setHm("hm-p4", effBypassOpen ? cOut : cExh);
    setStop("hm-base-l", effBypassOpen ? cOut : cExt);
    setStop("hm-base-m", effBypassOpen ? cOut : cBef);
    setStop("hm-base-r", cOut);

    const dtSpread = tExt !== null && tOut !== null ? Math.abs(tExt - tOut) : 12;
    const effFactor = recoveryPct !== null ? clamp(recoveryPct / 100, 0.25, 1) : 0.78;
    const spreadFactor = clamp(dtSpread / 14, 0.32, 1);
    const heatMapOp = effBypassOpen ? 0.26 : clamp(0.36 + effFactor * spreadFactor * 0.56, 0.36, 0.94);
    deck.style.setProperty("--hch5s-hx-heat-op", heatMapOp.toFixed(2));

    deck.classList.toggle("is-stopped", !running);
    deck.classList.toggle("is-xray", xray);
    deck.classList.toggle("is-bypass-open", effBypassOpen);
    deck.classList.toggle("is-bypass-moving", effBypassMoving);
    deck.classList.toggle("is-fireplace", effFireplace);
    deck.classList.toggle("is-hx-frost", hxFrost);
    deck.classList.toggle("is-heating", afterheatActive);
    deck.classList.toggle("is-pulse", !simBypass && valve.pulse !== null);
    deck.classList.toggle("is-frost-lock", frostLock);
    deck.classList.toggle("is-bus-active", rs485Healthy);
    deck.classList.toggle("is-filter-warn", isFilterWarn);
    deck.classList.toggle("is-filter-bad", isFilterBad);
    deck.classList.toggle("is-shelly", valve.controller === "shelly" || valve.controller === "starting");
    deck.classList.toggle("is-takeover", Boolean(valve.takeover));

    const lockoutEl = svgRoot.querySelector('[data-el="lockout_badge"]');
    if (lockoutEl) lockoutEl.toggleAttribute("hidden", !lockout);

    // Bypass channel label
    const chLbl = effBypassMoving
      ? bypassDir === "opening"
        ? `Bypass · åbner ${bypassTravelPct ?? ""} %`
        : `Bypass · lukker ${bypassTravelPct ?? ""} %`
      : effBypassOpen
        ? "Bypass-kanal · åben"
        : "Bypass-kanal";
    setSvgText("bypass_channel_lbl", chLbl);

    // Center recovery medallion (r = 61)
    const hxRing = svgRoot.querySelector(".dt-hx-ring");
    const c = 2 * Math.PI * 61;
    if (effBypassMoving) {
      const pct = bypassTravelPct ?? 50;
      setSvgText("hx_eff", `${pct}%`);
      setSvgText("hx_watts", bypassDir === "opening" ? "ÅBNER BYPASS" : "LUKKER BYPASS");
      setSvgText("hx_micro", bypassRemainingS !== null ? `CA. ${formatRemaining(bypassRemainingS)}` : "SPJÆLD KØRER");
      if (hxRing) {
        hxRing.setAttribute("stroke", "#38bdf8");
        hxRing.setAttribute("stroke-dasharray", `${(c * (pct / 100)).toFixed(1)} 400`);
      }
    } else if (effBypassOpen) {
      setSvgText("hx_eff", "BYPASS");
      setSvgText("hx_watts", "FRALUFT UDENOM");
      setSvgText("hx_micro", xray ? "RØNTGEN PÅ" : "VEKSLER");
      if (hxRing) {
        hxRing.setAttribute("stroke", "#38bdf8");
        hxRing.setAttribute("stroke-dasharray", `${c.toFixed(1)} 400`);
      }
    } else {
      setSvgText("hx_eff", recoveryPct !== null ? `${Math.round(recoveryPct)}%` : "—%");
      setSvgText("hx_watts", recoveredW !== null ? `${fmtInt(recoveredW)} W` : "GENVINDING");
      setSvgText("hx_micro", xray ? "RØNTGEN PÅ" : "GENVINDING");
      if (hxRing) {
        hxRing.setAttribute("stroke", "#22c55e");
        hxRing.setAttribute("stroke-dasharray", `${(c * clamp((recoveryPct ?? 0) / 100, 0, 1)).toFixed(1)} 400`);
      }
    }

    // Dynamic afterheat driver box (Shelly vs HAC 1 reserve vs HAC 1)
    if (valve.controller === "shelly") {
      setSvgText("driver_box_title", "0–10 V Shelly");
      setSvgText("driver_box_sub", "Direkte styring");
    } else if (valve.controller === "starting") {
      setSvgText("driver_box_title", "0–10 V Shelly");
      setSvgText("driver_box_sub", "Overtager…");
    } else if (valve.takeover) {
      setSvgText("driver_box_title", "HAC 1 (reserve)");
      setSvgText("driver_box_sub", "Har overtaget");
    } else {
      setSvgText("driver_box_title", "HAC 1 styring");
      setSvgText("driver_box_sub", "Modbus 0x40");
    }

    // Overlaid Afterheat Motor Valve with active pulse span (low–high %) on zoomed ring!
    const hasBand = !simBypass && valve.pulse !== null && valve.pulse.high > valve.pulse.low;
    const zTop = hasBand ? valve.zTop : 100;
    const vActual = simBypass ? 0 : valve.actual ?? valve.pct;
    const vEff = simBypass ? 0 : valve.effective ?? vActual;
    const vMain = hasBand && vEff !== null ? vEff : vActual;
    const vFrac = vMain !== null ? clamp(vMain / zTop, 0, 1) : afterheatActive ? 0.35 : 0;
    const vMainTxt = hasBand && vEff !== null
      ? `${fmt(vEff, 1)}%`
      : vActual !== null
        ? `${Math.round(vActual)}%`
        : afterheatActive
          ? "PÅ"
          : "0%";
    setSvgText("valve_mini", vMainTxt);
    const pctEl = svgRoot.querySelector('[data-el="valve_pct_txt"]');
    if (pctEl) pctEl.classList.toggle("is-dec", vMainTxt.includes(","));

    const capEl = svgRoot.querySelector('[data-el="valve_cap_txt"]');
    const capTxt =
      hasBand && valve.pulse
        ? `${Math.round(valve.pulse.low)}–${Math.round(valve.pulse.high)}%`
        : valve.controller === "shelly"
          ? "SHELLY"
          : valve.takeover
            ? "RESERVE"
            : "HAC1";
    setSvgText("valve_cap", capTxt);
    if (capEl) capEl.classList.toggle("is-band", hasBand);

    deck.style.setProperty("--hch5s-valve-deg", `${(clamp((vActual ?? 0) / 100, 0, 1) * 90).toFixed(1)}deg`);
    const vc = 2 * Math.PI * 42;
    const vArc = svgRoot.querySelector(".dt-valve-arc");
    if (vArc) {
      vArc.setAttribute("stroke-dasharray", `${(vc * vFrac).toFixed(1)} 280`);
      vArc.setAttribute("stroke", vFrac <= 0.01 ? "#475569" : (vMain ?? 0) >= 60 ? "#ef4444" : "#f97316");
    }
    const vBand = svgRoot.querySelector('[data-el="valve_band"]');
    if (vBand) {
      if (hasBand && valve.pulse) {
        const loFrac = clamp(valve.pulse.low / zTop, 0, 1);
        const hiFrac = clamp(valve.pulse.high / zTop, 0, 1);
        const spanLen = Math.max(6, (hiFrac - loFrac) * vc);
        vBand.setAttribute("stroke-dasharray", `${spanLen.toFixed(1)} 280`);
        vBand.setAttribute("stroke-dashoffset", `${(-loFrac * vc).toFixed(1)}`);
        vBand.setAttribute("opacity", "0.78");
      } else {
        vBand.setAttribute("opacity", "0");
      }
    }
    const vNow = svgRoot.querySelector('[data-el="valve_now_wrap"]') as SVGGElement | null;
    if (vNow) {
      if (hasBand && vActual !== null) {
        const nowDeg = clamp(vActual / zTop, 0, 1) * 360;
        vNow.style.transform = `rotate(${nowDeg.toFixed(1)}deg)`;
        vNow.setAttribute("opacity", "1");
      } else {
        vNow.setAttribute("opacity", "0");
      }
    }

    const ahInfoParts: string[] = [];
    if (simBypass) {
      ahInfoParts.push("Bypass åben · Ikke aktiv");
    } else {
      if (hasBand && vActual !== null) ahInfoParts.push(`nu ${Math.round(vActual)}%`);
      if (afterheatLift !== null && afterheatLift > 0.05) ahInfoParts.push(`+${fmt(afterheatLift, 1)}°`);
      if (afterheatW !== null && afterheatW > 0) ahInfoParts.push(`${fmtInt(afterheatW)} W`);
      if (flowTemp !== null && returnTemp !== null) {
        ahInfoParts.push(`${Math.round(flowTemp)}°/${Math.round(returnTemp)}°`);
      }
      if (!ahInfoParts.length) ahInfoParts.push(afterheatActive ? "Eftervarme aktiv" : "Eftervarme standby");
    }
    setSvgText("afterheat_info", ahInfoParts.join(" · "));

    setSvgText(
      "frost_pin",
      frostLock
        ? `❄ LÅS · ${frostTemp !== null ? `${fmt(frostTemp, 1)}°` : `${Math.round(frostFloor)}°`}`
        : `❄ ${frostTemp !== null ? `${fmt(frostTemp, 1)}°` : "—"}`,
    );

    const isLight = document.documentElement.dataset.theme === "light";
    fluidRef.current?.update({
      running,
      speed: speedRate,
      bypassShare: effBypassShare,
      xray,
      showAfterheat,
      lightMode: isLight,
      colors: { out: cOut, bef: cBef, sup: cSup, ext: cExt, exh: cExh },
    });
  }, [
    svgMarkup, tOut, tBef, tSup, tExt, tExh, effBypassShare, effBypassOpen, effBypassMoving,
    bypassDir, bypassTravelPct, bypassRemainingS, running, speedRate, effFireplace, recoveryPct,
    recoveredW, xray, hxFrost, afterheatActive, frostLock, frostFloor, frostTemp, lockout,
    rs485Healthy, isFilterWarn, isFilterBad, simBypass, valve, afterheatLift, afterheatW,
    flowTemp, returnTemp, showAfterheat,
  ]);

  const anySim = simMode !== null || simFilter !== null;

  return (
    <div className="hch5s-wrap">
      <div className="hch5s-toolbar">
        {anySim && <span className="hch5s-sim-badge">Forhåndsvisning · rører ikke anlægget</span>}
        <div className="hch5s-tools" role="group" aria-label="Visningsværktøjer">
          <button
            type="button"
            className={`hch5s-tool-btn${xray ? " is-on" : ""}`}
            onClick={() => setXray(v => !v)}
          >
            Røntgen
          </button>
          <button
            type="button"
            className={`hch5s-tool-btn${simMode === "bypass" ? " is-sim" : ""}`}
            onClick={() => setSimMode(m => (m === "bypass" ? null : "bypass"))}
          >
            Prøv Bypass
          </button>
          <button
            type="button"
            className={`hch5s-tool-btn${simMode === "fireplace" ? " is-sim" : ""}`}
            onClick={() => setSimMode(m => (m === "fireplace" ? null : "fireplace"))}
          >
            Prøv Pejs
          </button>
          <button
            type="button"
            className={`hch5s-tool-btn${simFilter !== null ? " is-sim" : ""}`}
            onClick={() => setSimFilter(f => (f === null ? "warn" : f === "warn" ? "bad" : null))}
          >
            {simFilter === "warn" ? "Filter: Snart" : simFilter === "bad" ? "Filter: Skift!" : "Prøv Filter"}
          </button>
        </div>
      </div>

      {frostLock && (
        <div className="hch5s-frost-strip">
          <span>❄ Frostsikring aktiv (min. {Math.round(frostFloor)} °C) · Beskytter vandvarmefladen mod frost</span>
        </div>
      )}

      <div className="hch5s-deck" ref={deckRef}>
        {/* Top 3 symmetric cards (T3 | Animated Fans | T1) */}
        <div className="hch5s-row">
          <button
            type="button"
            className="hch5s-tcard"
            style={{ "--tc-accent": "#c084fc" } as CSSProperties}
            onClick={() => onOpenChart("extract")}
          >
            <div className="hch5s-tcard-head">
              <span className="hch5s-tcard-name"><i className="hch5s-tcard-dot" />Udsugning · <b>T3</b></span>
              <span className="hch5s-tcard-dir">Fra huset →</span>
            </div>
            <div className="hch5s-tcard-body">
              <div className="hch5s-tcard-val">{fmtTemp(tExt)}</div>
              <div className="hch5s-tcard-meta">
                <div className="hch5s-tcard-sub">{effBypassOpen ? "Gennem bund-bypass" : "Afgiver varme i veksler"}</div>
                <div className="hch5s-tcard-pills">
                  {co2 !== null && <span className="hch5s-tcard-pill">CO₂ {fmtInt(co2)}</span>}
                  {indoorRh !== null && <span className="hch5s-tcard-pill">Fugt {Math.round(indoorRh)}%</span>}
                </div>
              </div>
            </div>
          </button>

          <div
            className={`hch5s-tcard hch5s-fans-card${running ? "" : " is-stopped"}`}
            style={{ "--tc-accent": "#38bdf8", "--fan-dur": fanDur } as CSSProperties}
          >
            <div className="hch5s-tcard-head">
              <span className="hch5s-tcard-name"><i className="hch5s-tcard-dot" />Ventilatorer</span>
              <span className="hch5s-tcard-dir">
                {supplyAirflow !== null ? `${fmtInt(supplyAirflow)} m³/h` : `Trin ${Math.round(effLevel)}`}
              </span>
            </div>
            <div className="hch5s-fans-pair">
              <button
                type="button"
                className="hch5s-fan-chip"
                style={{ "--fc": "#38bdf8" } as CSSProperties}
                onClick={() => onOpenChart("fans")}
              >
                <span className="hch5s-fan-ico is-cw"><MiniFanIcon /></span>
                <div className="hch5s-fan-txt">
                  <div className="hch5s-fan-top">
                    <small>Tilluft</small>
                    <span className="hch5s-fan-pct">{supplyPct !== null ? `${Math.round(supplyPct)}%` : "—"}</span>
                  </div>
                  <strong>{supplyRpm !== null ? fmtInt(supplyRpm) : "—"}<em>RPM</em></strong>
                </div>
              </button>
              <button
                type="button"
                className="hch5s-fan-chip"
                style={{ "--fc": "#c084fc" } as CSSProperties}
                onClick={() => onOpenChart("fans")}
              >
                <span className="hch5s-fan-ico is-ccw"><MiniFanIcon /></span>
                <div className="hch5s-fan-txt">
                  <div className="hch5s-fan-top">
                    <small>Fraluft</small>
                    <span className="hch5s-fan-pct">{extractPct !== null ? `${Math.round(extractPct)}%` : "—"}</span>
                  </div>
                  <strong>{extractRpm !== null ? fmtInt(extractRpm) : "—"}<em>RPM</em></strong>
                </div>
              </button>
            </div>
          </div>

          <button
            type="button"
            className="hch5s-tcard"
            style={{ "--tc-accent": "#38bdf8" } as CSSProperties}
            onClick={() => onOpenChart("outdoor")}
          >
            <div className="hch5s-tcard-head">
              <span className="hch5s-tcard-name"><i className="hch5s-tcard-dot" />Udeluft · <b>T1</b></span>
              <span className="hch5s-tcard-dir">← Udefra ind</span>
            </div>
            <div className="hch5s-tcard-body">
              <div className="hch5s-tcard-val">{fmtTemp(tOut)}</div>
              <div className="hch5s-tcard-meta">
                <div className="hch5s-tcard-sub">Altid gennem veksler (P1 → P2)</div>
                <div className="hch5s-tcard-pills">
                  {atticTemp !== null && <span className="hch5s-tcard-pill">Loft {fmt(atticTemp, 1)}°</span>}
                </div>
              </div>
            </div>
          </button>
        </div>

        {/* Pixel-locked 2.5D HCH5 SVG + 60 FPS High-DPI Fluid Canvas */}
        <div className="hch5s-stage-viewport">
          <div className="hch5s-svg-host" ref={svgHostRef} />
          <canvas className="hch5s-fluid-canvas" ref={canvasRef} aria-hidden="true" />
        </div>

        {/* Bottom 3 symmetric cards (Indblæsning T2AH | Før eftervarme T2 | Afkast T4) */}
        <div className="hch5s-row">
          <button
            type="button"
            className="hch5s-tcard"
            style={{ "--tc-accent": simBypass ? "#38bdf8" : "#f97316" } as CSSProperties}
            onClick={() => onOpenChart("afterHeater")}
          >
            <div className="hch5s-tcard-head">
              <span className="hch5s-tcard-name">
                <i className="hch5s-tcard-dot" />Indblæsning · <b>{showAfterheat ? "T2AH" : "T2"}</b>
              </span>
              <span className="hch5s-tcard-dir">← Ind i huset</span>
            </div>
            <div className="hch5s-tcard-body">
              <div className="hch5s-tcard-val">{fmtTemp(tSup)}</div>
              <div className="hch5s-tcard-meta">
                <div className="hch5s-tcard-sub">
                  {simBypass ? (
                    "Bypass åben · direkte udeluft"
                  ) : afterheatLift !== null && afterheatLift > 0.05 ? (
                    <>Efter flade · <b>+{fmt(afterheatLift, 1)} °C</b></>
                  ) : (
                    "Frisk luft ind i huset"
                  )}
                </div>
                <div className="hch5s-tcard-pills">
                  {!simBypass && afterheatW !== null && afterheatW > 0 && (
                    <span className="hch5s-tcard-pill">{fmtInt(afterheatW)} W</span>
                  )}
                  {filterRemainingPct !== null && (
                    <span className="hch5s-tcard-pill">Filter {Math.round(filterRemainingPct)}%</span>
                  )}
                </div>
              </div>
            </div>
          </button>

          {showAfterheat ? (
            <button
              type="button"
              className="hch5s-tcard"
              style={{ "--tc-accent": "#14b8a6" } as CSSProperties}
              onClick={() => onOpenChart("beforeHeater")}
            >
              <div className="hch5s-tcard-head">
                <span className="hch5s-tcard-name"><i className="hch5s-tcard-dot" />Før eftervarme · <b>T2</b></span>
                <span className="hch5s-tcard-dir">Efter veksler</span>
              </div>
              <div className="hch5s-tcard-body">
                <div className="hch5s-tcard-val">{fmtTemp(tBef)}</div>
                <div className="hch5s-tcard-meta">
                  <div className="hch5s-tcard-sub">
                    {simBypass ? (
                      "Bypass åben · ingen genvinding"
                    ) : hxLift !== null ? (
                      <>Hævet <b>+{fmt(hxLift, 1)} °C</b> i veksler</>
                    ) : (
                      "Fra varmeveksler (P2)"
                    )}
                  </div>
                  <div className="hch5s-tcard-pills">
                    {!simBypass && recoveryPct !== null && (
                      <span className="hch5s-tcard-pill">Genv. {Math.round(recoveryPct)}%</span>
                    )}
                    {!simBypass && recoveredW !== null && (
                      <span className="hch5s-tcard-pill">{fmtInt(recoveredW)} W</span>
                    )}
                  </div>
                </div>
              </div>
            </button>
          ) : (
            <div />
          )}

          <button
            type="button"
            className="hch5s-tcard"
            style={{ "--tc-accent": "#818cf8" } as CSSProperties}
            onClick={() => onOpenChart("exhaust")}
          >
            <div className="hch5s-tcard-head">
              <span className="hch5s-tcard-name"><i className="hch5s-tcard-dot" />Afkast · <b>T4</b></span>
              <span className="hch5s-tcard-dir">Ud i det fri →</span>
            </div>
            <div className="hch5s-tcard-body">
              <div className="hch5s-tcard-val">{fmtTemp(tExh)}</div>
              <div className="hch5s-tcard-meta">
                <div className="hch5s-tcard-sub">
                  {exhCool !== null ? <>Kølet <b>{fmt(exhCool, 1)} °C</b> før afkast</> : "Brugt luft ud i det fri"}
                </div>
                <div className="hch5s-tcard-pills">
                  {unitPowerW !== null && <span className="hch5s-tcard-pill">{fmt(unitPowerW, 1)} W</span>}
                </div>
              </div>
            </div>
          </button>
        </div>
      </div>
    </div>
  );
}
