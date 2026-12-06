import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import {
  Activity,
  Check,
  Droplets,
  ExternalLink,
  Flame,
  Gauge,
  Home,
  RotateCcw,
  Save,
  ShowerHead,
  SlidersHorizontal,
  Snowflake,
  Thermometer,
  Wind,
  Wrench,
} from "lucide-react";
import { fetchJson, postJson } from "../api";
import { fmt, fmtInt, num, str, type Dict } from "../types";

type SettingsMode = "everyday" | "technician";

interface BathroomStatusItem {
  name: string;
  humidity: number | null;
  rh_setpoint: number;
  rh_end: number;
  max_level: number;
  state: string;
  drying_minutes: number | null;
}

interface RoomOverviewItem {
  id: string;
  name: string;
  type: string;
  priority: string;
  control: boolean;
  enabled: boolean;
  co2_limit?: number | null;
}

const NUMERIC_KEYS = new Set<string>([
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
  "afterheat_pi_band",
  "afterheat_pi_min_dwell_ticks",
  "afterheat_soft_floor_k",
  "afterheat_hard_floor_k",
  "frost_lock_outdoor_c",
  "frost_lock_coil_c",
  "frost_lock_min_setpoint_c",
  "fan_step_count",
  "balance_extract_excess_percent",
  "balance_duct_ratio",
  "airflow_max_m3h",
  "cooling_room_setpoint",
  "cooling_outdoor_min",
  "cooling_level",
  "fireplace_auto_on_temp",
  "fireplace_afterrun_minutes",
  "t2_offset_k",
]);

const ALGORITHMS: { key: string; label: string; help: string }[] = [
  { key: "mpc", label: "Forudseende (MPC)", help: "Beregner 12 minutter frem og vælger det trin, der holder luften tættest på målet uden kuldefald." },
  { key: "mpc_simple", label: "Forudseende enkel", help: "Beregner 6 minutter frem med én enkel model; foretrækker hellere lidt varmere end for kold luft." },
  { key: "standard", label: "Standard (Pi-pilot)", help: "Holder indblæsningen i komfortbåndet og veksler mellem to trin, når intet trin rammer præcist." },
  { key: "pid", label: "Klassisk regulator (PID)", help: "Justerer ud fra afvigelse, varighed og ændringshastighed." },
  { key: "tpi", label: "Tidsdeling (TPI)", help: "Deler tiden mellem de to nærmeste trin i faste 6-minutters runder." },
  { key: "heat_power", label: "Varmeeffekt", help: "Vælger trin ud fra hvert trins aktuelle varmeeffekt og finjusterer løbende." },
];

const ROOM_ROLE_LABELS: Record<string, string> = {
  normal: "Stue/Værelse",
  bedroom: "Soverum",
  kitchen: "Køkken",
  bathroom: "Badeværelse",
  source: "Kilde",
  source_stove: "Kilde",
  outdoor: "Ude",
  extract: "Udsugning (måling)",
  duct_extract: "Udsugning (måling)",
  excluded: "Ikke ventileret",
  unventilated: "Ikke ventileret",
};

const BATHROOM_STATE_LABELS: Record<string, { label: string; color: string; bg: string }> = {
  drying: { label: "Tørrer ud", color: "var(--accent-blue)", bg: "var(--accent-blue-soft)" },
  normal: { label: "Normal", color: "var(--accent-teal)", bg: "var(--accent-teal-soft)" },
  expired: { label: "Tid udløbet", color: "var(--accent-amber)", bg: "var(--accent-amber-soft)" },
  view_only: { label: "Kun visning", color: "var(--text-secondary)", bg: "var(--bg-elevated)" },
  no_humidity: { label: "Ingen fugtmåling", color: "var(--text-muted)", bg: "var(--bg-elevated)" },
};

const DRY_STATE_LABELS: Record<string, string> = {
  active: "Aktiv · begrænser luftskifte",
  held: "Aktiv (holder minimumstid)",
  standby: "Standby",
  not_drying: "Passiv · udeluften tørrer ikke inde",
  humidity_demand: "Sluppet · høj fugt kræver udluftning",
  co2_high: "Sluppet · høj CO₂",
  co2_wait: "Afventer CO₂-fald",
  waiting: "Starter snart",
  sensor_missing: "Inaktiv · mangler sensordata",
  disabled: "Slået fra",
};

function valuesEqual(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (typeof a === "number" && typeof b === "number") {
    return Math.abs(a - b) < 1e-9;
  }
  return false;
}

function SectionCard({
  title,
  subtitle,
  icon,
  badge,
  children,
}: {
  title: string;
  subtitle?: string;
  icon: ReactNode;
  badge?: ReactNode;
  children: ReactNode;
}) {
  return (
    <article className="s-card">
      <div className="s-card-head">
        <div style={{ display: "flex", alignItems: "flex-start", gap: 11 }}>
          <div
            style={{
              width: 34,
              height: 34,
              borderRadius: 10,
              display: "grid",
              placeItems: "center",
              background: "var(--accent-blue-soft)",
              color: "var(--accent-blue)",
              flexShrink: 0,
              marginTop: 1,
            }}
            aria-hidden="true"
          >
            {icon}
          </div>
          <div>
            <h2>{title}</h2>
            {subtitle && <p>{subtitle}</p>}
          </div>
        </div>
        {badge}
      </div>
      {children}
    </article>
  );
}

export function SettingsView({
  controller,
  csrf,
  onUpdated,
}: {
  controller: Dict;
  csrf?: string | null;
  onUpdated: (next?: Dict) => void;
}) {
  const [mode, setMode] = useState<SettingsMode>("everyday");
  const [edits, setEdits] = useState<Record<string, unknown>>({});
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const [saveOk, setSaveOk] = useState(false);

  const [rooms, setRooms] = useState<RoomOverviewItem[]>([]);
  const [roomsLoading, setRoomsLoading] = useState(true);
  const [roomsError, setRoomsError] = useState("");

  const loadRooms = useCallback(async () => {
    setRoomsLoading(true);
    setRoomsError("");
    try {
      const res = await fetchJson<{ rooms?: RoomOverviewItem[] }>("/api/controller/rooms?catalog=0");
      setRooms(Array.isArray(res?.rooms) ? res.rooms : []);
    } catch (err) {
      setRoomsError(err instanceof Error ? err.message : "Kunne ikke hente rum");
    } finally {
      setRoomsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadRooms();
  }, [loadRooms]);

  const val = useCallback(
    (key: string): unknown => (key in edits ? edits[key] : controller[key]),
    [edits, controller],
  );

  const boolVal = (key: string, defaultValue = false): boolean => {
    const raw = val(key);
    if (typeof raw === "boolean") return raw;
    return defaultValue;
  };

  const numInputVal = (key: string, fallback: number): string | number => {
    const raw = val(key);
    if (raw === "") return "";
    const parsed = num(raw);
    return parsed !== null ? parsed : fallback;
  };

  const numVal = (key: string, fallback: number): number => {
    const parsed = num(val(key));
    return parsed !== null ? parsed : fallback;
  };

  const strVal = (key: string, fallback: string): string => {
    const raw = val(key);
    return typeof raw === "string" && raw !== "" ? raw : fallback;
  };

  const setField = (key: string, nextValue: unknown) => {
    setSaveOk(false);
    setSaveError("");
    setEdits(prev => ({ ...prev, [key]: nextValue }));
  };

  const setNumberField = (key: string, rawText: string) => {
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
  };

  const { patch, invalidKeys } = useMemo(() => {
    const nextPatch: Dict = {};
    const bad: string[] = [];
    for (const [key, draftValue] of Object.entries(edits)) {
      if (NUMERIC_KEYS.has(key)) {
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
  }, [edits, controller]);

  const changedCount = Object.keys(patch).length;
  const hasUnsaved = changedCount > 0 || invalidKeys.length > 0;

  const handleCancel = () => {
    setEdits({});
    setSaveError("");
    setSaveOk(false);
  };

  const handleSave = async () => {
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
  };

  const stepCount = numVal("fan_step_count", 4) === 6 ? 6 : 4;
  const dryEnabled = boolVal("dry_protection_enabled", false);
  const dryDynamic = boolVal("dry_dynamic_enabled", false);
  const dryCo2Soft = boolVal("dry_co2_soft_enabled", false);
  const dryStepsEnabled = boolVal("dry_release_steps_enabled", false);
  const afterheatEnabled = boolVal("afterheat_enabled", true);
  const piMode = strVal("afterheat_control_mode", "native") === "pi";
  const balanceEnabled = boolVal("balance_enabled", false);
  const ratioMode = strVal("balance_ratio_mode", "auto");

  const bathrooms = (Array.isArray(controller.bathroom_status) ? controller.bathroom_status : []) as BathroomStatusItem[];

  const dryStateKey = str(controller.dry_protection_state, "disabled");
  const dryStateLabel = controller.dry_release_active === true
    ? `Skruer blidt op (højst trin ${fmtInt(controller.dry_release_cap_level ?? controller.effective_level)})`
    : DRY_STATE_LABELS[dryStateKey] ?? dryStateKey;

  const frostKnown = typeof controller.afterheat_frost_lock === "boolean" || typeof controller.frost_lock_active === "boolean";
  const frostActive = controller.afterheat_frost_lock === true || controller.frost_lock_active === true;
  const frostFloor = num(controller.afterheat_frost_lock_floor) ?? numVal("frost_lock_min_setpoint_c", 18);
  const frostReason = str(controller.afterheat_frost_lock_reason ?? controller.frost_lock_reason);
  const frostEnforced = controller.afterheat_frost_lock_enforced !== false;

  const balanceLearned = (controller.balance_learned ?? {}) as Dict;
  const balanceLive = (controller.balance_live ?? {}) as Dict;
  const learnedRatio = num(balanceLearned.ratio_in_use) ?? num(balanceLearned.ratio);
  const learnedConf = str(balanceLearned.confidence);
  const confLabel = learnedConf === "ok" ? "Sikker" : learnedConf === "low" ? "Foreløbig" : "Ingen målinger endnu";

  const t2Suggested = num(controller.t2_offset_suggested_k);

  return (
    <section style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      {/* Top header + Everyday vs Technician segmented toggle */}
      <div
        className="s-card"
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 16,
          flexWrap: "wrap",
          padding: "16px 20px",
        }}
      >
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <SlidersHorizontal size={17} style={{ color: "var(--accent-blue)" }} />
            <h1 style={{ margin: 0, fontSize: "1.18rem", fontWeight: 680, letterSpacing: "-0.02em" }}>
              Komfort & Teknik
            </h1>
          </div>
          <p style={{ margin: "4px 0 0", fontSize: "0.82rem", color: "var(--text-secondary)" }}>
            {mode === "everyday"
              ? "Rolig hverdagsstyring af temperatur, luftkvalitet, tør vinterluft og badeværelser."
              : "Avancerede regulatorparametre, frostsikring, blæsertrin, frikøling og pejs."}
          </p>
        </div>

        <div
          className="theme-seg"
          role="tablist"
          aria-label="Vælg visningsniveau"
          style={{
            gridTemplateColumns: "repeat(2, minmax(0, 1fr))",
            minWidth: "min(100%, 380px)",
            padding: 4,
          }}
        >
          <button
            type="button"
            role="tab"
            aria-selected={mode === "everyday"}
            className={mode === "everyday" ? "active" : ""}
            onClick={() => setMode("everyday")}
            style={{ padding: "8px 14px", fontSize: "0.82rem" }}
          >
            <Home size={14} /> Hverdag (Komfort)
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "technician"}
            className={mode === "technician" ? "active" : ""}
            onClick={() => setMode("technician")}
            style={{ padding: "8px 14px", fontSize: "0.82rem" }}
          >
            <Wrench size={14} /> Tekniker & Indregulering
          </button>
        </div>
      </div>

      {saveOk && !hasUnsaved && (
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
      )}

      {mode === "everyday" ? (
        <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
          {/* 1. Eftervarme & Luftkvalitet */}
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(340px, 1fr))",
              gap: 18,
              alignItems: "start",
            }}
          >
            <SectionCard
              title="Eftervarme måltemperatur"
              subtitle="Ønsket indblæsningstemperatur fra varmefladen"
              icon={<Thermometer size={18} />}
            >
              <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                <label className="switch-row">
                  <div>
                    <div style={{ fontSize: "0.86rem", fontWeight: 600 }}>Eftervarme aktiv</div>
                    <div style={{ fontSize: "0.75rem", color: "var(--text-secondary)" }}>
                      Varmer frisk indblæsningsluft op mod måltemperaturen
                    </div>
                  </div>
                  <input
                    type="checkbox"
                    checked={afterheatEnabled}
                    onChange={e => setField("afterheat_enabled", e.target.checked)}
                  />
                </label>

                <div className="field">
                  <label htmlFor="set-afterheat-sp">Måltemperatur (°C)</label>
                  <input
                    id="set-afterheat-sp"
                    type="number"
                    min={10}
                    max={30}
                    step={0.5}
                    disabled={!afterheatEnabled}
                    value={numInputVal("afterheat_setpoint", 20)}
                    onChange={e => setNumberField("afterheat_setpoint", e.target.value)}
                  />
                  <small>
                    Typisk 19–22 °C. Anlægget varmer ikke, når udetemperaturen er 15 °C eller derover.
                  </small>
                </div>
              </div>
            </SectionCard>

            <SectionCard
              title="Luftkvalitet & ventilationstrin"
              subtitle="Hvornår automatikken skruer op for frisk luft"
              icon={<Wind size={18} />}
            >
              <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))" }}>
                <div className="field">
                  <label htmlFor="set-co2">CO₂-grænse (ppm)</label>
                  <input
                    id="set-co2"
                    type="number"
                    min={500}
                    max={2000}
                    step={50}
                    value={numInputVal("co2_setpoint", 800)}
                    onChange={e => setNumberField("co2_setpoint", e.target.value)}
                  />
                  <small>Skruer op, når et rum passerer grænsen.</small>
                </div>

                <div className="field">
                  <label htmlFor="set-rh">Fugtgrænse (%)</label>
                  <input
                    id="set-rh"
                    type="number"
                    min={30}
                    max={85}
                    step={1}
                    value={numInputVal("rh_setpoint", 55)}
                    onChange={e => setNumberField("rh_setpoint", e.target.value)}
                  />
                  <small>Generel grænse for opholdsrum.</small>
                </div>

                <div className="field">
                  <label htmlFor="set-aq-max">Højeste trin ved luftkvalitet</label>
                  <input
                    id="set-aq-max"
                    type="number"
                    min={1}
                    max={stepCount}
                    step={1}
                    value={numInputVal("air_quality_max_level", stepCount)}
                    onChange={e => setNumberField("air_quality_max_level", e.target.value)}
                  />
                  <small>Maks. trin for CO₂ og alm. fugt (1–{stepCount}).</small>
                </div>

                <div className="field">
                  <label htmlFor="set-local-normal">Grundtrin</label>
                  <input
                    id="set-local-normal"
                    type="number"
                    min={1}
                    max={stepCount}
                    step={1}
                    value={numInputVal("local_normal_level", Math.min(3, stepCount))}
                    onChange={e => setNumberField("local_normal_level", e.target.value)}
                  />
                  <small>Standardtrin ved god luft.</small>
                </div>

                <div className="field">
                  <label htmlFor="set-local-min">Mindste trin</label>
                  <input
                    id="set-local-min"
                    type="number"
                    min={1}
                    max={stepCount}
                    step={1}
                    value={numInputVal("local_min_level", 1)}
                    onChange={e => setNumberField("local_min_level", e.target.value)}
                  />
                  <small>Automatikken går aldrig lavere.</small>
                </div>

                <div className="field">
                  <label htmlFor="set-local-max">Højeste trin</label>
                  <input
                    id="set-local-max"
                    type="number"
                    min={1}
                    max={stepCount}
                    step={1}
                    value={numInputVal("local_max_level", stepCount)}
                    onChange={e => setNumberField("local_max_level", e.target.value)}
                  />
                  <small>Automatikken går aldrig højere.</small>
                </div>
              </div>
            </SectionCard>
          </div>

          {/* 2. Tør luft om vinteren */}
          <SectionCard
            title="Tør luft om vinteren"
            subtitle="Holder på husets naturlige fugt og sparer varme, når udeluften er kold og tør"
            icon={<Droplets size={18} />}
            badge={
              <span
                className="chip"
                style={{
                  background: controller.dry_protection_active === true ? "var(--accent-amber-soft)" : "var(--bg-elevated)",
                  color: controller.dry_protection_active === true ? "var(--accent-amber)" : "var(--text-secondary)",
                }}
              >
                {dryStateLabel}
              </span>
            }
          >
            <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))",
                  gap: 10,
                }}
              >
                <label className="switch-row">
                  <div>
                    <div style={{ fontSize: "0.85rem", fontWeight: 600 }}>Begræns ventilation ved tør luft</div>
                    <div style={{ fontSize: "0.74rem", color: "var(--text-secondary)" }}>
                      Undgår unødig udtørring af indeklimaet
                    </div>
                  </div>
                  <input
                    type="checkbox"
                    checked={dryEnabled}
                    onChange={e => setField("dry_protection_enabled", e.target.checked)}
                  />
                </label>

                <label className="switch-row">
                  <div>
                    <div style={{ fontSize: "0.85rem", fontWeight: 600 }}>Dynamisk vinterstyring</div>
                    <div style={{ fontSize: "0.74rem", color: "var(--text-secondary)" }}>
                      Trin efter inde-fugt og kun når udeluften reelt tørrer
                    </div>
                  </div>
                  <input
                    type="checkbox"
                    disabled={!dryEnabled}
                    checked={dryDynamic}
                    onChange={e => setField("dry_dynamic_enabled", e.target.checked)}
                  />
                </label>
              </div>

              {dryEnabled && (
                <>
                  <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))" }}>
                    <div className="field">
                      <label htmlFor="set-dry-t1-rh">Meget tør luft under (% RH)</label>
                      <input
                        id="set-dry-t1-rh"
                        type="number"
                        min={15}
                        max={45}
                        step={0.5}
                        value={numInputVal("dry_tier1_rh", 32)}
                        onChange={e => setNumberField("dry_tier1_rh", e.target.value)}
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="set-dry-t1-lvl">Højst trin (meget tør)</label>
                      <input
                        id="set-dry-t1-lvl"
                        type="number"
                        min={1}
                        max={stepCount}
                        step={1}
                        value={numInputVal("dry_tier1_level", 2)}
                        onChange={e => setNumberField("dry_tier1_level", e.target.value)}
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="set-dry-t2-rh">Tør luft under (% RH)</label>
                      <input
                        id="set-dry-t2-rh"
                        type="number"
                        min={20}
                        max={50}
                        step={0.5}
                        value={numInputVal("dry_tier2_rh", 36)}
                        onChange={e => setNumberField("dry_tier2_rh", e.target.value)}
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="set-dry-t2-lvl">Højst trin (tør luft)</label>
                      <input
                        id="set-dry-t2-lvl"
                        type="number"
                        min={1}
                        max={stepCount}
                        step={1}
                        value={numInputVal("dry_tier2_level", Math.min(3, stepCount))}
                        onChange={e => setNumberField("dry_tier2_level", e.target.value)}
                      />
                    </div>
                  </div>

                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))",
                      gap: 12,
                      alignItems: "start",
                    }}
                  >
                    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                      <label className="switch-row">
                        <div>
                          <div style={{ fontSize: "0.84rem", fontWeight: 600 }}>Blød CO₂-overgang</div>
                          <div style={{ fontSize: "0.73rem", color: "var(--text-secondary)" }}>
                            Lidt CO₂ løfter kun ét trin indtil slip-grænsen
                          </div>
                        </div>
                        <input
                          type="checkbox"
                          checked={dryCo2Soft}
                          onChange={e => setField("dry_co2_soft_enabled", e.target.checked)}
                        />
                      </label>
                      <div className="field">
                        <label htmlFor="set-dry-co2-rel">CO₂ slipper helt over (ppm)</label>
                        <input
                          id="set-dry-co2-rel"
                          type="number"
                          min={600}
                          max={2000}
                          step={50}
                          disabled={!dryCo2Soft}
                          value={numInputVal("dry_co2_release_ppm", 1200)}
                          onChange={e => setNumberField("dry_co2_release_ppm", e.target.value)}
                        />
                      </div>
                    </div>

                    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                      <label className="switch-row">
                        <div>
                          <div style={{ fontSize: "0.84rem", fontWeight: 600 }}>Skru blidt op i trin</div>
                          <div style={{ fontSize: "0.73rem", color: "var(--text-secondary)" }}>
                            Trapper gradvist op pr. CO₂-interval i stedet for fuldt spring
                          </div>
                        </div>
                        <input
                          type="checkbox"
                          checked={dryStepsEnabled}
                          onChange={e => setField("dry_release_steps_enabled", e.target.checked)}
                        />
                      </label>
                      <div className="field">
                        <label htmlFor="set-dry-step-ppm">Ét trin mere for hver (ppm)</label>
                        <input
                          id="set-dry-step-ppm"
                          type="number"
                          min={50}
                          max={500}
                          step={10}
                          disabled={!dryStepsEnabled}
                          value={numInputVal("dry_release_step_ppm", 200)}
                          onChange={e => setNumberField("dry_release_step_ppm", e.target.value)}
                        />
                      </div>
                    </div>
                  </div>
                </>
              )}

              {/* Live status summary */}
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))",
                  gap: 10,
                  padding: "12px 14px",
                  borderRadius: 12,
                  background: "var(--bg-inset)",
                  border: "1px solid var(--border-subtle)",
                }}
              >
                <div>
                  <div style={{ fontSize: "0.73rem", color: "var(--text-muted)" }}>Aktuel vurdering</div>
                  <div style={{ fontSize: "0.84rem", fontWeight: 600, marginTop: 2 }}>
                    {str(controller.dry_reason, dryStateLabel)}
                  </div>
                </div>
                <div>
                  <div style={{ fontSize: "0.73rem", color: "var(--text-muted)" }}>Sparet varme</div>
                  <div className="tabular" style={{ fontSize: "0.95rem", fontWeight: 650, marginTop: 2, color: "var(--accent-teal)" }}>
                    {fmt(controller.dry_heat_saved_w, 0, "W")}
                    {num(controller.dry_heat_saved_kwh_day) !== null && (
                      <span style={{ fontSize: "0.76rem", color: "var(--text-secondary)", fontWeight: 500, marginLeft: 6 }}>
                        ({fmt(controller.dry_heat_saved_kwh_day, 1, "kWh/døgn")})
                      </span>
                    )}
                  </div>
                </div>
                <div>
                  <div style={{ fontSize: "0.73rem", color: "var(--text-muted)" }}>Fugt holdt inde</div>
                  <div className="tabular" style={{ fontSize: "0.95rem", fontWeight: 650, marginTop: 2, color: "var(--accent-blue)" }}>
                    {fmt(controller.dry_moisture_kept_l_day, 1, "l/døgn")}
                  </div>
                </div>
              </div>
            </div>
          </SectionCard>

          {/* 3. Badeværelsestørring */}
          <SectionCard
            title="Badeværelsestørring"
            subtitle="Automatisk udtørring efter bad og hurtig fugtstigning"
            icon={<ShowerHead size={18} />}
          >
            <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))" }}>
                <div className="field">
                  <label htmlFor="set-bath-rh">Fugtgrænse (%)</label>
                  <input
                    id="set-bath-rh"
                    type="number"
                    min={35}
                    max={90}
                    step={1}
                    value={numInputVal("bathroom_rh_setpoint", 65)}
                    onChange={e => setNumberField("bathroom_rh_setpoint", e.target.value)}
                  />
                  <small>Fælles grænse, hvis rummet ikke har sin egen.</small>
                </div>

                <div className="field">
                  <label htmlFor="set-bath-max">Højeste trin ved udtørring</label>
                  <input
                    id="set-bath-max"
                    type="number"
                    min={1}
                    max={stepCount}
                    step={1}
                    value={numInputVal("bathroom_max_level", stepCount)}
                    onChange={e => setNumberField("bathroom_max_level", e.target.value)}
                  />
                  <small>Trapper ned af sig selv, når fugten falder.</small>
                </div>

                <label className="switch-row" style={{ alignSelf: "end" }}>
                  <div>
                    <div style={{ fontSize: "0.84rem", fontWeight: 600 }}>Tør også ud om natten</div>
                    <div style={{ fontSize: "0.73rem", color: "var(--text-secondary)" }}>
                      Tilsidesætter natsænkning ved bad
                    </div>
                  </div>
                  <input
                    type="checkbox"
                    checked={boolVal("bathroom_night_drying", true)}
                    onChange={e => setField("bathroom_night_drying", e.target.checked)}
                  />
                </label>
              </div>

              {bathrooms.length > 0 && (
                <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                  {bathrooms.map(b => {
                    const meta = BATHROOM_STATE_LABELS[b.state] ?? BATHROOM_STATE_LABELS.normal;
                    return (
                      <span
                        key={b.name}
                        className="chip"
                        style={{
                          background: meta.bg,
                          color: meta.color,
                          borderColor: "transparent",
                          padding: "7px 12px",
                        }}
                      >
                        <strong style={{ color: "inherit" }}>{b.name}</strong>
                        <span>· {fmt(b.humidity, 0, "%")}</span>
                        <span>· {meta.label}</span>
                        {b.state === "drying" && b.drying_minutes !== null && (
                          <span>({fmtInt(b.drying_minutes, "min")})</span>
                        )}
                      </span>
                    );
                  })}
                </div>
              )}
            </div>
          </SectionCard>
        </div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
          {/* 1. Eftervarmens regulator */}
          <SectionCard
            title="Eftervarmens regulator"
            subtitle="Valg mellem Pi-styring af HAC1-ventilen eller anlæggets egen regulering"
            icon={<Gauge size={18} />}
            badge={
              <span className="chip">
                Aktiv: <strong>{piMode ? "Pi-styring" : "HAC1 selv"}</strong>
              </span>
            }
          >
            <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                <span style={{ fontSize: "0.82rem", color: "var(--text-secondary)", fontWeight: 580 }}>
                  Reguleringstilstand:
                </span>
                <div className="theme-seg" role="radiogroup" aria-label="Reguleringstilstand" style={{ gridTemplateColumns: "repeat(2, 1fr)", minWidth: 260 }}>
                  <button
                    type="button"
                    role="radio"
                    aria-checked={piMode}
                    className={piMode ? "active" : ""}
                    onClick={() => setField("afterheat_control_mode", "pi")}
                  >
                    Pi-styring (PI/MPC)
                  </button>
                  <button
                    type="button"
                    role="radio"
                    aria-checked={!piMode}
                    className={!piMode ? "active" : ""}
                    onClick={() => setField("afterheat_control_mode", "native")}
                  >
                    HAC1 styrer selv
                  </button>
                </div>
              </div>

              <div className="form-grid">
                <div className="field">
                  <label htmlFor="tech-alg">Reguleringsalgoritme</label>
                  <select
                    id="tech-alg"
                    disabled={!piMode}
                    value={strVal("afterheat_algorithm", "mpc")}
                    onChange={e => setField("afterheat_algorithm", e.target.value)}
                  >
                    {ALGORITHMS.map(a => (
                      <option key={a.key} value={a.key}>
                        {a.label}
                      </option>
                    ))}
                  </select>
                  <small>
                    {ALGORITHMS.find(a => a.key === strVal("afterheat_algorithm", "mpc"))?.help}
                  </small>
                </div>

                <div className="field">
                  <label htmlFor="tech-pi-band">Komfortbånd (± K)</label>
                  <input
                    id="tech-pi-band"
                    type="number"
                    min={0.1}
                    max={1.5}
                    step={0.1}
                    disabled={!piMode}
                    value={numInputVal("afterheat_pi_band", 0.5)}
                    onChange={e => setNumberField("afterheat_pi_band", e.target.value)}
                  />
                  <small>Tolerancebånd før ventiltrinnet skiftes.</small>
                </div>

                <div className="field">
                  <label htmlFor="tech-pi-dwell">Mindste tid pr. trin (ticks / min)</label>
                  <input
                    id="tech-pi-dwell"
                    type="number"
                    min={1}
                    max={10}
                    step={1}
                    disabled={!piMode}
                    value={numInputVal("afterheat_pi_min_dwell_ticks", 3)}
                    onChange={e => setNumberField("afterheat_pi_min_dwell_ticks", e.target.value)}
                  />
                  <small>Antal 1-minutters ticks før nyt trinskift.</small>
                </div>

                <div className="field">
                  <label htmlFor="tech-soft-floor">Blød bundgrænse under mål (K)</label>
                  <input
                    id="tech-soft-floor"
                    type="number"
                    min={0.2}
                    max={1.5}
                    step={0.1}
                    disabled={!piMode}
                    value={numInputVal("afterheat_soft_floor_k", 0.6)}
                    onChange={e => setNumberField("afterheat_soft_floor_k", e.target.value)}
                  />
                  <small>Hvor langt indblæsningen kortvarigt må dykke.</small>
                </div>

                <div className="field">
                  <label htmlFor="tech-hard-floor">Fast bundgrænse under mål (K)</label>
                  <input
                    id="tech-hard-floor"
                    type="number"
                    min={0.4}
                    max={2.5}
                    step={0.1}
                    disabled={!piMode}
                    value={numInputVal("afterheat_hard_floor_k", 1.0)}
                    onChange={e => setNumberField("afterheat_hard_floor_k", e.target.value)}
                  />
                  <small>Absolut undergrænse, hvor der altid skrues op.</small>
                </div>
              </div>
            </div>
          </SectionCard>

          {/* 2. Frostlås (vandflade) */}
          <SectionCard
            title="Frostlås (vandflade)"
            subtitle="Beskytter vandvarmefladen mod frost ved lav ude-, lofts- eller vandtemperatur"
            icon={<Snowflake size={18} />}
            badge={
              <span
                className="chip"
                style={{
                  background: frostActive ? "var(--accent-blue-soft)" : "var(--bg-elevated)",
                  color: frostActive ? "var(--accent-blue)" : "var(--text-secondary)",
                }}
              >
                {!frostKnown ? "Status ukendt" : frostActive ? `Aktiv · min. ${fmt(frostFloor, 1, "°C")}` : "Ikke aktiv"}
              </span>
            }
          >
            <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              <label className="switch-row">
                <div>
                  <div style={{ fontSize: "0.85rem", fontWeight: 600 }}>Frostlås slået til</div>
                  <div style={{ fontSize: "0.74rem", color: "var(--text-secondary)" }}>
                    Spærrer for slukning og frikøling, når vandfladen er udsat for frost
                  </div>
                </div>
                <input
                  type="checkbox"
                  checked={boolVal("frost_lock_enabled", true)}
                  onChange={e => setField("frost_lock_enabled", e.target.checked)}
                />
              </label>

              <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))" }}>
                <div className="field">
                  <label htmlFor="tech-frost-out">Frost ude eller loft (°C)</label>
                  <input
                    id="tech-frost-out"
                    type="number"
                    min={-10}
                    max={10}
                    step={0.5}
                    value={numInputVal("frost_lock_outdoor_c", 3)}
                    onChange={e => setNumberField("frost_lock_outdoor_c", e.target.value)}
                  />
                </div>

                <div className="field">
                  <label htmlFor="tech-frost-coil">Frost ved vandflade (°C)</label>
                  <input
                    id="tech-frost-coil"
                    type="number"
                    min={3}
                    max={15}
                    step={0.5}
                    value={numInputVal("frost_lock_coil_c", 8)}
                    onChange={e => setNumberField("frost_lock_coil_c", e.target.value)}
                  />
                </div>

                <div className="field">
                  <label htmlFor="tech-frost-min">Mindste setpunkt i frost (°C)</label>
                  <input
                    id="tech-frost-min"
                    type="number"
                    min={15}
                    max={25}
                    step={0.5}
                    value={numInputVal("frost_lock_min_setpoint_c", 18)}
                    onChange={e => setNumberField("frost_lock_min_setpoint_c", e.target.value)}
                  />
                </div>
              </div>

              <div className="kv-list" style={{ background: "var(--bg-inset)", padding: "8px 14px", borderRadius: 12, border: "1px solid var(--border-subtle)" }}>
                <div className="kv-row">
                  <span>Frostlås nu</span>
                  <strong>{!frostKnown ? "—" : frostActive ? `Aktiv (min. ${fmt(frostFloor, 1, "°C")})` : "Inaktiv"}</strong>
                </div>
                <div className="kv-row">
                  <span>Årsag</span>
                  <strong>{frostActive && frostReason ? frostReason : "Ingen frostbetingelse"}</strong>
                </div>
                <div className="kv-row">
                  <span>Håndhævelse</span>
                  <strong>{frostEnforced ? "Håndhæves af Pi" : "Ikke håndhævet (Pi er ikke busmaster)"}</strong>
                </div>
              </div>
            </div>
          </SectionCard>

          {/* 3. Blæsertrin & Luftbalance */}
          <SectionCard
            title="Blæsertrin & Luftbalance"
            subtitle="Trinmodel, automatisk udligning af udsugning/indblæsning og maks. luftmængde"
            icon={<Wind size={18} />}
          >
            <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                <span style={{ fontSize: "0.82rem", color: "var(--text-secondary)", fontWeight: 580 }}>
                  Antal blæsertrin:
                </span>
                <div className="theme-seg" role="radiogroup" aria-label="Antal blæsertrin" style={{ gridTemplateColumns: "repeat(2, 1fr)", minWidth: 240 }}>
                  <button
                    type="button"
                    role="radio"
                    aria-checked={stepCount === 4}
                    className={stepCount === 4 ? "active" : ""}
                    onClick={() => setField("fan_step_count", 4)}
                  >
                    4 trin (Dantherm)
                  </button>
                  <button
                    type="button"
                    role="radio"
                    aria-checked={stepCount === 6}
                    className={stepCount === 6 ? "active" : ""}
                    onClick={() => setField("fan_step_count", 6)}
                  >
                    6 trin (udvidet)
                  </button>
                </div>
              </div>

              <label className="switch-row">
                <div>
                  <div style={{ fontSize: "0.85rem", fontWeight: 600 }}>Automatisk luftbalance</div>
                  <div style={{ fontSize: "0.74rem", color: "var(--text-secondary)" }}>
                    Regulerer indblæsningen ud fra udsugning og kanalforhold
                  </div>
                </div>
                <input
                  type="checkbox"
                  checked={balanceEnabled}
                  onChange={e => setField("balance_enabled", e.target.checked)}
                />
              </label>

              <div className="form-grid">
                <div className="field">
                  <label htmlFor="tech-bal-excess">Udsugningsoverskud (%)</label>
                  <input
                    id="tech-bal-excess"
                    type="number"
                    min={-15}
                    max={30}
                    step={0.5}
                    disabled={!balanceEnabled}
                    value={numInputVal("balance_extract_excess_percent", 5)}
                    onChange={e => setNumberField("balance_extract_excess_percent", e.target.value)}
                  />
                  <small>Anbefalet 0–10 % let undertryk for at undgå fugt i konstruktion.</small>
                </div>

                <div className="field">
                  <label htmlFor="tech-bal-mode">Kanalforhold kilde</label>
                  <select
                    id="tech-bal-mode"
                    disabled={!balanceEnabled}
                    value={ratioMode}
                    onChange={e => setField("balance_ratio_mode", e.target.value)}
                  >
                    <option value="auto">Auto (lært fra varmebalance)</option>
                    <option value="fixed">Fast værdi</option>
                  </select>
                </div>

                <div className="field">
                  <label htmlFor="tech-bal-ratio">Fast kanalforhold</label>
                  <input
                    id="tech-bal-ratio"
                    type="number"
                    min={0.7}
                    max={1.5}
                    step={0.01}
                    disabled={!balanceEnabled || ratioMode === "auto"}
                    value={numInputVal("balance_duct_ratio", 1.0)}
                    onChange={e => setNumberField("balance_duct_ratio", e.target.value)}
                  />
                  <small>Indblæsning / udsugning ved ens omdrejninger.</small>
                </div>

                <div className="field">
                  <label htmlFor="tech-airflow-max">Maks. luftmængde (m³/h)</label>
                  <input
                    id="tech-airflow-max"
                    type="number"
                    min={50}
                    max={650}
                    step={10}
                    value={numInputVal("airflow_max_m3h", 350)}
                    onChange={e => setNumberField("airflow_max_m3h", e.target.value)}
                  />
                  <small>Anlæggets kapacitet ved trin {stepCount} (100 %).</small>
                </div>
              </div>

              <div className="kv-list" style={{ background: "var(--bg-inset)", padding: "8px 14px", borderRadius: 12, border: "1px solid var(--border-subtle)" }}>
                <div className="kv-row">
                  <span>Lært kanalforhold</span>
                  <strong>
                    {learnedRatio !== null ? fmt(learnedRatio, 3) : "—"} · {confLabel}
                  </strong>
                </div>
                {str(balanceLive.reason) && (
                  <div className="kv-row">
                    <span>Målestatus</span>
                    <strong>{str(balanceLive.reason)}</strong>
                  </div>
                )}
              </div>
            </div>
          </SectionCard>

          {/* 4. Frikøling & Pejs */}
          <SectionCard
            title="Frikøling, Pejs & T2-kalibrering"
            subtitle="Sommer-bypass, automatisk overtryk ved optænding og følerjustering"
            icon={<Flame size={18} />}
          >
            <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 10 }}>
                <label className="switch-row">
                  <div>
                    <div style={{ fontSize: "0.85rem", fontWeight: 600 }}>Frikøling via bypass</div>
                    <div style={{ fontSize: "0.74rem", color: "var(--text-secondary)" }}>
                      Åbner bypass når det er varmt inde og køligere ude
                    </div>
                  </div>
                  <input
                    type="checkbox"
                    checked={boolVal("cooling_enabled", false)}
                    onChange={e => setField("cooling_enabled", e.target.checked)}
                  />
                </label>

                <label className="switch-row">
                  <div>
                    <div style={{ fontSize: "0.85rem", fontWeight: 600 }}>Ingen eftervarme under frikøling</div>
                    <div style={{ fontSize: "0.74rem", color: "var(--text-secondary)" }}>
                      Undgår at varme kølig udeluft op igen
                    </div>
                  </div>
                  <input
                    type="checkbox"
                    checked={boolVal("cooling_afterheat_hold_enabled", true)}
                    onChange={e => setField("cooling_afterheat_hold_enabled", e.target.checked)}
                  />
                </label>
              </div>

              <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))" }}>
                <div className="field">
                  <label htmlFor="tech-cool-room">Frikøling start ved rumtemp. (°C)</label>
                  <input
                    id="tech-cool-room"
                    type="number"
                    min={18}
                    max={30}
                    step={0.5}
                    value={numInputVal("cooling_room_setpoint", 23)}
                    onChange={e => setNumberField("cooling_room_setpoint", e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="tech-cool-out">Mindste udetemp. (°C)</label>
                  <input
                    id="tech-cool-out"
                    type="number"
                    min={-10}
                    max={25}
                    step={0.5}
                    value={numInputVal("cooling_outdoor_min", 12)}
                    onChange={e => setNumberField("cooling_outdoor_min", e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="tech-cool-lvl">Trin under frikøling</label>
                  <input
                    id="tech-cool-lvl"
                    type="number"
                    min={1}
                    max={stepCount}
                    step={1}
                    value={numInputVal("cooling_level", Math.min(4, stepCount))}
                    onChange={e => setNumberField("cooling_level", e.target.value)}
                  />
                </div>
              </div>

              <hr style={{ border: 0, borderTop: "1px solid var(--border-subtle)", margin: "2px 0" }} />

              <label className="switch-row">
                <div>
                  <div style={{ fontSize: "0.85rem", fontWeight: 600 }}>Automatisk pejsefunktion</div>
                  <div style={{ fontSize: "0.74rem", color: "var(--text-secondary)" }}>
                    Skaber overtryk så røg ikke suges ind, når brændeovnen tændes
                  </div>
                </div>
                <input
                  type="checkbox"
                  checked={boolVal("fireplace_auto_enabled", false)}
                  onChange={e => setField("fireplace_auto_enabled", e.target.checked)}
                />
              </label>

              <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))" }}>
                <div className="field">
                  <label htmlFor="tech-fp-on">Pejs starttemperatur (°C)</label>
                  <input
                    id="tech-fp-on"
                    type="number"
                    min={15}
                    max={400}
                    step={0.5}
                    value={numInputVal("fireplace_auto_on_temp", 25)}
                    onChange={e => setNumberField("fireplace_auto_on_temp", e.target.value)}
                  />
                </div>

                <div className="field">
                  <label htmlFor="tech-fp-after">Efterløb efter slukning (min)</label>
                  <input
                    id="tech-fp-after"
                    type="number"
                    min={0}
                    max={120}
                    step={5}
                    value={numInputVal("fireplace_afterrun_minutes", 15)}
                    onChange={e => setNumberField("fireplace_afterrun_minutes", e.target.value)}
                  />
                </div>

                <div className="field">
                  <label htmlFor="tech-t2-offset">T2 følerkorrektion (K)</label>
                  <div style={{ display: "flex", gap: 6 }}>
                    <input
                      id="tech-t2-offset"
                      type="number"
                      min={-3}
                      max={3}
                      step={0.05}
                      style={{ flex: 1, minWidth: 0 }}
                      value={numInputVal("t2_offset_k", 0)}
                      onChange={e => setNumberField("t2_offset_k", e.target.value)}
                    />
                    {t2Suggested !== null && (
                      <button
                        type="button"
                        className="btn-secondary"
                        style={{ padding: "6px 10px", fontSize: "0.76rem", whiteSpace: "nowrap" }}
                        onClick={() => setField("t2_offset_k", Number(t2Suggested.toFixed(2)))}
                        title="Indsæt foreslået korrektion fra varmebalancen"
                      >
                        Brug {fmt(t2Suggested, 2, "K")}
                      </button>
                    )}
                  </div>
                  <small>
                    {t2Suggested !== null
                      ? `Foreslået korrektion: ${fmt(t2Suggested, 2, "K")} ud fra sammenligning med T2AH uden varme.`
                      : "Justerer T2 før eftervarmefladen i genvindingsberegningen."}
                  </small>
                </div>
              </div>
            </div>
          </SectionCard>
        </div>
      )}

      {/* Rum-oversigt (fra /api/controller/rooms) */}
      <SectionCard
        title="Rum-oversigt"
        subtitle="Konfigurerede Home Assistant-rum, roller og rumspecifikke CO₂-grænser"
        icon={<Activity size={18} />}
        badge={
          <a className="btn-secondary" href="/classic#/rooms" style={{ fontSize: "0.78rem", padding: "6px 12px" }}>
            Fuld sensor-opsætning <ExternalLink size={13} />
          </a>
        }
      >
        {roomsLoading ? (
          <div style={{ fontSize: "0.84rem", color: "var(--text-secondary)", padding: "8px 0" }}>
            Henter rum fra styringen…
          </div>
        ) : roomsError ? (
          <div style={{ fontSize: "0.84rem", color: "var(--accent-red)", padding: "8px 0" }}>
            {roomsError}
          </div>
        ) : rooms.length === 0 ? (
          <div style={{ fontSize: "0.84rem", color: "var(--text-secondary)", padding: "8px 0" }}>
            Ingen rum konfigureret endnu. Åbn{" "}
            <a href="/classic#/rooms" style={{ color: "var(--accent-blue)" }}>
              Rum-opsætningen i Klassisk v2
            </a>{" "}
            for at tilknytte Home Assistant-områder og følere.
          </div>
        ) : (
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fill, minmax(230px, 1fr))",
              gap: 10,
            }}
          >
            {rooms.map(room => {
              const roleText = ROOM_ROLE_LABELS[room.type] ?? room.type;
              const isExcluded = room.enabled === false || room.type === "excluded" || room.type === "unventilated";
              const houseCo2 = numVal("co2_setpoint", 800);
              const co2Display = room.co2_limit ? `${fmtInt(room.co2_limit, "ppm")}` : `Hus (${fmtInt(houseCo2, "ppm")})`;
              return (
                <div
                  key={room.id || room.name}
                  style={{
                    padding: "11px 13px",
                    borderRadius: 12,
                    background: "var(--bg-inset)",
                    border: "1px solid var(--border-subtle)",
                    opacity: isExcluded ? 0.65 : 1,
                    display: "flex",
                    flexDirection: "column",
                    gap: 4,
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                    <strong style={{ fontSize: "0.88rem", fontWeight: 640 }}>{room.name}</strong>
                    <span
                      className="chip"
                      style={{
                        padding: "2px 8px",
                        fontSize: "0.7rem",
                        background: room.type === "bathroom" ? "var(--accent-blue-soft)" : "var(--bg-elevated)",
                        color: room.type === "bathroom" ? "var(--accent-blue)" : "var(--text-secondary)",
                      }}
                    >
                      {roleText}
                    </span>
                  </div>
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", fontSize: "0.76rem", color: "var(--text-secondary)" }}>
                    <span>{room.control && !isExcluded ? "Styrer ventilation" : "Kun måling / passiv"}</span>
                    {!isExcluded && room.type !== "outdoor" && room.type !== "source" && room.type !== "extract" && (
                      <span className="tabular">CO₂: {co2Display}</span>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </SectionCard>

      {/* Sticky Save Bar */}
      {hasUnsaved && (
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
            <button type="button" className="btn-secondary" disabled={saving} onClick={handleCancel}>
              <RotateCcw size={14} /> Annullér
            </button>
            <button
              type="button"
              className="btn-primary"
              disabled={saving || invalidKeys.length > 0 || changedCount === 0}
              onClick={() => void handleSave()}
            >
              <Save size={14} /> {saving ? "Gemmer…" : "Gem ændringer"}
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
