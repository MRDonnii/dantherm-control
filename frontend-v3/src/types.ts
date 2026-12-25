export type Dict = Record<string, unknown>;

export type { ViewId } from "./nav";
export type ThemeChoice = "dark" | "light" | "system";
export type DiagramStyle = "hch5" | "classic";
export type InspectorZone = "exchanger" | "afterheat" | "fans" | "filter" | "water" | "indoor" | null;
export type SensorChartKey =
  | "outdoor"
  | "beforeHeater"
  | "afterHeater"
  | "frost"
  | "flowWater"
  | "returnWater"
  | "waterDelta"
  | "extract"
  | "exhaust"
  | "recovery"
  | "fans"
  | "indoor"
  | "pressure"
  | null;

export interface AuthState {
  enabled?: boolean;
  configured?: boolean;
  authenticated?: boolean;
  username?: string | null;
  role?: string | null;
  email?: string | null;
  password_reset_available?: boolean;
  csrf?: string | null;
}

export interface LivePayload {
  unit: Dict;
  controller: Dict;
  auth: AuthState;
}

export interface AlarmItem {
  code: string;
  severity: "critical" | "warning" | "info" | string;
  text: string;
  since?: number;
}

export interface RoomStatusRow {
  name: string;
  co2: number | null;
  co2Limit: number;
  humidity: number | null;
  temperature: number | null;
  pm25: number | null;
  loadPercent: number;
  isDriver: boolean;
  isBathroom: boolean;
  bathroomState?: string | null;
}

export function num(v: unknown): number | null {
  if (typeof v === "boolean" || v === null || v === undefined || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

export function str(v: unknown, fallback = ""): string {
  return v === null || v === undefined || v === "" ? fallback : String(v);
}

export function fmt(v: unknown, digits = 1, unit = ""): string {
  const n = num(v);
  if (n === null) return "—";
  const text = n.toLocaleString("da-DK", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
  return unit ? `${text} ${unit}`.replace("  ", " ") : text;
}

export function fmtTemp(v: unknown, digits = 1): string {
  const n = num(v);
  return n === null ? "—" : `${n.toLocaleString("da-DK", { minimumFractionDigits: digits, maximumFractionDigits: digits })} °C`;
}

export function fmtInt(v: unknown, unit = ""): string {
  const n = num(v);
  if (n === null) return "—";
  const rounded = Math.round(n).toLocaleString("da-DK");
  return unit ? `${rounded} ${unit}` : rounded;
}

export function formatRemaining(sec: unknown): string {
  const n = num(sec);
  if (n === null || n <= 0) return "";
  const mins = Math.ceil(n / 60);
  if (mins < 60) return `${mins} min`;
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return m > 0 ? `${h} t ${m} min` : `${h} t`;
}

export function extractRooms(controller: Dict): RoomStatusRow[] {
  const smart = (controller.smart_rooms ?? controller.smart_ha_rooms) as Record<string, Dict> | undefined;
  const setup = (controller.room_setup as Dict | undefined)?.rooms as Record<string, Dict> | undefined;
  const baths = new Map<string, Dict>();
  if (Array.isArray(controller.bathroom_status)) {
    for (const item of controller.bathroom_status) {
      if (item && typeof item === "object" && typeof (item as Dict).name === "string") {
        baths.set(String((item as Dict).name), item as Dict);
      }
    }
  }
  const defaultCo2 = num(controller.co2_setpoint) ?? 800;
  const driverRoom = str(controller.max_room_co2_room);
  const reason = str(controller.effective_reason).toLowerCase();
  const names = new Set<string>([
    ...Object.keys(smart ?? {}),
    ...baths.keys(),
  ]);
  const sourceRooms = new Set<string>(
    Array.isArray(controller.smart_source_rooms) ? controller.smart_source_rooms.map(String) : [],
  );

  const rows: RoomStatusRow[] = [];
  for (const name of names) {
    if (sourceRooms.has(name)) continue;
    const cfg = setup?.[name] ?? {};
    if (cfg.enabled === false || cfg.type === "unventilated" || cfg.type === "outdoor" || cfg.type === "source_stove" || cfg.type === "duct_extract") {
      continue;
    }
    const r = smart?.[name] ?? {};
    const bath = baths.get(name);
    const co2 = num(r.co2);
    const humidity = num(r.humidity) ?? num(bath?.humidity);
    const temperature = num(r.temperature);
    const pm25 = num(r.pm25);
    const co2Limit = num(cfg.co2_setpoint) ?? num(r.co2_limit) ?? defaultCo2;
    const rhLimit = num(bath?.rh_setpoint) ?? num(controller.rh_setpoint) ?? 60;
    const co2Load = co2 !== null && co2Limit > 400 ? ((co2 - 400) / (co2Limit - 400)) * 100 : 0;
    const rhLoad = humidity !== null && rhLimit > 20 ? (humidity / rhLimit) * 85 : 0;
    const loadPercent = Math.max(8, Math.min(130, Math.max(co2Load, rhLoad)));
    const isDriver =
      (driverRoom !== "" && driverRoom === name) ||
      (reason.includes(name.toLowerCase()) && num(controller.effective_level) !== null);
    rows.push({
      name,
      co2,
      co2Limit,
      humidity,
      temperature,
      pm25,
      loadPercent,
      isDriver,
      isBathroom: bath !== undefined || cfg.type === "bathroom",
      bathroomState: bath ? str(bath.state) : null,
    });
  }
  return rows.sort((a, b) => Number(b.isDriver) - Number(a.isDriver) || b.loadPercent - a.loadPercent || a.name.localeCompare(b.name, "da"));
}

/** Hvem der styrer eftervarmeventilen lige nu. */
export type ValveController = "shelly" | "starting" | "hac1";

/** Stødets længde: Pi'ens egen (efter motoren), ellers andelen af perioden. */
export function pulseOnSeconds(p: ValvePulse): number | null {
  if (p.onS !== null) return p.onS;
  return p.duty !== null ? (p.duty / 100) * p.periodS : null;
}

/** Korte varmestød: ventilen skifter mellem low og high; duty = andel af tiden på high (%). */
export interface ValvePulse {
  low: number;
  high: number;
  duty: number | null;
  periodMin: number;
  periodS: number;
  /** Stødets længde i sekunder, som Pi'en har regnet den ud efter ventilens motor (1.14.0-beta.19). */
  onS: number | null;
}

/** HAC1 har overtaget ventilen, selv om en Shelly er sat op (efter en fejl, en spærre eller en pause). */
export interface ValveTakeover {
  state: "hac1" | "cooldown" | "latched";
  reason: string | null;
  /** "HAC1 har overtaget: Shellyen svarer ikke". */
  headline: string;
  /** Hvad der sker nu (latched/cooldown), ellers null. */
  hint: string | null;
}

/** Ventilens rigtige åbning (én decimal) og hvem der styrer den. */
export interface ValveInfo {
  /** Rå åbning lige nu (Shelly'ens eller HAC1-trin × 10). */
  pct: number | null;
  text: string;
  driver: string;
  /** True når Shelly'en styrer eller er ved at tage over (controller !== "hac1"). */
  shelly: boolean;
  commanded: number | null;
  controller: ValveController;
  /** False for en gammel gateway uden afterheat_valve_state. */
  known: boolean;
  /** Det store tal: "virker som" under varmestød, ellers den rigtige åbning; null mens Shelly'en tager over. */
  effective: number | null;
  actual: number | null;
  pulse: ValvePulse | null;
  reason: string | null;
  /** Top på zoom-skalaen (30–100 %); 100 for HAC1. */
  zTop: number;
  /** En Shelly er sat op til at styre ventilen (afterheat_actuator "shelly" eller en Shelly-adresse). */
  shellyConfigured: boolean;
  /** Sat når HAC1 styrer, selv om en Shelly er sat op: vises som en advarsel. */
  takeover: ValveTakeover | null;
}

const clampPct = (v: number | null): number | null => (v === null ? null : Math.max(0, Math.min(100, v)));

/** "13,4 %" (én decimal, komma). whole=true dropper ",0" (HAC1's hele trin: "20 %"). */
export function fmtValve(v: unknown, whole = false): string {
  const n = num(v);
  if (n === null) return "—";
  const digits = whole && Math.abs(n - Math.round(n)) < 0.05 ? 0 : 1;
  return `${n.toLocaleString("da-DK", { minimumFractionDigits: digits, maximumFractionDigits: digits })} %`;
}

/** Zoom-skalaens top: mindst 30 %, altid hele 10'ere, højst 100 %. */
export function valveZoomTop(effective: number | null, high: number | null): number {
  const top = Math.max(effective ?? 0, high ?? 0);
  return Math.min(100, Math.max(30, Math.ceil((top + 5) / 10) * 10));
}

export function valveInfo(controller: Dict, settings?: Dict | null): ValveInfo {
  const rawState = controller.afterheat_valve_state;
  const known = typeof rawState === "string";
  let ctl: ValveController;
  if (known) {
    ctl = rawState === "shelly" || rawState === "starting" ? rawState : "hac1";
    if (controller.afterheat_actuator === "hac1") ctl = "hac1";
  } else {
    ctl = controller.afterheat_valve_active === true ? "shelly" : "hac1";
  }
  const driving = ctl !== "hac1";
  let pct = num(controller.actual_afterheat_valve_percent) ?? num(controller.afterheat_valve_percent);
  if (pct === null) {
    const lvl = num(controller.actual_afterheat_level) ?? num(controller.afterheat_level);
    if (lvl !== null) pct = Math.max(0, Math.min(10, lvl)) * 10;
  }
  pct = clampPct(pct);

  const eq = clampPct(num(controller.afterheat_valve_equivalent_percent));
  const low = clampPct(num(controller.afterheat_valve_pulse_low_percent));
  const high = clampPct(num(controller.afterheat_valve_pulse_high_percent));
  // The gateway sends percent 0..100 (0.1 steps): 0.5 is 0.5 %, not half the time.
  let duty = num(controller.afterheat_valve_pulse_duty);
  if (duty !== null) duty = Math.max(0, Math.min(100, duty));
  const periodS =
    num(controller.afterheat_valve_pulse_period_now_s) ??
    num(controller.afterheat_valve_pulse_period_s) ?? num(settings?.afterheat_valve_pulse_period_s) ?? 120;
  const pulsing = ctl === "shelly" && controller.afterheat_valve_pulse_active === true && eq !== null;
  const pulse: ValvePulse | null =
    pulsing && low !== null && high !== null
      ? {
          low,
          high,
          duty,
          periodMin: Math.max(1, Math.round(periodS / 60)),
          periodS,
          onS: num(controller.afterheat_valve_pulse_on_s),
        }
      : null;
  const effective = ctl === "starting" ? null : pulsing ? eq : pct;
  const reasonRaw = str(controller.afterheat_valve_reason).trim();
  const actuator = controller.afterheat_actuator;
  const shellyConfigured =
    actuator === "shelly" || (actuator === undefined && str(controller.afterheat_shelly_host).trim() !== "");
  const takeover =
    known && shellyConfigured && ctl === "hac1" ? valveTakeoverOf(controller, rawState as string) : null;
  const driverLabel =
    ctl === "shelly" ? "Shelly styrer" : ctl === "starting" ? "Shelly tager over" : "HAC1 styrer";
  return {
    pct,
    text: fmtValve(pct),
    driver: known ? driverLabel : driving ? "Pi via Shelly" : "HAC1",
    shelly: driving,
    commanded: num(controller.afterheat_valve_command),
    controller: ctl,
    known,
    effective,
    actual: pct,
    pulse,
    reason: driving && reasonRaw ? reasonRaw : null,
    zTop: ctl === "hac1" ? 100 : valveZoomTop(effective, pulse?.high ?? null),
    shellyConfigured,
    takeover,
  };
}

const LATCH_SUFFIX = /\s*·\s*slået fra til næste gem\s*$/i;

/** Hvorfor HAC1 styrer, selv om Shelly'en er sat op (kun for afterheat_valve_state hac1/cooldown/latched). */
export function valveTakeoverOf(controller: Dict, state: string): ValveTakeover {
  const st: ValveTakeover["state"] = state === "cooldown" || state === "latched" ? state : "hac1";
  const whyRaw =
    str(controller.afterheat_valve_handback_reason).trim() ||
    str(controller.afterheat_valve_reason).replace(LATCH_SUFFIX, "").trim();
  const why = whyRaw.replace(/[.\s]+$/, "");
  return {
    state: st,
    reason: why || null,
    headline: why ? `HAC1 har overtaget: ${why}` : "HAC1 har overtaget ventilen",
    hint:
      st === "latched"
        ? "Slået fra indtil indstillingerne gemmes igen"
        : st === "cooldown"
          ? "Shelly'en prøver igen om lidt"
          : null,
  };
}

/** "27 sek." / "1,5 min" / "2 min". */
export function fmtSeconds(sec: number | null): string {
  if (sec === null || !Number.isFinite(sec)) return "—";
  const s = Math.max(0, sec);
  if (s < 90) return `${Math.round(s).toLocaleString("da-DK")} sek.`;
  const min = Math.round((s / 60) * 10) / 10;
  return `${min.toLocaleString("da-DK", { maximumFractionDigits: 1 })} min`;
}

const yesNo = (v: unknown): string => (v === true ? "Ja" : v === false ? "Nej" : "—");

export interface ValveDetailRow {
  label: string;
  value: string;
  /** Rækken viser et problem (fx "Nej" ved Shelly'en svarer). */
  bad?: boolean;
}

/** Detaljerne om, hvad Shelly'en gør lige nu (den udvidede visning). Tom liste uden Shelly. */
export function valveDetailRows(v: ValveInfo, controller: Dict): ValveDetailRow[] {
  if (!v.shellyConfigured && !v.shelly) return [];
  const rows: ValveDetailRow[] = [];
  if (v.controller === "shelly") {
    if (v.pulse && v.effective !== null) {
      const p = v.pulse;
      rows.push({ label: "Virker som", value: fmtValve(v.effective) });
      rows.push({ label: "Varmestød", value: `skifter ${Math.round(p.low)}–${Math.round(p.high)} %` });
      const onS = pulseOnSeconds(p);
      rows.push({
        label: "Stødets længde",
        value: `${onS !== null ? `${fmtSeconds(onS)} ` : ""}hver ${fmtSeconds(p.periodS)}`,
      });
      if (p.duty !== null) rows.push({ label: "Åben (høj) i", value: `${fmtWholePct(p.duty)} af tiden` });
      rows.push({ label: "Lige nu", value: fmtValve(v.actual, true) });
    } else {
      rows.push({ label: "Åbning", value: fmtValve(v.effective) });
    }
    if (v.commanded !== null && v.actual !== null && Math.abs(v.commanded - v.actual) >= 0.05) {
      rows.push({ label: "Bedt om", value: fmtValve(v.commanded) });
    }
  }
  if (v.takeover) {
    rows.push({ label: "Hvorfor", value: v.takeover.reason ?? "—" });
    const retry = num(controller.afterheat_valve_retry_seconds);
    if (v.takeover.state === "cooldown" && retry !== null) rows.push({ label: "Prøver igen om", value: fmtSeconds(retry) });
  } else {
    rows.push({ label: "Hvorfor", value: str(controller.afterheat_valve_reason, "—") });
  }
  rows.push({ label: "Relæet trækker", value: yesNo(controller.afterheat_valve_relay_ok), bad: controller.afterheat_valve_relay_ok === false });
  rows.push({ label: "Shelly'en svarer", value: yesNo(controller.afterheat_shelly_online), bad: controller.afterheat_shelly_online === false });
  const err = str(controller.afterheat_shelly_error).trim();
  if (v.takeover && err) rows.push({ label: "Seneste fejl", value: err, bad: true });
  return rows;
}

/** Kort linje til oversigten, fx "Varmestød 11–16 % · 27 sek. hver 2 min · Shelly'en svarer". */
export function valveOverviewLine(v: ValveInfo, controller: Dict): string | null {
  if (v.controller !== "shelly") return null;
  const parts: string[] = [];
  if (v.pulse) {
    const p = v.pulse;
    parts.push(`Varmestød ${Math.round(p.low)}–${Math.round(p.high)} %`);
    const onS = pulseOnSeconds(p);
    if (onS !== null) parts.push(`${fmtSeconds(onS)} hver ${fmtSeconds(p.periodS)}`);
  } else if (v.reason) {
    parts.push(v.reason);
  }
  const online = controller.afterheat_shelly_online;
  parts.push(online === false ? "Shelly'en svarer ikke" : online === true ? "Shelly'en svarer" : "");
  if (controller.afterheat_valve_relay_ok === false) parts.push("relæet trækker ikke");
  const text = parts.filter(Boolean).join(" · ");
  return text || null;
}

/**
 * Den korte note under ventilbjælken i Styring-panelet (1.14.0-beta.14). Varmestødets område står allerede
 * i bjælkens forklaring, så her står kun stødets længde (eller hvorfor) og om Shelly'en svarer.
 */
export function valveDockNote(v: ValveInfo, controller: Dict): string | null {
  if (v.controller !== "shelly") return null;
  const parts: string[] = [];
  if (v.pulse) {
    const p = v.pulse;
    const onS = pulseOnSeconds(p);
    if (onS !== null) parts.push(`Stød på ${fmtSeconds(onS)} hver ${fmtSeconds(p.periodS)}`);
  } else if (v.reason) {
    parts.push(v.reason);
  }
  const online = controller.afterheat_shelly_online;
  if (online === false) parts.push("Shelly'en svarer ikke");
  else if (online === true) parts.push("Shelly'en svarer");
  if (controller.afterheat_valve_relay_ok === false) parts.push("relæet trækker ikke");
  return parts.length ? parts.join(" · ") : null;
}

/** Hvem der styrer ventilen, kort til overskriften i Styring-panelet. */
export function valveDriverShort(v: ValveInfo): string {
  if (v.controller === "shelly") return "Shelly styrer";
  if (v.controller === "starting") return "Shelly tager over";
  return v.takeover ? "HAC1 har overtaget" : "HAC1 styrer";
}

/**
 * Skal detaljerne være åbne? De åbner af sig selv, når Shelly'en begynder at styre
 * (medmindre brugeren selv har lukket dem i denne session); ellers bevares brugerens valg.
 */
export function valveDetailsOpenNext(prevDrives: boolean, drives: boolean, open: boolean, userClosed: boolean): boolean {
  if (drives && !prevDrives) return !userClosed;
  return open;
}

/** Kort tekst til linjer som "Ventil 13,4 % · Shelly" / "Ventil ≈12,1 % · varmestød" / "Shelly tager over". */
export function valveShortText(v: ValveInfo): string {
  if (v.controller === "starting") return "Shelly tager over";
  if (v.pulse && v.effective !== null) return `Ventil ≈${fmtValve(v.effective)} · varmestød`;
  return `Ventil ${fmtValve(v.effective ?? v.pct)} · Shelly`;
}

export function valveHeadline(v: ValveInfo): string {
  if (v.controller === "starting") return "Shelly'en overtager ventilen";
  if (v.controller === "hac1") return `Ventilen er ${fmtValve(v.pct, true)} åben`;
  if (v.pulse && v.effective !== null) return `Ventilen virker som ${fmtValve(v.effective)} åben`;
  return `Ventilen er ${fmtValve(v.effective)} åben`;
}

const fmtWholePct = (n: number): string => `${Math.round(n).toLocaleString("da-DK")} %`;

/** "hvert 2. minut", "hvert minut", "hvert 90. sekund". */
export function fmtEvery(periodS: number): string {
  const s = Math.round(periodS);
  if (s === 60) return "hvert minut";
  return s % 60 === 0 ? `hvert ${s / 60}. minut` : `hvert ${s}. sekund`;
}

/** Den forklarende linje under overskriften (null = ingen). HAC1 bruger sin egen forklaring. */
export function valveSubline(v: ValveInfo): string | null {
  if (v.controller === "starting") return "Det tager et øjeblik. Ventilen står stille imens.";
  if (v.controller === "hac1") return null;
  if (v.pulse && v.effective !== null) {
    const p = v.pulse;
    const share = p.duty !== null ? `, ca. ${fmtWholePct(p.duty)} af tiden` : "";
    return (
      // periodS is the whole cycle, not the length of the high pulse.
      `Korte varmestød: den står på ${fmtWholePct(p.low)} og åbner kort til ${fmtWholePct(p.high)} ` +
      `${fmtEvery(p.periodS)}${share}. ` +
      `Det er helt normalt og giver samme varme som ${fmtValve(v.effective)}.`
    );
  }
  return v.reason;
}

// ---------------------------------------------------------------- luft efter fladen (1.14.0-beta.13)
// Pi'en kan styre efter HAC1's føler efter eftervarmefladen eller efter en egen 1-wire-føler
// (rollen "after_coil"). HAC1's føler er altid med som kontrol.

export interface OneWireRoleEntry {
  role: string;
  name: string;
}

export interface AirSourceInfo {
  setting: "hac1" | "onewire";
  active: "hac1" | "onewire";
  reason: string | null;
  hac1: number | null;
  own: number | null;
  ownAge: number | null;
  assignedId: string | null;
  suggestionId: string | null;
  sensors: { id: string; temperature: number | null; role: string; name: string }[];
}

/** Eftervarmefladen (1.14.0-beta.33): vand eller el. Frostlåsen virker kun på en vandflade. */
export interface CoilInfo {
  /** Brugerens valg i formularen: "auto", "water" eller "electric". */
  choice: "auto" | "water" | "electric";
  /** Den flade styringen regner med lige nu (det gemte valg eller det automatisk fundne). */
  water: boolean;
  autoLabel: string;
  help: string;
}

export function coilInfo(c: Dict, draftChoice?: string): CoilInfo {
  const raw = draftChoice ?? str(c.afterheat_coil_choice, "auto");
  const choice = raw === "water" || raw === "electric" ? raw : "auto";
  const evidence = str(c.hw_water_coil_evidence);
  const autoWater = str(c.afterheat_coil) === "water";
  const water = choice === "auto" ? autoWater : choice === "water";
  const autoLabel = autoWater
    ? `Automatisk (vandflade${evidence ? `, fundet: ${evidence}` : ""})`
    : "Automatisk (elflade, intet vand fundet endnu)";
  const help = choice !== "auto"
    ? (water ? "Valgt: vandflade. Frostlåsen beskytter den." : "Valgt: elflade. Den kan ikke fryse, så frostlåsen er ikke i brug.")
    : autoWater
      ? "Fundet af sig selv. Vælg selv, hvis det er forkert."
      : "Skifter selv til vandflade, når der findes en HAC 1, vandfølere eller en Shelly-ventil.";
  return { choice, water, autoLabel, help };
}

export function airSourceInfo(c: Dict): AirSourceInfo {
  const sensors = (Array.isArray(c.onewire_sensors) ? c.onewire_sensors : [])
    .filter((s): s is Dict => typeof s === "object" && s !== null)
    .map(s => ({ id: str(s.id), temperature: num(s.temperature), role: str(s.role, "none"), name: str(s.name) }))
    .filter(s => s.id !== "");
  const assigned = sensors.find(s => s.role === "after_coil");
  const suggestion = str(c.onewire_after_coil_suggestion);
  return {
    setting: c.afterheat_air_source === "onewire" ? "onewire" : "hac1",
    active: c.afterheat_air_source_active === "onewire" ? "onewire" : "hac1",
    reason: str(c.afterheat_air_source_reason) || null,
    // HAC1's own T2AH (since 1.14.0-beta.18 actual_supply_air_temperature is the own sensor when it steers).
    hac1: num(c.hac1_t2ah_temperature ?? c.heating_coil_after_temperature ??
      (String(c.actual_supply_air_temperature_source ?? "").startsWith("hac1") ? c.actual_supply_air_temperature : null)),
    own: num(c.afterheat_after_onewire_temperature),
    ownAge: num(c.afterheat_after_onewire_age_seconds),
    assignedId: assigned ? assigned.id : null,
    suggestionId: !assigned && suggestion && sensors.some(s => s.id === suggestion) ? suggestion : null,
    sensors,
  };
}

/** De følere, der kan vælges som "Efter eftervarmeflade": uden rolle eller med den rolle i forvejen. */
export function afterCoilCandidates(info: AirSourceInfo): AirSourceInfo["sensors"] {
  return info.sensors.filter(s => s.role === "none" || s.role === "after_coil");
}

/** Rollekortet med `sensorId` som eneste føler efter fladen ("" fjerner rollen). Andre følere røres ikke. */
export function withAfterCoilRole(roles: unknown, sensorId: string): Record<string, OneWireRoleEntry> {
  const next: Record<string, OneWireRoleEntry> = {};
  if (roles && typeof roles === "object" && !Array.isArray(roles)) {
    for (const [id, entry] of Object.entries(roles as Record<string, unknown>)) {
      const e = (entry && typeof entry === "object" ? entry : {}) as Dict;
      next[id] = { role: str(e.role, "none"), name: str(e.name) };
    }
  }
  for (const [id, entry] of Object.entries(next)) {
    if (entry.role === "after_coil" && id !== sensorId) next[id] = { ...entry, role: "none" };
  }
  if (sensorId) next[sensorId] = { role: "after_coil", name: next[sensorId]?.name ?? "" };
  return next;
}

/** Kort linje om hvilken føler der styrer nu. */
export function airSourceLine(info: AirSourceInfo): string {
  if (info.setting === "hac1") return "Pi'en styrer efter HAC1's føler";
  if (info.active === "onewire") return "Pi'en styrer efter din egen føler";
  return info.reason ?? "HAC1's føler bruges";
}

// ---------------------------------------------------------------- 1-Wire-roller og udsugningskanal (1.14.0-beta.31)

/** Rollerne en 1-Wire-føler kan få (samme liste som gatewayens onewire_extras.ROLES). */
export const ONEWIRE_ROLE_OPTIONS: { role: string; label: string; afterheat?: boolean }[] = [
  { role: "none", label: "Ikke tildelt" },
  { role: "t2", label: "T2 (før eftervarme)" },
  { role: "after_coil", label: "Efter eftervarmeflade", afterheat: true },
  { role: "attic", label: "Loftrum" },
  { role: "extract_duct", label: "Udsugningskanal" },
  { role: "intake", label: "Udeluft ind (før veksleren)" },
  { role: "exhaust", label: "Afkast (efter veksleren)" },
  { role: "water_flow", label: "Fremløb (vand)", afterheat: true },
  { role: "water_return", label: "Retur (vand)", afterheat: true },
  { role: "other", label: "Ekstra føler" },
];

/** Roller kun én føler kan have ad gangen. */
export const ONEWIRE_UNIQUE_ROLES = ["t2", "after_coil", "extract_duct", "intake", "exhaust", "water_flow", "water_return"];

/**
 * Rollekortet med `role` på `sensorId`. En rolle, kun én føler må have, fjernes fra den føler,
 * der havde den før, også når den kun havde den fra 1-Wire-tjenestens egen parring.
 */
export function withOneWireRole(
  roles: unknown,
  sensors: { id: string; role: string }[],
  sensorId: string,
  role: string,
): Record<string, OneWireRoleEntry> {
  const next: Record<string, OneWireRoleEntry> = {};
  if (roles && typeof roles === "object" && !Array.isArray(roles)) {
    for (const [id, entry] of Object.entries(roles as Record<string, unknown>)) {
      const e = (entry && typeof entry === "object" ? entry : {}) as Dict;
      next[id] = { role: str(e.role, "none"), name: str(e.name) };
    }
  }
  if (ONEWIRE_UNIQUE_ROLES.includes(role)) {
    for (const [id, entry] of Object.entries(next)) {
      if (entry.role === role && id !== sensorId) next[id] = { ...entry, role: "none" };
    }
    for (const sensor of sensors) {
      if (sensor.id !== sensorId && !next[sensor.id] && sensor.role === role) next[sensor.id] = { role: "none", name: "" };
    }
  }
  next[sensorId] = { role, name: next[sensorId]?.name ?? "" };
  return next;
}

const EXTRACT_DUCT_STATUS: Record<string, string> = {
  ok: "Måler",
  none: "Ingen føler har rollen",
  stale: "Ingen ny måling",
  range: "Måler noget, der ikke kan passe",
  disagree: "Mere end 5 grader fra anlæggets T3",
};

const T3_LEARNING: Record<string, string> = {
  no_sensor: "Venter på kanalføleren",
  no_t3: "Venter på anlæggets T3",
  standby: "Anlægget står stille",
  bypass: "Bypass er åben",
  frost: "Anlæggets frostsikring er i gang",
  fireplace: "Pejsefunktionen er i gang",
  fan_change: "Blæserne har skiftet trin, venter på rolig drift",
  settling: "Venter på rolig drift (15 min)",
  unsteady: "Temperaturen ændrer sig, venter",
  learning: "Måler",
  ready: "Klar",
};

/** Hvorfor kanalføleren ikke bruges lige nu (extract_air_status, 1.14.0-beta.32). */
const EXTRACT_AIR_STATUS: Record<string, string> = {
  ok: "Kanalføleren",
  not_configured: "Anlæggets T3 (ingen kanalføler)",
  missing: "Anlæggets T3 – kanalføleren svarer ikke",
  stale: "Anlæggets T3 – kanalføleren har ikke målt i over et minut",
  range: "Anlæggets T3 – kanalføleren måler noget, der ikke kan passe",
  disagree: "Anlæggets T3 – kanalføleren er mere end 5 grader fra T3",
  returning: "Anlæggets T3 – kanalføleren måler igen og tages i brug om lidt",
  error: "Anlæggets T3 – valget af føler fejlede",
};

export interface ExtractDuctInfo {
  assigned: boolean;
  value: number | null;
  status: string;
  statusText: string;
  usedSource: "onewire" | "t3" | null;
  usedText: string;
  /** Kanalføleren skulle bruges, men Pi'en bruger anlæggets T3 (vises som advarsel). */
  fallback: boolean;
  t3Raw: number | null;
  /** Typisk forskel kanalføler − anlæggets T3 (median ved rolig drift). Kun til oplysning. */
  difference: number | null;
  samples: number;
  samplesNeeded: number;
  learningText: string;
}

/**
 * Den egne føler i udsugningskanalen. Siden 1.14.0-beta.32 er den udsugningstemperaturen overalt,
 * når den måler rigtigt; ellers bruges anlæggets egen T3. Ingen af dem rettes.
 */
export function extractDuctInfo(c: Dict): ExtractDuctInfo {
  const sensors = Array.isArray(c.onewire_sensors) ? c.onewire_sensors : [];
  const assigned = sensors.some(s => typeof s === "object" && s !== null && (s as Dict).role === "extract_duct");
  const status = str(c.extract_duct_onewire_status, "none");
  const source = str(c.extract_air_temperature_source);
  const usedSource = source === "onewire_extract_duct" ? "onewire" : source === "t3" ? "t3" : null;
  const airStatus = str(c.extract_air_status, usedSource === "onewire" ? "ok" : "not_configured");
  const fallback = c.extract_air_fallback === true || (airStatus !== "ok" && airStatus !== "not_configured");
  const samples = num(c.duct_t3_offset_samples) ?? 0;
  const samplesNeeded = num(c.duct_t3_offset_samples_needed) ?? 120;
  const learning = str(c.duct_t3_offset_learning, "no_sensor");
  const learningBase = T3_LEARNING[learning] ?? learning;
  return {
    assigned,
    value: num(c.extract_duct_onewire_temperature),
    status,
    statusText: EXTRACT_DUCT_STATUS[status] ?? status,
    usedSource,
    usedText: usedSource === "onewire" ? "Kanalføleren" : EXTRACT_AIR_STATUS[airStatus] ?? "Anlæggets T3",
    fallback,
    t3Raw: num(c.extract_temp_raw),
    difference: num(c.extract_duct_t3_difference_k) ?? num(c.duct_t3_offset_suggested_k),
    samples,
    samplesNeeded,
    learningText: learning === "learning" ? `${learningBase}: ${samples} af ${samplesNeeded} målinger` : learningBase,
  };
}

/** Temperaturforskel med fortegn, fx "+0,70 K". */
export function fmtSignedK(v: unknown, digits = 2): string {
  const n = num(v);
  if (n === null) return "—";
  const text = Math.abs(n).toLocaleString("da-DK", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return `${n < 0 ? "−" : "+"}${text} K`;
}

/** Målingen af ventilens åbningspunkt, som gatewayen melder den (afterheat_valve_crack_test, 1.14.0-beta.19). */
export function crackTestInfo(controller: Dict): {
  status: string;
  running: boolean;
  text: string | null;
  crackPercent: number | null;
  gainKPerPercent: number | null;
  pulseLow: number | null;
  pulseHigh: number | null;
  /** Forslaget kan bruges ("Brug forslaget"): målingen er færdig og gav åbnepunkt og et par til varmestødene. */
  canApply: boolean;
  /** Hvorfor målingen ikke kan startes lige nu (fra gatewayen), ellers null. */
  blockedReason: string | null;
  /** Tekst om at blæseren holdes fast under målingen, ellers null. */
  fanHoldText: string | null;
  fanHoldLevel: number | null;
} {
  const raw = (controller.afterheat_valve_crack_test ?? {}) as Dict;
  const status = str(raw.status) || "idle";
  const reason = str(raw.reason);
  const step = str(raw.step);
  const suggestion = (raw.suggestion ?? null) as Dict | null;
  let text: string | null = null;
  if (status === "running") text = `Måler nu${step ? `: ${step}` : ""}. Det tager op til en halv time.`;
  else if (status === "aborted") text = `Målingen blev stoppet: ${reason || "ukendt årsag"}.`;
  else if (status === "refused") text = `Målingen kunne ikke starte: ${reason || "ukendt årsag"}.`;
  else if (status === "done") text = suggestion ? str(suggestion.text) || "Målingen er færdig." : "Målingen er færdig.";
  const crackPercent = suggestion ? num(suggestion.crack_percent) : null;
  const pulseLow = suggestion ? num(suggestion.pulse_low_percent) : null;
  const pulseHigh = suggestion ? num(suggestion.pulse_high_percent) : null;
  return {
    status,
    running: status === "running",
    text,
    crackPercent,
    gainKPerPercent: suggestion ? num(suggestion.gain_k_per_percent) : null,
    pulseLow,
    pulseHigh,
    canApply: status === "done" && crackPercent !== null && pulseLow !== null && pulseHigh !== null,
    blockedReason: str(raw.blocked_reason) || null,
    fanHoldText: str(raw.fan_hold_text) || null,
    fanHoldLevel: num(raw.fan_hold_level),
  };
}

/** Anlæggets egen frostsikring: hvad der udløste den, og om tilluftsblæseren kører forkert uden frost. */
export function unitFrostInfo(controller: Dict): { sourceText: string | null; fanFault: boolean; faultText: string } {
  const source = str(controller.actual_unit_frost_source);
  const active = controller.actual_unit_frost_protection === true;
  const sourceText = !active ? null : source === "status" ? "anlæggets egen melding" : source === "rpm" ? "ud fra blæserens omdrejninger" : null;
  return {
    sourceText,
    fanFault: controller.actual_unit_frost_fan_fault === true,
    faultText: "Tilluftsblæseren kører langt under det forventede, og det skyldes ikke frost",
  };
}

/** "Lær forfra" for eftervarmens model: hvornår, og om den stadig lærer (afterheat_model, 1.14.0-beta.19). */
export function relearnInfo(model: Dict | null | undefined): { learning: boolean; since: number | null; text: string | null } {
  const m = (model ?? {}) as Dict;
  const since = num(m.relearn_at);
  const learning = str(m.state) === "learning";
  if (!learning || since === null) return { learning, since, text: null };
  const at = new Date(since * 1000);
  const clock = `${String(at.getHours()).padStart(2, "0")}:${String(at.getMinutes()).padStart(2, "0")}`;
  const why = str(m.relearn_reason) === "basis changed" ? " (målingen af luften er ændret)" : "";
  return { learning, since, text: `Lærer forfra siden ${clock}${why}` };
}

/** Hvor langt eftervarmens model er nået (afterheat_model_*, 1.14.0-beta.23): ordet, procenten og en linje på dansk. */
export interface ModelProgress {
  state: "learning" | "uncertain" | "ready" | null;
  word: string;
  percent: number | null;
  text: string | null;
  tone: "blue" | "teal" | "amber" | "muted";
  /** Lærer stadig og styrer forsigtigere opad imens. */
  paceLimited: boolean;
}

export function modelProgress(controller: Dict | null | undefined): ModelProgress {
  const c = (controller ?? {}) as Dict;
  const raw = str(c.afterheat_model_state) || str(((c.afterheat_model ?? {}) as Dict).state);
  const state = raw === "learning" || raw === "uncertain" || raw === "ready" ? raw : null;
  const p = num(c.afterheat_model_progress_percent);
  const percent = p === null ? null : Math.max(0, Math.min(100, Math.round(p)));
  const text = str(c.afterheat_model_text) || null;
  const paceLimited = c.afterheat_model_pace_limited === true;
  if (state === "learning") return { state, word: "Lærer", percent, text, tone: "blue", paceLimited };
  if (state === "uncertain") return { state, word: "Usikker", percent: 100, text, tone: "amber", paceLimited: false };
  if (state === "ready") return { state, word: "Klar", percent: 100, text, tone: "teal", paceLimited: false };
  return { state: null, word: "", percent: null, text: null, tone: "muted", paceLimited: false };
}

/** Linjen uden det ord, der allerede står foran (fx "Klar · rammer …" → "rammer …"). */
export function modelProgressDetail(info: ModelProgress): string {
  const text = info.text ?? "";
  if (!info.word) return text;
  return text
    .replace(/^Lærer anlægget at kende:\s*\d+\s*%\s*(·\s*)?/, "")
    .replace(new RegExp(`^${info.word}(\\s*[·:]\\s*|$)`), "");
}

/** Fremløbet, som eftervarmens styring regner med, og hvor det kommer fra (afterheat_water, 1.14.0-beta.20). */
export function waterUsedText(controller: Dict): string {
  const value = num(controller.afterheat_water_used_c);
  if (value === null) return "Ukendt (regner med luften alene)";
  const where: Record<string, string> = {
    coil: "egen føler",
    district: "fjernvarmeunitten",
    held: "egen følers seneste måling",
  };
  const source = where[str(controller.afterheat_water_source)] ?? "";
  const text = `${value.toFixed(1).replace(".", ",")} °C`;
  return source ? `${text} (${source})` : text;
}

/** Et målepunkt fra balance-kalibreringen: x = indblæsning/udsugning i omdrejninger, d = ε ud − ε ind (%-point). */
export type CalibrationPoint = { x: number; d: number; supply: number | null; steady: boolean };

/** Et fund i rapporten: hvad der blev set, hvad det KAN skyldes (mest sandsynligt først) og hvad man kan gøre. */
export type CalibrationFinding = { seen: string; causes: string[]; check: string };

export type CalibrationReport = {
  kind: "adjustment" | "possible_fault" | "no_result";
  title: string;
  conclusion: string;
  findings: CalibrationFinding[];
  notes: string[];
  fixAllowed: boolean;
  fixWarning: string | null;
  createdAt: number | null;
  ratioOld: number | null;
  ratioNew: number | null;
  ratioMeasured: number | null;
  recovery: number | null;
  atticAir: number | null;
  crossingSupply: number | null;
  airflowText: string | null;
  before: { supplyPercent: number | null; supplyM3h: number | null } | null;
  after: { supplyPercent: number | null; supplyM3h: number | null } | null;
  level: number | null;
  methodNote: string;
  /** Tegn på over-/undertryk, brugeren selv kan tjekke (fx en yderdør, der er svær at lukke). */
  checklist: string[];
  t1Doubtful: boolean;
};

function calibrationReport(raw: Dict | null): CalibrationReport | null {
  if (!raw || typeof raw !== "object") return null;
  const kind = str(raw.kind);
  if (kind !== "adjustment" && kind !== "possible_fault" && kind !== "no_result") return null;
  const findings = Array.isArray(raw.findings)
    ? (raw.findings as Dict[]).map(f => ({
        seen: str(f.seen),
        causes: Array.isArray(f.causes) ? (f.causes as unknown[]).map(c => str(c)).filter(Boolean) : [],
        check: str(f.check),
      }))
    : [];
  const air = (raw.airflow ?? null) as Dict | null;
  const crossing = (raw.crossing ?? null) as Dict | null;
  return {
    kind,
    title: str(raw.title),
    conclusion: str(raw.conclusion),
    findings,
    notes: Array.isArray(raw.notes) ? (raw.notes as unknown[]).map(n => str(n)).filter(Boolean) : [],
    fixAllowed: raw.fix_allowed === true,
    fixWarning: str(raw.fix_warning) || null,
    createdAt: num(raw.created_at),
    ratioOld: num(raw.ratio_old),
    ratioNew: num(raw.ratio_new),
    ratioMeasured: num(raw.ratio_measured),
    recovery: num(raw.recovery_at_balance),
    atticAir: num(raw.attic_air_percent),
    crossingSupply: crossing ? num(crossing.supply_percent) : null,
    airflowText: str(raw.airflow_text) || null,
    before: air ? { supplyPercent: num(air.supply_percent_now), supplyM3h: num(air.supply_real_m3h) } : null,
    after: air && num(air.supply_percent_new) !== null
      ? { supplyPercent: num(air.supply_percent_new), supplyM3h: num(air.supply_new_m3h) } : null,
    level: air ? num(air.level) : null,
    methodNote: str(raw.method_note),
    checklist: Array.isArray(raw.checklist) ? (raw.checklist as unknown[]).map(c => str(c)).filter(Boolean) : [],
    t1Doubtful: raw.t1_doubtful === true,
  };
}

/**
 * Balance-kalibreringen (1.14.0-beta.34) som WebUI'en viser den. Kortet vises kun, mens det er koldt nok
 * udenfor (gatewayen giver "available" med hysterese), mens en kørsel er i gang, eller når der ligger en
 * rapport, der ikke er lukket (et resultat, der ikke er brugt, eller en rettelse, der kan fortrydes).
 */
export function balanceCalibrationInfo(controller: Dict): {
  visible: boolean;
  running: boolean;
  canStart: boolean;
  canApply: boolean;
  canUndo: boolean;
  step: number | null;
  steps: number | null;
  progress: number;
  remainingMinutes: number | null;
  statusText: string;
  durationText: string;
  epsIn: number | null;
  epsOut: number | null;
  condensing: boolean;
  points: CalibrationPoint[];
  line: { slope: number; intercept: number } | null;
  zeroX: number | null;
  ratio: number | null;
  confidence: string | null;
  resultText: string | null;
  report: CalibrationReport | null;
} {
  const raw = (controller.balance_calibration ?? {}) as Dict;
  const state = str(raw.state) || "idle";
  const running = state === "running";
  const available = raw.available === true;
  const result = (raw.result ?? null) as Dict | null;
  const report = calibrationReport((raw.report ?? null) as Dict | null);
  const canApply = raw.usable === true && !!result && num(result.ratio) !== null;
  const canUndo = raw.can_undo === true;
  const step = num(raw.step);
  const steps = num(raw.steps);
  const remaining = num(raw.remaining_seconds);
  const remainingMinutes = remaining !== null ? Math.max(1, Math.round(remaining / 60)) : null;
  const done = num((raw.points as unknown[] | undefined)?.length) ?? 0;
  const progress = running && steps ? Math.min(1, Math.max(0, done / steps)) : state === "done" ? 1 : 0;
  const live = (raw.live ?? {}) as Dict;
  const points: CalibrationPoint[] = Array.isArray(raw.points)
    ? (raw.points as Dict[])
        .map(p => ({ x: num(p.x) ?? NaN, d: num(p.d) ?? NaN, supply: num(p.supply_percent), steady: p.steady !== false }))
        .filter(p => Number.isFinite(p.x) && Number.isFinite(p.d))
    : [];
  const slope = result ? num(result.slope) : null;
  const intercept = result ? num(result.intercept) : null;
  const level = running ? num(raw.level) : num(raw.normal_level) ?? num(raw.level);
  let statusText = "";
  if (running) {
    statusText = `Skridt ${step ?? "?"} af ca. ${steps ?? "?"}`
      + (remainingMinutes !== null ? ` · ca. ${remainingMinutes} min tilbage` : "");
  } else if (state === "aborted") {
    statusText = `Sidste kørsel blev stoppet: ${str(raw.reason) || "ukendt årsag"}`;
  } else if (state === "done") {
    statusText = result ? str(result.text) : "Kørslen er færdig.";
  }
  const confidence = result ? str(result.confidence) || null : null;
  const reportOpen = !!report && raw.dismissed !== true && (canApply || canUndo || !raw.applied_at);
  return {
    visible: running || available || reportOpen || canApply || (canUndo && raw.dismissed !== true),
    running,
    canStart: available && !running,
    canApply: canApply && (report ? report.fixAllowed : true),
    canUndo,
    step,
    steps,
    progress,
    remainingMinutes,
    statusText,
    durationText: `Tager ca. 1–1½ time. Anlægget kører imens på trin ${level ?? "normal"}`
      + " med fast udsugning, og kun indblæsningen flyttes op eller ned, til luften ind og ud mødes.",
    epsIn: num(live.eps_in),
    epsOut: num(live.eps_out),
    condensing: live.condensing === true,
    points,
    line: slope !== null && intercept !== null ? { slope, intercept } : null,
    zeroX: result ? num(result.zero_x) : null,
    ratio: result ? num(result.ratio) : null,
    confidence: confidence === "high" ? "høj" : confidence === "medium" ? "middel" : confidence === "low" ? "lav" : null,
    resultText: result ? str(result.text) || null : null,
    report,
  };
}
