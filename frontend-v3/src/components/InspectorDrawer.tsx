import { useEffect, type ReactNode } from "react";
import {
  Droplets,
  Fan,
  Filter,
  Flame,
  History,
  Home,
  SlidersHorizontal,
  Thermometer,
  Wind,
  X,
} from "lucide-react";
import {
  extractDuctInfo,
  extractRooms,
  fmt,
  fmtSignedK,
  fmtInt,
  fmtTemp,
  num,
  str,
  type Dict,
  type InspectorZone,
  valveInfo,
  unitFrostInfo,
  valveShortText,
} from "../types";
import { ValveDetails, ValveTakeoverNotice } from "./ValveStatus";
import { hardwareProfile } from "../hardware";
import type { NavRoute, ViewId } from "../nav";

interface InspectorDrawerProps {
  zone: InspectorZone;
  unit: Dict;
  controller: Dict;
  onClose: () => void;
  onNavigate: (view: ViewId, tab?: string) => void;
  /** Må brugeren åbne siden? (Knapper til sider, rollen ikke ser, skjules.) */
  canOpen?: (view: ViewId) => boolean;
}

type ZoneBadge = {
  text: string;
  bg: string;
  color: string;
};

function ZoneRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="kv-row">
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function zoneIcon(zone: Exclude<InspectorZone, null>): ReactNode {
  switch (zone) {
    case "filter":
      return <Filter size={20} />;
    case "exchanger":
      return <Wind size={20} />;
    case "fans":
      return <Fan size={20} />;
    case "afterheat":
      return <Flame size={20} />;
    case "water":
      return <Thermometer size={20} />;
    case "indoor":
      return <Home size={20} />;
  }
}

function zoneMeta(
  zone: Exclude<InspectorZone, null>,
  unit: Dict,
  controller: Dict,
): {
  title: string;
  subtitle: string;
  explanation: string;
  badge: ZoneBadge;
  primaryTarget: NavRoute;
  primaryLabel: string;
  secondaryTarget: NavRoute;
  secondaryLabel: string;
} {
  if (zone === "filter") {
    const status = str(controller.filter_trend_status || controller.filter_status, "ok");
    const learning = controller.filter_reference_learning === true;
    const badge: ZoneBadge = learning
      ? { text: "Lærer rene filtre (72 t)", bg: "var(--accent-blue-soft)", color: "var(--accent-blue)" }
      : status === "clogged" || status === "overskredet"
        ? { text: "Trænger til filterskift", bg: "var(--accent-red-soft)", color: "var(--accent-red)" }
        : status === "filling" || status === "skift_snart"
          ? { text: "Begynder at mættes", bg: "var(--accent-amber-soft)", color: "var(--accent-amber)" }
          : status === "relative" || status === "waiting"
            ? { text: status === "relative" ? "Sen reference" : "Afventer målinger", bg: "var(--bg-elevated)", color: "var(--text-secondary)" }
          : { text: "Filter i god stand", bg: "var(--accent-teal-soft)", color: "var(--accent-teal)" };

    return {
      title: "Filter & Luftmodstand",
      subtitle: "Indblæsnings- og udsugningsfiltre i HCH 5",
      explanation: controller.filter_saturation_source === "power_later_ref"
        ? "Referencen blev målt med brugte filtre. Du kan følge ændringen i strømforbrug. Mætningen er ukendt indtil næste filterskift."
        : "Filtermætningen beregnes ud fra blæsernes strømforbrug og omdrejninger sammenlignet med rene filtre de første 72 timer efter et filterskift. Anlæggets egen timer tæller desuden driftstimer ned.",
      badge,
      primaryTarget: { view: "history" },
      primaryLabel: "Se filterhistorik",
      secondaryTarget: { view: "system", tab: "health" },
      secondaryLabel: "Filter og sundhed",
    };
  }

  if (zone === "exchanger") {
    const trend = str(controller.recovery_trend_status, "ok");
    const bypassOpen = controller.actual_bypass === true || unit.bypass_active === true;
    const badge: ZoneBadge = bypassOpen
      ? { text: "Bypass åben", bg: "var(--accent-cyan-soft)", color: "var(--accent-cyan)" }
      : trend === "degraded"
        ? { text: "Faldende virkningsgrad", bg: "var(--accent-red-soft)", color: "var(--accent-red)" }
        : trend === "watch"
          ? { text: "Let fald i tendens", bg: "var(--accent-amber-soft)", color: "var(--accent-amber)" }
          : { text: "Optimal varmegenvinding", bg: "var(--accent-teal-soft)", color: "var(--accent-teal)" };

    return {
      title: "Modstrømsveksler & Bypass",
      subtitle: "Varmeoverførsel mellem udsugning og udeluft",
      explanation:
        "Veksleren overfører varmen fra den brugte boligluft (T3) til den friske udeluft (T1), uden at luftstrømmene blandes. Når bypass-klappen åbner om sommeren, ledes udeluften uden om veksleren for frikøling.",
      badge,
      primaryTarget: { view: "history" },
      primaryLabel: "Se genvindingskurver",
      secondaryTarget: { view: "comfort" },
      secondaryLabel: "Bypass & frikøling",
    };
  }

  if (zone === "fans") {
    const standby = controller.standby_active === true;
    const maxSteps = num(controller.fan_step_count) === 4 ? 4 : 6;
    const level = num(controller.effective_level);
    const badge: ZoneBadge = standby
      ? { text: "Standby · blæsere stoppet", bg: "var(--accent-amber-soft)", color: "var(--accent-amber)" }
      : {
          text: level !== null ? `Kører på trin ${fmtInt(level)} af ${maxSteps}` : "Aktiv drift",
          bg: "var(--accent-blue-soft)",
          color: "var(--accent-blue)",
        };

    return {
      title: "Blæsere & Luftmængde",
      subtitle: "Indblæsnings- og udsugningsventilator",
      explanation:
        "Begge EC-blæsere reguleres trinløst for at holde balanceret luftskifte gennem boligen. Ved pejsetilstand skabes let overtryk, mens Smart Auto tilpasser trinnet efter rummenes CO₂ og fugt.",
      badge,
      primaryTarget: { view: "history" },
      primaryLabel: "Se blæserhistorik",
      secondaryTarget: { view: "setup", tab: "balance" },
      secondaryLabel: "Trin & balancering",
    };
  }

  if (zone === "afterheat") {
    const frostLocked =
      controller.afterheat_frost_lock === true || controller.frost_lock_active === true;
    const lockout = controller.actual_afterheat_outdoor_lockout === true;
    const heating = controller.actual_afterheat === true || unit.afterheat_active === true;
    const valve = valveInfo(controller);
    const badge: ZoneBadge = frostLocked
      ? { text: "Frostlås holder varme aktiv", bg: "var(--accent-blue-soft)", color: "var(--accent-blue)" }
      : lockout
        ? { text: "Sommerstop aktivt", bg: "var(--accent-cyan-soft)", color: "var(--accent-cyan)" }
        : heating
          ? { text: "Eftervarme aktiv", bg: "var(--accent-amber-soft)", color: "var(--accent-amber)" }
          : { text: "Eftervarme i dvale", bg: "var(--accent-teal-soft)", color: "var(--accent-teal)" };

    const title =
      valve.controller === "shelly"
        ? "Eftervarmeflade (0–10 V Shelly)"
        : valve.controller === "starting"
          ? "Eftervarmeflade (0–10 V Shelly starter)"
          : valve.takeover
            ? "Eftervarmeflade (HAC 1 har overtaget)"
            : hardwareProfile(controller).hac1
              ? "Eftervarmeflade (HAC 1)"
              : "Eftervarmeflade";

    return {
      title,
      subtitle: "Vandbåren varmeflade efter veksleren",
      explanation:
        (valve.controller !== "hac1"
          ? "Varmefladen hæver indblæsningsluften fra T2 (før fladen) til målet, så luften føles behagelig i rummene om vinteren. " +
            "Pi'en styrer ventilen gennem Shelly'en med 0–10 V og korte varmestød. HAC1's trin bruges ikke."
          : "HAC 1 hæver indblæsningstemperaturen fra T2 (før flade) til T2AH (efter flade), så luften føles behagelig i rummene om vinteren. " +
            "Ventilen åbner i 10 trin efter det valgte reguleringsprincip."),
      badge,
      primaryTarget: { view: "history" },
      primaryLabel: "Se temperaturkurver",
      secondaryTarget: { view: "setup", tab: "afterheat" },
      secondaryLabel: "Regulering & PI-parametre",
    };
  }

  if (zone === "water") {
    const frostLocked =
      controller.afterheat_frost_lock === true || controller.frost_lock_active === true;
    const badge: ZoneBadge = frostLocked
      ? { text: "Frostlås aktiv", bg: "var(--accent-blue-soft)", color: "var(--accent-blue)" }
      : { text: "Vandkreds normal", bg: "var(--accent-teal-soft)", color: "var(--accent-teal)" };

    return {
      title: "1-Wire Vandkreds & Frostsikring",
      subtitle: "Fremløb, retur og frostføler ved varmefladen",
      explanation:
        "1-Wire følere måler vandets fremløbs- og returtemperatur ved eftervarmefladen. Når udeluften eller frostføleren nærmer sig frysepunktet, aktiveres frostlås for at beskytte vandbatteriet mod frostsprængning.",
      badge,
      primaryTarget: { view: "history" },
      primaryLabel: "Se vandtemperaturer",
      secondaryTarget: { view: "setup", tab: "afterheat" },
      secondaryLabel: "Frostsikring & grænser",
    };
  }

  // "indoor"
  const rooms = extractRooms(controller);
  const anyOver = rooms.some(r => r.loadPercent >= 100);
  const dryActive = controller.dry_protection_active === true || controller.dry_release_active === true;
  const badge: ZoneBadge = anyOver
    ? { text: "Ét eller flere rum over grænse", bg: "var(--accent-amber-soft)", color: "var(--accent-amber)" }
    : dryActive
      ? { text: "Tørluftsbeskyttelse aktiv", bg: "var(--accent-blue-soft)", color: "var(--accent-blue)" }
      : { text: "Fin luftkvalitet i boligen", bg: "var(--accent-teal-soft)", color: "var(--accent-teal)" };

  return {
    title: "Indeklima & Rumstyring",
    subtitle: "CO₂, luftfugtighed og temperatur på tværs af boligen",
    explanation:
      "Smart Auto læser CO₂, luftfugtighed og temperatur fra rummene i Home Assistant og hæver automatisk ventilationen, når et rum nærmer sig sin grænseværdi – f.eks. ved bad eller mange personer i stuen.",
    badge,
    primaryTarget: { view: "comfort" },
    primaryLabel: "CO₂- og fugtgrænser",
    secondaryTarget: { view: "history" },
    secondaryLabel: "Se indeklimahistorik",
  };
}

export function InspectorDrawer({
  zone,
  unit,
  controller,
  onClose,
  onNavigate,
  canOpen = () => true,
}: InspectorDrawerProps) {
  useEffect(() => {
    if (!zone) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [zone, onClose]);

  const hw = hardwareProfile(controller);
  if (zone === null) return null;
  // Dele, som anlægget ikke har, har ingen inspektør.
  if ((zone === "afterheat" && !hw.afterheat) || (zone === "water" && !hw.waterSensors)) return null;

  const meta = zoneMeta(zone, unit, controller);
  const rooms = zone === "indoor" ? extractRooms(controller) : [];

  const outdoorTemp = num(controller.outdoor_temperature) ?? num(unit.outdoor_temp);
  const t2Temp =
    num(controller.corrected_t2_temperature) ??
    num(controller.actual_supply_before_heater_temperature);
  const supplyTemp =
    num(controller.actual_supply_air_temperature) ??
    num(unit.heating_coil_after_temperature) ??
    num(unit.supply_temp);
  const extractTemp = num(controller.extract_temperature) ?? num(unit.extract_temp) ?? num(controller.extract_air_temperature);
  const duct = extractDuctInfo(controller);
  const exhaustTemp = num(controller.exhaust_temperature) ?? num(unit.exhaust_temp);

  const flowTemp = num(unit.flow_temperature);
  const returnTemp = num(unit.return_temperature);
  const deltaWater =
    flowTemp !== null && returnTemp !== null ? flowTemp - returnTemp : null;

  const jumpTo = (target: NavRoute) => {
    onClose();
    onNavigate(target.view, target.tab);
  };

  return (
    <div
      className="drawer-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={meta.title}
      onClick={e => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="drawer-panel">
        <div
          style={{
            display: "flex",
            alignItems: "flex-start",
            justifyContent: "space-between",
            gap: "12px",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: "12px" }}>
            <div
              style={{
                width: "40px",
                height: "40px",
                borderRadius: "12px",
                display: "grid",
                placeItems: "center",
                background: meta.badge.bg,
                color: meta.badge.color,
                flexShrink: 0,
              }}
            >
              {zoneIcon(zone)}
            </div>
            <div>
              <h2 style={{ margin: 0, fontSize: "1.1rem", fontWeight: 680 }}>
                {meta.title}
              </h2>
              <p
                style={{
                  margin: "2px 0 0",
                  fontSize: "0.8rem",
                  color: "var(--text-secondary)",
                }}
              >
                {meta.subtitle}
              </p>
            </div>
          </div>

          <button
            type="button"
            className="btn-ghost"
            style={{ padding: "6px" }}
            onClick={onClose}
            aria-label="Luk detaljer"
          >
            <X size={18} />
          </button>
        </div>

        <div>
          <span
            className="chip"
            style={{
              background: meta.badge.bg,
              color: meta.badge.color,
              borderColor: "transparent",
              fontWeight: 640,
            }}
          >
            {meta.badge.text}
          </span>
        </div>

        <p
          style={{
            margin: 0,
            fontSize: "0.84rem",
            lineHeight: 1.5,
            color: "var(--text-secondary)",
            padding: "12px 14px",
            borderRadius: "12px",
            background: "var(--bg-inset)",
            border: "1px solid var(--border-subtle)",
          }}
        >
          {meta.explanation}
        </p>

        {/* Zone-specific live metrics */}
        <div
          style={{
            padding: "4px 14px",
            borderRadius: "14px",
            background: "var(--bg-elevated)",
            border: "1px solid var(--border-subtle)",
          }}
        >
          <div className="kv-list">
            {zone === "filter" && (
              <>
                <ZoneRow
                  label="Filtermætning (beregnet)"
                  value={
                    controller.filter_reference_learning === true
                      ? "Lærer reference (72 t)"
                      : controller.filter_saturation_source === "power_later_ref" ? "Ukendt" : fmtInt(controller.filter_saturation_percent, "%")
                  }
                />
                <ZoneRow
                  label="Resterende filtertid (anlæg)"
                  value={fmtInt(
                    num(controller.filter_life_percent) ?? num(unit.filter_life_percent),
                    "%",
                  )}
                />
                <ZoneRow
                  label="Anslået dage tilbage"
                  value={
                    num(controller.filter_days_remaining) !== null
                      ? `${fmtInt(controller.filter_days_remaining)} dage`
                      : "—"
                  }
                />
                <ZoneRow
                  label="Timer siden filterskift"
                  value={fmtInt(controller.filter_hours_since_change, "t")}
                />
                <ZoneRow
                  label="Ændring i strømforbrug"
                  value={
                    num(controller.filter_power_change_percent) !== null
                      ? `${num(controller.filter_power_change_percent)! > 0 ? "+" : ""}${fmt(controller.filter_power_change_percent, 1, "%")}`
                      : "—"
                  }
                />
                <ZoneRow
                  label="Ændring i omdrejninger"
                  value={
                    num(controller.filter_rpm_change_percent) !== null
                      ? `${num(controller.filter_rpm_change_percent)! > 0 ? "+" : ""}${fmt(controller.filter_rpm_change_percent, 1, "%")}`
                      : "—"
                  }
                />
              </>
            )}

            {zone === "exchanger" && (
              <>
                <ZoneRow
                  label="Aktuel varmegenvinding"
                  value={fmtInt(
                    num(controller.supply_recovery_percent) ??
                      num(unit.heat_recovery_efficiency),
                    "%",
                  )}
                />
                <ZoneRow
                  label="Genvundet varme nu"
                  value={fmtInt(controller.recovered_heat_w, "W")}
                />
                <ZoneRow
                  label="Genvundet energi i dag"
                  value={fmt(controller.recovered_energy_today_kwh, 2, "kWh")}
                />
                <ZoneRow
                  label="7-dages / 30-dages median"
                  value={`${fmtInt(controller.recovery_median_7d, "%")} / ${fmtInt(controller.recovery_median_30d, "%")}`}
                />
                <ZoneRow
                  label="Bypass-klap"
                  value={
                    controller.actual_bypass === true || unit.bypass_active === true
                      ? "Åben (køling)"
                      : "Lukket (varmeveksling)"
                  }
                />
                {hw.afterheat ? (
                  <ZoneRow label="Udeluft (T1) → Før flade (T2)" value={`${fmtTemp(outdoorTemp)} → ${fmtTemp(t2Temp)}`} />
                ) : (
                  <ZoneRow label="Udeluft (T1) → Indblæsning (T2)" value={`${fmtTemp(outdoorTemp)} → ${fmtTemp(t2Temp ?? supplyTemp)}`} />
                )}
                <ZoneRow
                  label={duct.usedSource === "onewire" ? "Udsugning (kanalføler) → Afkast (T4)" : "Udsugning (T3) → Afkast (T4)"}
                  value={`${fmtTemp(extractTemp)} → ${fmtTemp(exhaustTemp)}`}
                />
                <ZoneRow
                  label="Froststatus i veksler"
                  value={
                    ({ ok: "OK", watch: "Hold øje", risk: "Risiko", unknown: "—" } as Record<string, string>)[
                      str(controller.frost_state, "unknown")
                    ] ?? "—"
                  }
                />
              </>
            )}

            {zone === "fans" && (
              <>
                <ZoneRow
                  label="Indblæsningsblæser"
                  value={`${fmtInt(num(controller.actual_fan_supply_percent) ?? num(unit.fan_supply_percent), "%")} · ${fmtInt(num(controller.actual_fan_supply_rpm) ?? num(unit.fan_supply_rpm), "rpm")}`}
                />
                {typeof controller.unit_frost_protection_text === "string" && (
                  <ZoneRow label="Anlæggets frostsikring" value={controller.unit_frost_protection_text} />
                )}
                {unitFrostInfo(controller).sourceText && <ZoneRow label="Udløst af" value={unitFrostInfo(controller).sourceText ?? ""} />}
                {unitFrostInfo(controller).fanFault && (
                  <div style={{ fontSize: "0.78rem", color: "var(--warning, #b7791f)" }}>{unitFrostInfo(controller).faultText}</div>
                )}
                <ZoneRow
                  label="Udsugningsblæser"
                  value={`${fmtInt(num(controller.actual_fan_extract_percent) ?? num(unit.fan_extract_percent), "%")} · ${fmtInt(num(controller.actual_fan_extract_rpm) ?? num(unit.fan_extract_rpm), "rpm")}`}
                />
                <ZoneRow
                  label="Anslået luftmængde"
                  value={fmtInt(controller.supply_airflow_estimate_m3h, "m³/h")}
                />
                <ZoneRow
                  label="Samlet el-effekt nu"
                  value={fmtInt(controller.unit_power_w, "W")}
                />
                <ZoneRow
                  label="Elforbrug i dag"
                  value={fmt(
                    num(controller.unit_energy_measured_today_kwh) ??
                      num(controller.unit_energy_today_kwh),
                    2,
                    "kWh",
                  )}
                />
                <ZoneRow
                  label="Aktiv styring"
                  value={str(controller.effective_reason, "Automatisk")}
                />
              </>
            )}

            {zone === "afterheat" && (
              <>
                <ZoneRow
                  label="Mål / Indblæsning"
                  value={`${controller.afterheat_enabled === false && controller.afterheat_frost_lock !== true && controller.frost_lock_active !== true ? "Fra" : fmtTemp(controller.afterheat_setpoint, 1)} / ${fmtTemp(supplyTemp)}`}
                />
                <ZoneRow
                  label="Temperatur før flade (T2)"
                  value={fmtTemp(t2Temp)}
                />
                <ZoneRow
                  label="Temperaturløft over flade"
                  value={
                    num(controller.afterheat_lift) !== null
                      ? `${fmt(controller.afterheat_lift, 1)} K`
                      : "—"
                  }
                />
                {hw.valve && valveInfo(controller).takeover && (
                  <div style={{ margin: "4px 0 8px" }}>
                    <ValveTakeoverNotice info={valveInfo(controller)} compact />
                  </div>
                )}
                <ZoneRow
                  label="Ventilstilling"
                  value={(() => {
                    const v = valveInfo(controller);
                    if (v.controller !== "hac1") return valveShortText(v);
                    if (v.pct === null) return "—";
                    return (
                      `${v.text} · HAC1` +
                      (num(controller.afterheat_level) !== null ? ` · HAC1 trin ${fmtInt(controller.afterheat_level)}/10` : "")
                    );
                  })()}
                />
                <ZoneRow
                  label="Aktuel varmeeffekt"
                  value={fmtInt(controller.afterheat_power_w, "W")}
                />
                <ZoneRow
                  label="Varmeenergi i dag (anslået)"
                  value={fmt(controller.afterheat_energy_today_kwh, 2, "kWh")}
                />
                <ZoneRow
                  label="Regulering"
                  value={str(
                    controller.afterheat_algorithm_label ||
                      controller.afterheat_control_reason,
                    "Standard",
                  )}
                />
                {hw.valve && (valveInfo(controller).shelly || valveInfo(controller).shellyConfigured) && (
                  <div style={{ marginTop: 10 }}>
                    <ValveDetails info={valveInfo(controller)} controller={controller} compact />
                  </div>
                )}
              </>
            )}

            {zone === "water" && (
              <>
                <ZoneRow label="Fremløb (1-Wire)" value={fmtTemp(flowTemp)} />
                <ZoneRow label="Retur (1-Wire)" value={fmtTemp(returnTemp)} />
                <ZoneRow
                  label="Afkøling over flade (ΔT)"
                  value={deltaWater !== null ? `${fmt(deltaWater, 1)} K` : "—"}
                />
                {hw.hac1 && (
                  <ZoneRow
                    label="Frostføler ved flade"
                    value={fmtTemp(
                      num(controller.actual_afterheat_frost_temperature) ??
                        num(unit.heating_coil_frost_temperature),
                    )}
                  />
                )}
                <ZoneRow
                  label="Loftrumstemperatur"
                  value={fmtTemp(controller.attic_temperature)}
                />
                <ZoneRow label="Udeluft (T1)" value={fmtTemp(outdoorTemp)} />
                <ZoneRow
                  label="Frostlås grænse"
                  value={
                    controller.afterheat_frost_lock === true || controller.frost_lock_active === true
                      ? `Aktiv (min. ${fmtTemp(num(controller.afterheat_frost_lock_floor) ?? num(controller.frost_lock_min_setpoint_c) ?? 18, 0)})`
                      : "Ikke aktiv"
                  }
                />
              </>
            )}

            {zone === "indoor" && (
              <>
                <ZoneRow
                  label="Højeste rum-CO₂"
                  value={`${fmtInt(num(controller.max_room_co2) ?? num(unit.co2), "ppm")}${str(controller.max_room_co2_room) ? ` (${str(controller.max_room_co2_room)})` : ""}`}
                />
                <ZoneRow
                  label="Gennemsnitlig luftfugtighed"
                  value={fmtInt(
                    num(controller.indoor_rh_average) ??
                      num(controller.dry_protection_indoor_rh) ??
                      num(unit.humidity),
                    "%",
                  )}
                />
                <ZoneRow label={duct.usedSource === "onewire" ? "Udsugning (kanalføler)" : "Udsugning (T3)"} value={fmtTemp(extractTemp)} />
                <ZoneRow
                  label="Kanaltab på loftet"
                  value={
                    num(controller.extract_duct_loss_k) !== null
                      ? `${fmt(controller.extract_duct_loss_k, 1)} K (${fmtInt(controller.extract_duct_loss_percent, "%")})`
                      : "—"
                  }
                />
                {duct.assigned && (
                  <>
                    <ZoneRow
                      label="Udsugningskanal (egen føler)"
                      value={duct.value !== null ? fmtTemp(duct.value) : duct.statusText}
                    />
                    <ZoneRow label="Anlæggets T3" value={fmtTemp(duct.t3Raw)} />
                    <ZoneRow label="Udsugning måles med" value={duct.usedText} />
                    <ZoneRow
                      label="Kanalføler − T3, typisk"
                      value={duct.difference !== null ? fmtSignedK(duct.difference) : duct.learningText}
                    />
                  </>
                )}
                <ZoneRow
                  label="Tørluftsbeskyttelse"
                  value={
                    controller.dry_protection_active === true ||
                    controller.dry_release_active === true
                      ? str(controller.dry_reason, "Aktiv")
                      : "Inaktiv"
                  }
                />
              </>
            )}
          </div>
        </div>

        {/* Room breakdown for indoor zone */}
        {zone === "indoor" && rooms.length > 0 && (
          <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
            <span
              style={{
                fontSize: "0.78rem",
                fontWeight: 640,
                color: "var(--text-secondary)",
                textTransform: "uppercase",
                letterSpacing: "0.04em",
              }}
            >
              Rum lige nu ({rooms.length})
            </span>
            <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
              {rooms.map(room => (
                <div
                  key={room.name}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: "10px",
                    padding: "9px 12px",
                    borderRadius: "10px",
                    background: "var(--bg-inset)",
                    border: room.isDriver
                      ? "1px solid var(--accent-blue)"
                      : "1px solid var(--border-subtle)",
                    fontSize: "0.82rem",
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                    <Droplets size={14} style={{ color: "var(--accent-teal)" }} />
                    <strong>{room.name}</strong>
                    {room.isDriver && (
                      <span
                        style={{
                          fontSize: "0.68rem",
                          fontWeight: 650,
                          padding: "2px 6px",
                          borderRadius: "999px",
                          background: "var(--accent-blue-soft)",
                          color: "var(--accent-blue)",
                        }}
                      >
                        Styrer
                      </span>
                    )}
                  </div>
                  <span className="tabular" style={{ color: "var(--text-secondary)" }}>
                    {room.temperature !== null ? fmtTemp(room.temperature) : "—"} ·{" "}
                    {room.co2 !== null ? fmtInt(room.co2, "ppm") : fmtInt(room.humidity, "%")}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Navigation shortcuts */}
        <div
          style={{
            marginTop: "auto",
            paddingTop: "8px",
            display: "flex",
            gap: "10px",
            flexWrap: "wrap",
          }}
        >
          {[
            { target: meta.primaryTarget, label: meta.primaryLabel, primary: true },
            { target: meta.secondaryTarget, label: meta.secondaryLabel, primary: false },
          ]
            .filter(link => canOpen(link.target.view))
            .map(link => (
              <button
                key={link.label}
                type="button"
                className={link.primary ? "btn-primary" : "btn-secondary"}
                style={link.primary ? { flex: 1 } : undefined}
                onClick={() => jumpTo(link.target)}
              >
                {link.target.view === "history" ? <History size={15} /> : <SlidersHorizontal size={15} />}
                <span>{link.label}</span>
              </button>
            ))}
        </div>
      </div>
    </div>
  );
}
