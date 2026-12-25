import { useCallback, useMemo, useState, type CSSProperties, type ReactNode } from "react";
import { Check, RotateCcw, Save } from "lucide-react";
import { postJson } from "../api";
import { num, type Dict } from "../types";
import { CardHeader, type IconTone } from "./FeatureCard";

function valuesEqual(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (typeof a === "number" && typeof b === "number") {
    return Math.abs(a - b) < 1e-9;
  }
  return false;
}

export function SectionCard({
  title,
  subtitle,
  icon,
  badge,
  tone,
  id,
  children,
}: {
  title: string;
  subtitle?: string;
  icon: ReactNode;
  badge?: ReactNode;
  tone?: IconTone;
  id?: string;
  children: ReactNode;
}) {
  return (
    <article className="s-card" id={id}>
      <CardHeader icon={icon} title={title} description={subtitle} tone={tone} side={badge} />
      {children}
    </article>
  );
}

/**
 * Talfelter i controllerens indstillinger. Et felt her skal have et gyldigt tal,
 * før der kan gemmes; felter, der ikke er rørt, betyder intet. Derfor kan alle
 * formularer bruge samme liste.
 */
export const CONTROLLER_NUMERIC_KEYS: ReadonlySet<string> = new Set<string>([
  // Komfort
  "afterheat_setpoint",
  "co2_setpoint",
  "rh_setpoint",
  "air_quality_max_level",
  "local_normal_level",
  "local_min_level",
  "local_max_level",
  "dry_tier1_rh",
  "dry_tier1_level",
  "dry_tier2_rh",
  "dry_tier2_level",
  "dry_co2_release_ppm",
  "dry_release_step_ppm",
  "bathroom_rh_setpoint",
  "bathroom_max_level",
  "cooling_room_setpoint",
  "cooling_outdoor_min",
  "cooling_level",
  "fireplace_auto_on_temp",
  "fireplace_afterrun_minutes",
  // Opsætning
  "afterheat_pi_band",
  "afterheat_pi_min_dwell_ticks",
  "afterheat_soft_floor_k",
  "afterheat_shelly_watchdog_s",
  "afterheat_shelly_renew_s",
  "afterheat_valve_min_percent",
  "afterheat_valve_max_percent",
  "afterheat_shelly_relay_min_w",
  "afterheat_valve_pulse_low_percent",
  "afterheat_valve_pulse_high_percent",
  "afterheat_valve_pulse_period_s",
  "afterheat_valve_motor_s_per_percent",
  "afterheat_valve_crack_percent",
  "afterheat_hard_floor_k",
  "frost_lock_outdoor_c",
  "frost_lock_coil_c",
  "frost_lock_min_setpoint_c",
  "fan_step_count",
  "balance_extract_excess_percent",
  "balance_duct_ratio",
  "airflow_max_m3h",
  "t2_offset_k",
  "overpressure_target_pa",
  "overpressure_max_minutes",
  "house_pressure_stack_height_m",
  "house_pressure_zero_offset_pa",
  "night_cool_forecast_c",
  "night_cool_today_c",
  "night_cool_season_c",
  "night_cool_delta_k",
  "night_cool_min_indoor_c",
  "night_cool_level",
  "peak_price_max_level",
  "peak_price_threshold_dkk",
]);

export function useControllerConfigForm({
  controller,
  csrf,
  numericKeys = CONTROLLER_NUMERIC_KEYS,
  onUpdated,
}: {
  controller: Dict;
  csrf?: string | null;
  numericKeys?: ReadonlySet<string>;
  onUpdated: (next?: Dict) => void;
}) {
  const [edits, setEdits] = useState<Record<string, unknown>>({});
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const [saveOk, setSaveOk] = useState(false);

  const val = useCallback(
    (key: string): unknown => (key in edits ? edits[key] : controller[key]),
    [edits, controller],
  );

  const boolVal = useCallback(
    (key: string, defaultValue = false): boolean => {
      const raw = val(key);
      return typeof raw === "boolean" ? raw : defaultValue;
    },
    [val],
  );

  const numInputVal = useCallback(
    (key: string, fallback: number): string | number => {
      const raw = val(key);
      if (raw === "") return "";
      const parsed = num(raw);
      return parsed !== null ? parsed : fallback;
    },
    [val],
  );

  const numVal = useCallback(
    (key: string, fallback: number): number => {
      const parsed = num(val(key));
      return parsed !== null ? parsed : fallback;
    },
    [val],
  );

  const strVal = useCallback(
    (key: string, fallback: string): string => {
      const raw = val(key);
      return typeof raw === "string" && raw !== "" ? raw : fallback;
    },
    [val],
  );

  const setField = useCallback((key: string, nextValue: unknown) => {
    setSaveOk(false);
    setSaveError("");
    setEdits(prev => ({ ...prev, [key]: nextValue }));
  }, []);

  const setNumberField = useCallback((key: string, rawText: string) => {
    setSaveOk(false);
    setSaveError("");
    if (rawText.trim() === "") {
      setEdits(prev => ({ ...prev, [key]: "" }));
      return;
    }
    const parsed = Number(rawText.replace(",", "."));
    if (Number.isFinite(parsed)) {
      setEdits(prev => ({ ...prev, [key]: parsed }));
    }
  }, []);

  const { patch, invalidKeys } = useMemo(() => {
    const nextPatch: Dict = {};
    const bad: string[] = [];
    for (const [key, draftValue] of Object.entries(edits)) {
      if (numericKeys.has(key)) {
        if (draftValue === "" || typeof draftValue !== "number" || !Number.isFinite(draftValue)) {
          bad.push(key);
          continue;
        }
      }
      if (!valuesEqual(draftValue, controller[key])) {
        nextPatch[key] = draftValue;
      }
    }
    return { patch: nextPatch, invalidKeys: bad };
  }, [edits, controller, numericKeys]);

  const changedCount = Object.keys(patch).length;
  const hasUnsaved = changedCount > 0 || invalidKeys.length > 0;

  const handleCancel = useCallback(() => {
    setEdits({});
    setSaveError("");
    setSaveOk(false);
  }, []);

  const handleSave = useCallback(async () => {
    if (!csrf) {
      setSaveError("Manglende sikkerhedstoken (CSRF) — genindlæs siden eller log ind igen.");
      return;
    }
    if (invalidKeys.length > 0) {
      setSaveError("Udfyld alle redigerede talfelter med gyldige værdier før du gemmer.");
      return;
    }
    if (changedCount === 0) return;

    setSaving(true);
    setSaveError("");
    setSaveOk(false);
    try {
      const res = await postJson<Dict>("/api/controller/config", patch, csrf);
      setEdits({});
      setSaveOk(true);
      onUpdated(res);
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : "Kunne ikke gemme ændringer");
    } finally {
      setSaving(false);
    }
  }, [csrf, invalidKeys.length, changedCount, patch, onUpdated]);

  return {
    val,
    boolVal,
    numInputVal,
    numVal,
    strVal,
    setField,
    setNumberField,
    saving,
    saveError,
    saveOk,
    invalidKeys,
    changedCount,
    hasUnsaved,
    handleCancel,
    handleSave,
  };
}

/** Det, useControllerConfigForm giver tilbage: kortene får det som `form`. */
export type ControllerForm = ReturnType<typeof useControllerConfigForm>;

/** Antal blæsertrin (4 eller 6) i kladden. */
export function formStepCount(form: ControllerForm): 4 | 6 {
  return form.numVal("fan_step_count", 4) === 6 ? 6 : 4;
}

/**
 * En side med kort, der deler én kladde: "Gemt"-besked øverst, kortene (to
 * kolonner på brede skærme) og én gem-bjælke, der kun sender de ændrede felter.
 */
export function ControllerFormPage({
  form,
  lead,
  footer,
  children,
}: {
  form: ControllerForm;
  /** Første kort i kolonnerne (fx et kort, der gemmer straks). */
  lead?: ReactNode;
  /** Under kortene, før gem-bjælken. */
  footer?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      <ControllerSaveStatus visible={form.saveOk && !form.hasUnsaved} />
      <div className="panel-flow">
        {lead}
        {children}
      </div>
      {footer}
      <ControllerSaveBar
        hasUnsaved={form.hasUnsaved}
        changedCount={form.changedCount}
        invalidCount={form.invalidKeys.length}
        saving={form.saving}
        saveError={form.saveError}
        onCancel={form.handleCancel}
        onSave={() => void form.handleSave()}
      />
    </div>
  );
}

/** En linje med forklaring og et flueben (felt i kladden). */
export function SwitchRow({
  title,
  help,
  checked,
  onChange,
  style,
}: {
  title: string;
  help: string;
  checked: boolean;
  onChange: (next: boolean) => void;
  style?: CSSProperties;
}) {
  return (
    <label className="switch-row" style={style}>
      <div>
        <div style={{ fontSize: "0.85rem", fontWeight: 600 }}>{title}</div>
        <div style={{ fontSize: "0.74rem", color: "var(--text-secondary)" }}>{help}</div>
      </div>
      <input type="checkbox" checked={checked} onChange={e => onChange(e.target.checked)} />
    </label>
  );
}

/** Et talfelt bundet til et felt i kladden. */
export function NumberField({
  form,
  id,
  field,
  label,
  fallback,
  min,
  max,
  step,
  help,
}: {
  form: ControllerForm;
  id: string;
  field: string;
  label: string;
  fallback: number;
  min: number;
  max: number;
  step: number;
  help?: string;
}) {
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        type="number"
        min={min}
        max={max}
        step={step}
        value={form.numInputVal(field, fallback)}
        onChange={e => form.setNumberField(field, e.target.value)}
      />
      {help && <small>{help}</small>}
    </div>
  );
}

export function ControllerSaveStatus({ visible }: { visible: boolean }) {
  if (!visible) return null;
  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        gap: 8,
        padding: "10px 16px",
        borderRadius: 12,
        background: "var(--accent-teal-soft)",
        border: "1px solid var(--accent-teal)",
        color: "var(--accent-teal)",
        fontSize: "0.84rem",
        fontWeight: 600,
      }}
      role="status"
    >
      <Check size={16} /> Ændringerne er gemt og sendt til styringen.
    </div>
  );
}

export function ControllerSaveBar({
  hasUnsaved,
  changedCount,
  invalidCount,
  saving,
  saveError,
  onCancel,
  onSave,
}: {
  hasUnsaved: boolean;
  changedCount: number;
  invalidCount: number;
  saving: boolean;
  saveError: string;
  onCancel: () => void;
  onSave: () => void;
}) {
  if (!hasUnsaved) return null;
  return (
    <div className="save-bar" role="region" aria-label="Ikke-gemte ændringer">
      <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
        <strong style={{ fontSize: "0.88rem" }}>
          {changedCount > 0
            ? `${changedCount} ${changedCount === 1 ? "ændring" : "ændringer"} klar til at blive gemt`
            : "Kontrollér indtastede værdier"}
        </strong>
        {saveError ? (
          <span style={{ fontSize: "0.77rem", color: "var(--accent-red)" }}>{saveError}</span>
        ) : (
          <span style={{ fontSize: "0.76rem", color: "var(--text-secondary)" }}>
            Kun de ændrede indstillinger sendes til controlleren.
          </span>
        )}
      </div>
      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
        <button type="button" className="btn-secondary" disabled={saving} onClick={onCancel}>
          <RotateCcw size={14} /> Annullér
        </button>
        <button
          type="button"
          className="btn-primary"
          disabled={saving || invalidCount > 0 || changedCount === 0}
          onClick={onSave}
        >
          <Save size={14} /> {saving ? "Gemmer…" : "Gem ændringer"}
        </button>
      </div>
    </div>
  );
}
