import { useState } from "react";
import {
  Flame,
  Luggage,
  Minus,
  Plus,
  Power,
  Snowflake,
  Trees,
  Wind,
  Zap,
} from "lucide-react";
import { postJson } from "../api";
import {
  formatRemaining,
  fmtInt,
  fmtTemp,
  num,
  str,
  type Dict,
  valveInfo,
  valveDockNote,
  valveDriverShort,
} from "../types";
import { ValveTakeoverNotice } from "./ValveStatus";
import { ValveGauge } from "./ValveGauge";
import { ModelProgressLine } from "./ModelProgressLine";
import { hardwareProfile } from "../hardware";

interface ControlDockProps {
  unit: Dict;
  controller: Dict;
  csrf?: string | null;
  onUpdated: (nextController?: Dict) => void;
  /** Åbner eftervarmens detaljer (modellen, algoritmerne). */
  onOpenAfterheat?: () => void;
}

export function ControlDock({ unit, controller, csrf, onUpdated, onOpenAfterheat }: ControlDockProps) {
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const sendPatch = async (key: string, patch: Dict) => {
    setBusyKey(key);
    setErrorMsg(null);
    try {
      const next = await postJson<Dict>("/api/controller/config", patch, csrf);
      onUpdated(next);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Kunne ikke sende kommando");
    } finally {
      setBusyKey(null);
    }
  };

  // Ventilation steps & mode
  const maxSteps = num(controller.fan_step_count) === 4 ? 4 : 6;
  const steps = Array.from({ length: maxSteps }, (_, i) => i + 1);
  const mode = str(controller.mode, "local_auto");
  const isManual = mode === "manual";
  const isAuto = !isManual;
  const standbyActive = controller.standby_active === true;
  const effectiveLevel = num(controller.effective_level);
  const manualLevel = num(controller.manual_level);
  const smartOnline = controller.smart_inputs_online === true;
  const autoModeTarget = smartOnline ? "smart_auto" : "local_auto";
  const reasonText = str(
    controller.effective_reason,
    standbyActive ? "Anlægget er sat i standby" : "Automatisk behovsstyring aktiv",
  );

  // Afterheat thermostat
  const hw = hardwareProfile(controller);
  const frostLockActive =
    controller.afterheat_frost_lock === true || controller.frost_lock_active === true;
  const frostFloor = Math.ceil(
    num(controller.afterheat_frost_lock_floor) ?? num(controller.frost_lock_min_setpoint_c) ?? 18,
  );
  const minSetpoint = frostLockActive ? Math.max(10, Math.min(35, frostFloor)) : 10;
  const maxSetpoint = 35;

  const afterheatEnabled = frostLockActive || controller.afterheat_enabled !== false;
  const rawSetpoint = num(controller.afterheat_setpoint) ?? 20;
  const shownSetpoint = frostLockActive
    ? Math.max(rawSetpoint, minSetpoint)
    : rawSetpoint;

  const afterheatLevel = num(controller.afterheat_level);
  const valve = valveInfo(controller);
  // Ventilbjælken under termostaten: når Shelly'en styrer/tager over, eller når HAC1's åbning kendes.
  const showValveBar = hw.valve && (valve.controller !== "hac1" || valve.pct !== null);
  const afterheatPowerW = num(controller.afterheat_power_w);
  const afterheatAlgoLabel = str(controller.afterheat_algorithm_label);
  const afterheatActive =
    controller.actual_afterheat === true || unit.afterheat_active === true;

  const stepTemp = (delta: number) => {
    const base = afterheatEnabled ? shownSetpoint : Math.max(minSetpoint, 20);
    const next = Math.max(minSetpoint, Math.min(maxSetpoint, Math.round((base + delta) * 2) / 2));
    void sendPatch("afterheat-temp", {
      afterheat_enabled: true,
      afterheat_setpoint: next,
    });
  };

  const toggleAfterheat = () => {
    if (frostLockActive && afterheatEnabled) return;
    if (afterheatEnabled) {
      void sendPatch("afterheat-toggle", { afterheat_enabled: false });
    } else {
      void sendPatch("afterheat-toggle", {
        afterheat_enabled: true,
        afterheat_setpoint: Math.max(minSetpoint, rawSetpoint),
      });
    }
  };

  // Quick modes
  const quickBoostSec = num(controller.quick_boost_remaining_seconds);
  const quickBoostActive =
    (quickBoostSec !== null && quickBoostSec > 0) ||
    controller.quick_boost_active === true;

  const fireplaceSec = num(controller.fireplace_remaining_seconds);
  const fireplaceActive =
    controller.actual_fireplace === true ||
    controller.fireplace === true ||
    unit.fireplace === true;

  const coolSec = num(controller.cool_boost_remaining_seconds);
  const coolActive =
    (coolSec !== null && coolSec > 0) || controller.cool_boost_active === true;

  const bonfireSec = num(controller.bonfire_remaining_seconds);
  const bonfireActive =
    controller.bonfire_active === true ||
    (bonfireSec !== null && bonfireSec > 0);

  const standbySec = num(controller.standby_remaining_seconds);
  const vacationActive = controller.vacation_enabled === true;

  const busy = busyKey !== null;

  return (
    <section className="s-card" style={{ display: "flex", flexDirection: "column", gap: "18px" }}>
      <div className="s-card-head" style={{ marginBottom: 0 }}>
        <div>
          <h2>Styring &amp; Hurtig-tilstande</h2>
          <p>{hw.afterheat ? "Direkte kontrol af ventilation, eftervarme og sær-tilstande" : "Direkte kontrol af ventilation og sær-tilstande"}</p>
        </div>
        {busy && (
          <span className="chip" style={{ fontSize: "0.73rem" }}>
            Gemmer…
          </span>
        )}
      </div>

      {/* Ventilationstrin */}
      <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            fontSize: "0.8rem",
            fontWeight: 600,
            color: "var(--text-secondary)",
          }}
        >
          <span>Ventilationstrin</span>
          <span className="tabular" style={{ color: "var(--text-primary)" }}>
            {standbyActive
              ? "Standby"
              : effectiveLevel !== null
                ? `Trin ${fmtInt(effectiveLevel)} af ${maxSteps}`
                : "Afventer"}
          </span>
        </div>

        <div
          className={`step-seg${maxSteps === 4 ? " four-steps" : ""}`}
          role="group"
          aria-label="Vælg ventilationstrin"
        >
          <button
            type="button"
            className={`step-btn${isAuto && !standbyActive ? " selected" : ""}`}
            disabled={busy}
            onClick={() =>
              void sendPatch("mode-auto", {
                mode: autoModeTarget,
                ...(standbyActive ? { standby_minutes: 0 } : {}),
              })
            }
            title={smartOnline ? "Smart Auto (rum + sensorer)" : "Lokal Auto"}
          >
            Auto
          </button>
          {steps.map(n => {
            const isManualSelected =
              !standbyActive &&
              isManual &&
              (effectiveLevel === n || (effectiveLevel === null && manualLevel === n));
            const isAutoRunning = !standbyActive && isAuto && effectiveLevel === n;
            return (
              <button
                key={n}
                type="button"
                className={`step-btn${isManualSelected ? " selected" : ""}${isAutoRunning ? " auto-running" : ""}`}
                disabled={busy}
                onClick={() =>
                  void sendPatch(`step-${n}`, {
                    mode: "manual",
                    manual_level: n,
                    ...(standbyActive ? { standby_minutes: 0 } : {}),
                  })
                }
                aria-label={`Trin ${n}`}
                aria-pressed={isManualSelected}
              >
                {n}
              </button>
            );
          })}
        </div>

        <div
          style={{
            fontSize: "0.79rem",
            color: "var(--text-secondary)",
            lineHeight: 1.35,
            padding: "2px 2px 0",
          }}
        >
          {reasonText}
        </div>
      </div>

      {/* Eftervarme-termostat */}
      {hw.afterheat && (
      <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            fontSize: "0.8rem",
            fontWeight: 600,
            color: "var(--text-secondary)",
          }}
        >
          <span>Eftervarme-termostat</span>
          <span
            className="tabular"
            style={{
              color: !afterheatActive
                ? "var(--text-muted)"
                : valve.controller !== "hac1"
                  ? "var(--accent-teal)"
                  : "var(--accent-amber)",
            }}
          >
            {showValveBar
              ? valve.controller === "shelly"
                ? "0–10 V · Shelly styrer"
                : valve.controller === "starting"
                  ? "0–10 V · Shelly tager over"
                  : valveDriverShort(valve)
              : !hw.hac1 ? "" : afterheatLevel !== null ? `HAC 1 trin ${fmtInt(afterheatLevel)}/10` : "HAC 1"}
            {afterheatPowerW !== null ? ` · ${fmtInt(afterheatPowerW, "W")}` : ""}
          </span>
        </div>
        {hw.valve && valve.takeover && <ValveTakeoverNotice info={valve} compact />}

        <div className="thermo-row">
          <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
            <button
              type="button"
              className="round-step"
              aria-label="Sænk eftervarmemål"
              disabled={busy || !afterheatEnabled || shownSetpoint - 0.5 < minSetpoint}
              onClick={() => stepTemp(-0.5)}
            >
              <Minus size={16} />
            </button>
            <div style={{ minWidth: "82px", textAlign: "center" }}>
              <div
                className="thermo-val"
                style={{
                  color: afterheatEnabled ? "var(--text-primary)" : "var(--text-muted)",
                }}
              >
                {afterheatEnabled ? fmtTemp(shownSetpoint, shownSetpoint % 1 === 0 ? 0 : 1) : "Fra"}
              </div>
              <div className="thermo-caption" title="Hvordan eftervarmen styres">
                {afterheatAlgoLabel || "Mål for indblæsning"}
              </div>
            </div>
            <button
              type="button"
              className="round-step"
              aria-label="Hæv eftervarmemål"
              disabled={busy || (afterheatEnabled && shownSetpoint + 0.5 > maxSetpoint)}
              onClick={() => stepTemp(0.5)}
            >
              <Plus size={16} />
            </button>
          </div>

          <button
            type="button"
            className={afterheatEnabled ? "btn-secondary" : "btn-ghost"}
            style={{
              padding: "8px 11px",
              borderColor: afterheatEnabled ? "var(--border-strong)" : "var(--border-subtle)",
            }}
            disabled={busy || (frostLockActive && afterheatEnabled)}
            title={frostLockActive ? "Frostlås aktiv: eftervarme kan ikke slukkes" : undefined}
            onClick={toggleAfterheat}
          >
            <Power size={14} />
            <span>{afterheatEnabled ? "Til" : "Fra"}</span>
          </button>
        </div>

        <ModelProgressLine controller={controller} onOpen={onOpenAfterheat} />

        {frostLockActive && (
          <div style={{ fontSize: "0.75rem", color: "var(--accent-blue)" }}>
            Frostlås aktiv (min. {fmtTemp(minSetpoint, 0)})
          </div>
        )}

        {showValveBar && <ValveGauge info={valve} dock note={valveDockNote(valve, controller)} />}
      </div>
      )}

      {/* Hurtig-tilstande */}
      <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
        <span
          style={{
            fontSize: "0.8rem",
            fontWeight: 600,
            color: "var(--text-secondary)",
          }}
        >
          Hurtig-tilstande
        </span>

        <div className="mode-pills">
          <button
            type="button"
            className={`mode-pill-btn${quickBoostActive ? " active" : ""}`}
            disabled={busy}
            onClick={() =>
              void sendPatch("quick-boost", {
                quick_boost_minutes: quickBoostActive ? 0 : 15,
              })
            }
          >
            <span style={{ display: "flex", alignItems: "center", gap: "8px" }}>
              <Zap size={16} />
              <span>Quick Boost</span>
            </span>
            <small className="tabular" style={{ opacity: 0.85, fontSize: "0.73rem" }}>
              {quickBoostActive ? formatRemaining(quickBoostSec) || "Aktiv" : "15 min"}
            </small>
          </button>

          <button
            type="button"
            className={`mode-pill-btn${fireplaceActive ? " active" : ""}`}
            disabled={busy}
            onClick={() =>
              void sendPatch("fireplace", {
                fireplace_minutes: fireplaceActive ? 0 : 30,
                fireplace: !fireplaceActive,
              })
            }
          >
            <span style={{ display: "flex", alignItems: "center", gap: "8px" }}>
              <Flame size={16} />
              <span>Pejs / Brændeovn</span>
            </span>
            <small className="tabular" style={{ opacity: 0.85, fontSize: "0.73rem" }}>
              {fireplaceActive ? formatRemaining(fireplaceSec) || "Aktiv" : "30 min"}
            </small>
          </button>

          <button
            type="button"
            className={`mode-pill-btn${coolActive ? " active-cool" : ""}`}
            disabled={busy || frostLockActive}
            title={frostLockActive ? "Spærret under frostlås" : "Åbner bypass og køler i 60 min"}
            onClick={() =>
              void sendPatch("cool-boost", {
                cool_boost_minutes: coolActive ? 0 : 60,
              })
            }
          >
            <span style={{ display: "flex", alignItems: "center", gap: "8px" }}>
              <Snowflake size={16} />
              <span>Køl (Bypass)</span>
            </span>
            <small className="tabular" style={{ opacity: 0.85, fontSize: "0.73rem" }}>
              {frostLockActive
                ? "Frostlås"
                : coolActive
                  ? formatRemaining(coolSec) || "Aktiv"
                  : "60 min"}
            </small>
          </button>

          <button
            type="button"
            className={`mode-pill-btn${bonfireActive ? " active" : ""}`}
            disabled={busy}
            title="Pauser ventilationen mod røg udefra"
            onClick={() =>
              void sendPatch("bonfire", {
                bonfire_minutes: bonfireActive ? 0 : 60,
              })
            }
          >
            <span style={{ display: "flex", alignItems: "center", gap: "8px" }}>
              <Trees size={16} />
              <span>Bål i haven</span>
            </span>
            <small className="tabular" style={{ opacity: 0.85, fontSize: "0.73rem" }}>
              {bonfireActive ? formatRemaining(bonfireSec) || "Stoppet" : "60 min"}
            </small>
          </button>

          <button
            type="button"
            className={`mode-pill-btn${standbyActive ? " active" : ""}`}
            disabled={busy}
            onClick={() =>
              void sendPatch("standby", {
                standby_minutes: standbyActive ? 0 : 120,
              })
            }
          >
            <span style={{ display: "flex", alignItems: "center", gap: "8px" }}>
              <Wind size={16} />
              <span>Standby</span>
            </span>
            <small className="tabular" style={{ opacity: 0.85, fontSize: "0.73rem" }}>
              {standbyActive ? formatRemaining(standbySec) || "Slukket" : "120 min"}
            </small>
          </button>

          <button
            type="button"
            className={`mode-pill-btn${vacationActive ? " active-cool" : ""}`}
            disabled={busy}
            onClick={() =>
              void sendPatch("vacation", {
                vacation_enabled: !vacationActive,
              })
            }
          >
            <span style={{ display: "flex", alignItems: "center", gap: "8px" }}>
              <Luggage size={16} />
              <span>Ferie</span>
            </span>
            <small className="tabular" style={{ opacity: 0.85, fontSize: "0.73rem" }}>
              {vacationActive ? "Aktiv" : "Fra"}
            </small>
          </button>
        </div>
      </div>

      {errorMsg && (
        <div
          role="alert"
          style={{
            padding: "9px 12px",
            borderRadius: "10px",
            background: "var(--accent-red-soft)",
            color: "var(--accent-red)",
            fontSize: "0.8rem",
            fontWeight: 560,
          }}
        >
          {errorMsg}
        </div>
      )}
    </section>
  );
}
