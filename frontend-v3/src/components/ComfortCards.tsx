import { Droplets, Flame, Moon, ShowerHead, Snowflake, Thermometer, Wind, Zap } from "lucide-react";
import { fmt, fmtInt, num, str, type Dict } from "../types";
import { NumberField, SectionCard, SwitchRow, formStepCount, type ControllerForm } from "./ControllerFormHelpers";
import { FeatureCard, StatusChip } from "./FeatureCard";

// Kortene på siden Komfort. De deler én kladde (`form`) og én gem-bjælke.

interface BathroomStatusItem {
  name: string;
  humidity: number | null;
  rh_setpoint: number;
  rh_end: number;
  max_level: number;
  state: string;
  drying_minutes: number | null;
}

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

interface ComfortCardProps {
  form: ControllerForm;
  controller: Dict;
}

/** Luft & trin: CO₂- og fugtgrænser og automatikkens trin. */
export function AirQualityCard({ form }: { form: ControllerForm }) {
  const stepCount = formStepCount(form);
  return (
    <SectionCard title="Luft & trin" subtitle="Hvornår automatikken skruer op for frisk luft" icon={<Wind size={18} />}>
      <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))" }}>
        <NumberField form={form} id="set-co2" field="co2_setpoint" label="CO₂-grænse (ppm)" fallback={800} min={500} max={2000} step={50} help="Skruer op, når et rum passerer grænsen." />
        <NumberField form={form} id="set-rh" field="rh_setpoint" label="Fugtgrænse (%)" fallback={55} min={30} max={85} step={1} help="Generel grænse for opholdsrum." />
        <NumberField form={form} id="set-aq-max" field="air_quality_max_level" label="Højeste trin ved luftkvalitet" fallback={stepCount} min={1} max={stepCount} step={1} help={`Maks. trin for CO₂ og alm. fugt (1–${stepCount}).`} />
        <NumberField form={form} id="set-local-normal" field="local_normal_level" label="Grundtrin" fallback={Math.min(3, stepCount)} min={1} max={stepCount} step={1} help="Standardtrin ved god luft." />
        <NumberField form={form} id="set-local-min" field="local_min_level" label="Mindste trin" fallback={1} min={1} max={stepCount} step={1} help="Automatikken går aldrig lavere." />
        <NumberField form={form} id="set-local-max" field="local_max_level" label="Højeste trin" fallback={stepCount} min={1} max={stepCount} step={1} help="Automatikken går aldrig højere." />
      </div>
    </SectionCard>
  );
}

/** Eftervarme: til/fra og måltemperatur (kun når anlægget har eftervarme). */
export function AfterheatComfortCard({ form }: { form: ControllerForm }) {
  const enabled = form.boolVal("afterheat_enabled", true);
  return (
    <FeatureCard
      icon={<Thermometer size={18} />}
      title="Eftervarme"
      description="Varmer frisk indblæsningsluft op mod måltemperaturen"
      enabled={enabled}
      onToggle={next => form.setField("afterheat_enabled", next)}
      status={enabled ? <StatusChip tone="ok">Mål {fmt(form.numVal("afterheat_setpoint", 20), 1, "°C")}</StatusChip> : undefined}
      offHint="Indblæsningsluften varmes ikke op."
    >
      <NumberField
        form={form}
        id="set-afterheat-sp"
        field="afterheat_setpoint"
        label="Måltemperatur (°C)"
        fallback={20}
        min={10}
        max={30}
        step={0.5}
        help="Typisk 19–22 °C. Anlægget varmer ikke, når udetemperaturen er 15 °C eller derover."
      />
    </FeatureCard>
  );
}

/** Tør luft om vinteren. */
export function DryAirCard({ form, controller }: ComfortCardProps) {
  const stepCount = formStepCount(form);
  const enabled = form.boolVal("dry_protection_enabled", false);
  const dynamic = form.boolVal("dry_dynamic_enabled", false);
  const co2Soft = form.boolVal("dry_co2_soft_enabled", false);
  const stepsEnabled = form.boolVal("dry_release_steps_enabled", false);
  const stateKey = str(controller.dry_protection_state, "disabled");
  const stateLabel =
    controller.dry_release_active === true
      ? `Skruer blidt op (højst trin ${fmtInt(controller.dry_release_cap_level ?? controller.effective_level)})`
      : DRY_STATE_LABELS[stateKey] ?? stateKey;
  const active = controller.dry_protection_active === true;

  return (
    <FeatureCard
      icon={<Droplets size={18} />}
      title="Tør luft om vinteren"
      description="Holder på husets naturlige fugt og sparer varme, når udeluften er kold og tør"
      enabled={enabled}
      onToggle={next => form.setField("dry_protection_enabled", next)}
      status={enabled ? <StatusChip tone={active ? "warn" : "off"}>{stateLabel}</StatusChip> : undefined}
      offHint="Ventilationen begrænses ikke ved tør luft."
    >
      <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        <SwitchRow
          title="Dynamisk vinterstyring"
          help="Trin efter inde-fugt og kun når udeluften reelt tørrer"
          checked={dynamic}
          onChange={next => form.setField("dry_dynamic_enabled", next)}
        />

        <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))" }}>
          <NumberField form={form} id="set-dry-t1-rh" field="dry_tier1_rh" label="Meget tør luft under (% RH)" fallback={32} min={15} max={45} step={0.5} />
          <NumberField form={form} id="set-dry-t1-lvl" field="dry_tier1_level" label="Højst trin (meget tør)" fallback={2} min={1} max={stepCount} step={1} />
          <NumberField form={form} id="set-dry-t2-rh" field="dry_tier2_rh" label="Tør luft under (% RH)" fallback={36} min={20} max={50} step={0.5} />
          <NumberField form={form} id="set-dry-t2-lvl" field="dry_tier2_level" label="Højst trin (tør luft)" fallback={Math.min(3, stepCount)} min={1} max={stepCount} step={1} />
        </div>

        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))", gap: 12, alignItems: "start" }}>
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <SwitchRow
              title="Blød CO₂-overgang"
              help="Lidt CO₂ løfter kun ét trin indtil slip-grænsen"
              checked={co2Soft}
              onChange={next => form.setField("dry_co2_soft_enabled", next)}
            />
            <div className="field">
              <label htmlFor="set-dry-co2-rel">CO₂ slipper helt over (ppm)</label>
              <input
                id="set-dry-co2-rel"
                type="number"
                min={600}
                max={2000}
                step={50}
                disabled={!co2Soft}
                value={form.numInputVal("dry_co2_release_ppm", 1200)}
                onChange={e => form.setNumberField("dry_co2_release_ppm", e.target.value)}
              />
            </div>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <SwitchRow
              title="Skru blidt op i trin"
              help="Trapper gradvist op pr. CO₂-interval i stedet for fuldt spring"
              checked={stepsEnabled}
              onChange={next => form.setField("dry_release_steps_enabled", next)}
            />
            <div className="field">
              <label htmlFor="set-dry-step-ppm">Ét trin mere for hver (ppm)</label>
              <input
                id="set-dry-step-ppm"
                type="number"
                min={50}
                max={500}
                step={10}
                disabled={!stepsEnabled}
                value={form.numInputVal("dry_release_step_ppm", 200)}
                onChange={e => form.setNumberField("dry_release_step_ppm", e.target.value)}
              />
            </div>
          </div>
        </div>

        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))",
            gap: 10,
            padding: "12px 14px",
            borderRadius: 12,
            background: "var(--bg-inset)",
            border: "1px solid var(--border-subtle)",
          }}
        >
          <div>
            <div style={{ fontSize: "0.73rem", color: "var(--text-muted)" }}>Aktuel vurdering</div>
            <div style={{ fontSize: "0.84rem", fontWeight: 600, marginTop: 2 }}>{str(controller.dry_reason, stateLabel)}</div>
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
    </FeatureCard>
  );
}

/** Badeværelsestørring (ingen hovedkontakt). */
export function BathroomDryingCard({ form, controller }: ComfortCardProps) {
  const stepCount = formStepCount(form);
  const bathrooms = (Array.isArray(controller.bathroom_status) ? controller.bathroom_status : []) as BathroomStatusItem[];
  return (
    <SectionCard
      title="Badeværelsestørring"
      subtitle="Automatisk udtørring efter bad og hurtig fugtstigning"
      icon={<ShowerHead size={18} />}
    >
      <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))" }}>
          <NumberField form={form} id="set-bath-rh" field="bathroom_rh_setpoint" label="Fugtgrænse (%)" fallback={65} min={35} max={90} step={1} help="Fælles grænse, hvis rummet ikke har sin egen." />
          <NumberField form={form} id="set-bath-max" field="bathroom_max_level" label="Højeste trin ved udtørring" fallback={stepCount} min={1} max={stepCount} step={1} help="Trapper ned af sig selv, når fugten falder." />
          <SwitchRow
            style={{ alignSelf: "end" }}
            title="Tør også ud om natten"
            help="Tilsidesætter natsænkning ved bad"
            checked={form.boolVal("bathroom_night_drying", true)}
            onChange={next => form.setField("bathroom_night_drying", next)}
          />
        </div>

        {bathrooms.length > 0 && (
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
            {bathrooms.map(b => {
              const meta = BATHROOM_STATE_LABELS[b.state] ?? BATHROOM_STATE_LABELS.normal;
              return (
                <span
                  key={b.name}
                  className="chip"
                  style={{ background: meta.bg, color: meta.color, borderColor: "transparent", padding: "7px 12px" }}
                >
                  <strong style={{ color: "inherit" }}>{b.name}</strong>
                  <span>· {fmt(b.humidity, 0, "%")}</span>
                  <span>· {meta.label}</span>
                  {b.state === "drying" && b.drying_minutes !== null && <span>({fmtInt(b.drying_minutes, "min")})</span>}
                </span>
              );
            })}
          </div>
        )}
      </div>
    </SectionCard>
  );
}

/** Frikøling via bypass. */
export function CoolingCard({ form, controller, afterheat }: ComfortCardProps & { afterheat: boolean }) {
  const stepCount = formStepCount(form);
  const enabled = form.boolVal("cooling_enabled", false);
  return (
    <FeatureCard
      icon={<Snowflake size={18} />}
      title="Frikøling"
      description="Åbner bypass, når det er varmt inde og køligere ude"
      tone="teal"
      enabled={enabled}
      onToggle={next => form.setField("cooling_enabled", next)}
      status={enabled && controller.cooling_active === true ? <StatusChip tone="info">Køler nu</StatusChip> : undefined}
      offHint="Bypass åbner ikke af sig selv for at køle."
    >
      <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        {afterheat && (
          <SwitchRow
            title="Ingen eftervarme under frikøling"
            help="Undgår at varme kølig udeluft op igen"
            checked={form.boolVal("cooling_afterheat_hold_enabled", true)}
            onChange={next => form.setField("cooling_afterheat_hold_enabled", next)}
          />
        )}
        <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))" }}>
          <NumberField form={form} id="tech-cool-room" field="cooling_room_setpoint" label="Frikøling start ved rumtemp. (°C)" fallback={23} min={18} max={30} step={0.5} />
          <NumberField form={form} id="tech-cool-out" field="cooling_outdoor_min" label="Mindste udetemp. (°C)" fallback={12} min={-10} max={25} step={0.5} />
          <NumberField form={form} id="tech-cool-lvl" field="cooling_level" label="Trin under frikøling" fallback={Math.min(4, stepCount)} min={1} max={stepCount} step={1} />
        </div>
      </div>
    </FeatureCard>
  );
}

/** Automatisk pejsefunktion. */
export function FireplaceCard({ form, controller }: ComfortCardProps) {
  const enabled = form.boolVal("fireplace_auto_enabled", false);
  return (
    <FeatureCard
      icon={<Flame size={18} />}
      title="Automatisk pejsefunktion"
      description="Skaber overtryk, så røg ikke suges ind, når brændeovnen tændes"
      tone="amber"
      enabled={enabled}
      onToggle={next => form.setField("fireplace_auto_enabled", next)}
      status={
        enabled && (controller.actual_fireplace === true || controller.fireplace === true)
          ? <StatusChip tone="warn">Pejs kører</StatusChip>
          : undefined
      }
      offHint="Pejsefunktionen starter kun, når du selv tænder den."
    >
      <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))" }}>
        <NumberField form={form} id="tech-fp-on" field="fireplace_auto_on_temp" label="Pejs starttemperatur (°C)" fallback={25} min={15} max={400} step={0.5} />
        <NumberField form={form} id="tech-fp-after" field="fireplace_afterrun_minutes" label="Efterløb efter slukning (min)" fallback={15} min={0} max={120} step={5} />
      </div>
    </FeatureCard>
  );
}

/** Proaktiv sommer-natkøling ud fra DMI-vejrprognose og dagens højeste. */
export function NightCoolingCard({ form, controller }: ComfortCardProps) {
  const stepCount = formStepCount(form);
  const enabled = form.boolVal("night_cool_enabled", false);
  const active = controller.night_cool_active === true;
  const reason = str(controller.night_cool_reason);
  const forecastHigh = num(controller.forecast_high_c);
  const seasonMean = num(controller.night_cool_season_mean_c);

  return (
    <FeatureCard
      icon={<Moon size={18} />}
      title="Sommer-natkøling (DMI-prognose)"
      description="Køler huset ned med kølig natteluft før varme sommerdage"
      tone="blue"
      enabled={enabled}
      onToggle={next => form.setField("night_cool_enabled", next)}
      status={enabled && active ? <StatusChip tone="info">Natkøler nu</StatusChip> : undefined}
      offHint="Huset forkøles ikke automatisk om natten inden varme dage."
    >
      <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        <div className="kv-list">
          <div className="kv-row">
            <span>Status</span>
            <strong style={{ maxWidth: "65%", textAlign: "right" }}>{reason || (enabled ? "Klar til sommersæson" : "Slået fra")}</strong>
          </div>
          {forecastHigh !== null && (
            <div className="kv-row">
              <span>DMI prognose (næste døgn)</span>
              <strong className="tabular">{fmt(forecastHigh, 1, "°C")}</strong>
            </div>
          )}
          {seasonMean !== null && (
            <div className="kv-row">
              <span>5-dages udesnit (sæson)</span>
              <strong className="tabular">{fmt(seasonMean, 1, "°C")}</strong>
            </div>
          )}
        </div>

        <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(165px, 1fr))" }}>
          <div className="field">
            <label htmlFor="nc-start">Natvindue start</label>
            <input
              id="nc-start"
              type="time"
              value={form.strVal("night_cool_start", "23:00")}
              onChange={e => form.setField("night_cool_start", e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="nc-end">Natvindue slut</label>
            <input
              id="nc-end"
              type="time"
              value={form.strVal("night_cool_end", "07:00")}
              onChange={e => form.setField("night_cool_end", e.target.value)}
            />
          </div>
          <NumberField form={form} id="nc-forecast" field="night_cool_forecast_c" label="Varm dag i morgen (°C)" fallback={23} min={15} max={40} step={0.5} help="Starter natkøling når DMI-maks. når dette." />
          <NumberField form={form} id="nc-today" field="night_cool_today_c" label="Varm dag i dag (°C)" fallback={22} min={15} max={40} step={0.5} />
          <NumberField form={form} id="nc-min-in" field="night_cool_min_indoor_c" label="Køl aldrig under (°C)" fallback={20.5} min={16} max={26} step={0.5} />
          <NumberField form={form} id="nc-delta" field="night_cool_delta_k" label="Mindst køligere ude (K)" fallback={2.0} min={0.5} max={8} step={0.5} />
          <NumberField form={form} id="nc-lvl" field="night_cool_level" label="Trin under natkøling" fallback={Math.min(4, stepCount)} min={1} max={stepCount} step={1} />
        </div>
      </div>
    </FeatureCard>
  );
}

/** Blød effektgrænse i dyre el-timer (fx 17–20 eller høj spotpris). */
export function PeakPriceLimitCard({ form, controller }: ComfortCardProps) {
  const stepCount = formStepCount(form);
  const enabled = form.boolVal("peak_price_limit_enabled", false);
  const windowOn = form.boolVal("peak_price_window_enabled", true);
  const active = controller.peak_price_limit_active === true;
  const price = num(controller.electricity_price_dkk_kwh);
  const statusText = str(controller.peak_price_limit_text);

  return (
    <FeatureCard
      icon={<Zap size={18} />}
      title="Elpris-dæmpning i spidstimer"
      description="Holder mild CO₂/fugt på et roligere blæsertrin, når strømmen er dyr"
      tone="amber"
      enabled={enabled}
      onToggle={next => form.setField("peak_price_limit_enabled", next)}
      status={enabled && active ? <StatusChip tone="warn">Dæmper nu</StatusChip> : undefined}
      offHint="Blæserne må skrue frit op i alle døgnets timer."
    >
      <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        <div className="kv-list">
          <div className="kv-row">
            <span>Status</span>
            <strong style={{ maxWidth: "65%", textAlign: "right" }}>{statusText || (enabled ? "Klar" : "Slået fra")}</strong>
          </div>
          {price !== null && (
            <div className="kv-row">
              <span>Aktuel elpris (fra HA)</span>
              <strong className="tabular">{fmt(price, 2, "kr/kWh")}</strong>
            </div>
          )}
        </div>

        <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))" }}>
          <NumberField
            form={form}
            id="pp-max-lvl"
            field="peak_price_max_level"
            label="Maks. trin ved mild luftkvalitet"
            fallback={Math.min(3, stepCount)}
            min={1}
            max={stepCount}
            step={1}
            help="Bad, høj fugt (+10 %) og høj CO₂ (+300 ppm) har altid fuld forrang."
          />
          <NumberField
            form={form}
            id="pp-thresh"
            field="peak_price_threshold_dkk"
            label="Elpris-grænse (kr/kWh)"
            fallback={2.5}
            min={0.5}
            max={15}
            step={0.1}
            help="Dæmper automatisk, når elprisen fra HA når denne grænse."
          />
        </div>

        <SwitchRow
          title="Dæmp også i fast spidslast-tidsrum"
          help="Typisk kogespids kl. 17:00–20:00 (virker også uden elpris-sensor)"
          checked={windowOn}
          onChange={next => form.setField("peak_price_window_enabled", next)}
        />

        {windowOn && (
          <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(160px, 1fr))" }}>
            <div className="field">
              <label htmlFor="pp-start">Spidstid start</label>
              <input
                id="pp-start"
                type="time"
                value={form.strVal("peak_price_start", "17:00")}
                onChange={e => form.setField("peak_price_start", e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="pp-end">Spidstid slut</label>
              <input
                id="pp-end"
                type="time"
                value={form.strVal("peak_price_end", "20:00")}
                onChange={e => form.setField("peak_price_end", e.target.value)}
              />
            </div>
          </div>
        )}
      </div>
    </FeatureCard>
  );
}
