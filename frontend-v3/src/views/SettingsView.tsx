import { useEffect, useState } from "react";
import {
  Activity,
  Droplets,
  Gauge,
  Home,
  ShowerHead,
  Thermometer,
  Users,
  Wind,
} from "lucide-react";
import { fmt, fmtInt, num, str, type AuthState, type Dict } from "../types";
import { AccountUsersMailPanel } from "../components/AccountUsersMailPanel";
import { BalancingPanel } from "../components/BalancingPanel";
import { FanCommissioningRow } from "../components/FanCommissioningGuide";
import { OPEN_EVENT, canCommission } from "../fanCommissioning";
import {
  ControllerSaveBar,
  ControllerSaveStatus,
  SectionCard,
  useControllerConfigForm,
} from "../components/ControllerFormHelpers";
import { RoomsEditorPanel } from "../components/RoomsEditorPanel";
import { HardwareProfileCard } from "../components/HardwareProfileCard";
import { hardwareProfile } from "../hardware";

type SettingsTab = "comfort" | "rooms" | "balancing" | "account";

function normalizeSettingsTab(tab?: string): SettingsTab {
  if (tab === "rooms" || tab === "balancing" || tab === "account") return tab;
  return "comfort";
}

interface BathroomStatusItem {
  name: string;
  humidity: number | null;
  rh_setpoint: number;
  rh_end: number;
  max_level: number;
  state: string;
  drying_minutes: number | null;
}

const COMFORT_NUMERIC_KEYS = new Set<string>([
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
]);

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

const TABS: { id: SettingsTab; label: string; icon: typeof Home }[] = [
  { id: "comfort", label: "Komfort & Luft", icon: Home },
  { id: "rooms", label: "Rum & Følere", icon: Activity },
  { id: "balancing", label: "Indregulering", icon: Gauge },
  { id: "account", label: "Konto, Brugere & E-mail", icon: Users },
];

export function SettingsView({
  controller,
  auth,
  csrf,
  onUpdated,
  tab,
  onSelectTab,
}: {
  controller: Dict;
  auth: AuthState;
  csrf?: string | null;
  onUpdated: (next?: Dict) => void;
  tab?: string;
  onSelectTab?: (nextTab: string) => void;
}) {
  const [activeTab, setActiveTab] = useState<SettingsTab>(() => normalizeSettingsTab(tab));

  useEffect(() => {
    setActiveTab(normalizeSettingsTab(tab));
  }, [tab]);

  const selectTab = (next: SettingsTab) => {
    setActiveTab(next);
    onSelectTab?.(next);
  };

  const {
    boolVal,
    numInputVal,
    numVal,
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
  } = useControllerConfigForm({
    controller,
    csrf,
    numericKeys: COMFORT_NUMERIC_KEYS,
    onUpdated,
  });

  const stepCount = numVal("fan_step_count", 4) === 6 ? 6 : 4;
  const dryEnabled = boolVal("dry_protection_enabled", false);
  const dryDynamic = boolVal("dry_dynamic_enabled", false);
  const dryCo2Soft = boolVal("dry_co2_soft_enabled", false);
  const dryStepsEnabled = boolVal("dry_release_steps_enabled", false);
  const afterheatEnabled = boolVal("afterheat_enabled", true);
  const hw = hardwareProfile(controller);

  const bathrooms = (Array.isArray(controller.bathroom_status) ? controller.bathroom_status : []) as BathroomStatusItem[];

  const dryStateKey = str(controller.dry_protection_state, "disabled");
  const dryStateLabel = controller.dry_release_active === true
    ? `Skruer blidt op (højst trin ${fmtInt(controller.dry_release_cap_level ?? controller.effective_level)})`
    : DRY_STATE_LABELS[dryStateKey] ?? dryStateKey;

  return (
    <section style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      <nav className="subtab-bar" role="tablist" aria-label="Indstillinger">
        {TABS.map(item => {
          const Icon = item.icon;
          const isActive = activeTab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={isActive}
              className={`subtab-btn${isActive ? " active" : ""}`}
              onClick={() => selectTab(item.id)}
            >
              <Icon size={15} />
              <span>{item.label}</span>
            </button>
          );
        })}
      </nav>

      {activeTab === "comfort" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
          <ControllerSaveStatus visible={saveOk && !hasUnsaved} />

          {/* 1. Eftervarme (kun når den findes) & Luftkvalitet */}
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(340px, 1fr))",
              gap: 18,
              alignItems: "start",
            }}
          >
            {hw.afterheat && (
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
            )}

            <SectionCard
              title="Luftkvalitet & ventilationstrin"
              subtitle="Hvornår automatikken skruer op for frisk luft"
              icon={<Wind size={18} />}
            >
              <div
                className="form-grid"
                style={{
                  // Uden eftervarme fylder kortet hele bredden: seks felter på én række.
                  gridTemplateColumns: `repeat(auto-fit, minmax(${hw.afterheat ? 180 : 160}px, 1fr))`,
                }}
              >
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

          {/* 4. Anlæggets udstyr (altid synlig, gemmes straks) */}
          {hw.known && <HardwareProfileCard controller={controller} auth={auth} csrf={csrf} onUpdated={onUpdated} />}

          <ControllerSaveBar
            hasUnsaved={hasUnsaved}
            changedCount={changedCount}
            invalidCount={invalidKeys.length}
            saving={saving}
            saveError={saveError}
            onCancel={handleCancel}
            onSave={() => void handleSave()}
          />
        </div>
      )}

      {activeTab === "rooms" && <RoomsEditorPanel csrf={csrf} onUpdated={onUpdated} />}
      {activeTab === "balancing" && (
        <FanCommissioningRow
          controller={controller}
          allowed={canCommission(auth)}
          onOpen={() => window.dispatchEvent(new Event(OPEN_EVENT))}
        />
      )}
      {activeTab === "balancing" && <BalancingPanel controller={controller} csrf={csrf} />}
      {activeTab === "account" && <AccountUsersMailPanel auth={auth} csrf={csrf} />}
    </section>
  );
}
