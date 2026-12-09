export type Dict = Record<string, unknown>;

export type ViewId = "overview" | "history" | "schedule" | "settings" | "technique" | "system";
export type ThemeChoice = "dark" | "light" | "system";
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

/** Ventilens rigtige åbning (én decimal) og hvem der styrer den. */
export interface ValveInfo {
  pct: number | null;
  text: string;
  driver: string;
  shelly: boolean;
  commanded: number | null;
}

export function fmtValve(v: unknown): string {
  const n = num(v);
  return n === null ? "—" : `${n.toLocaleString("da-DK", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} %`;
}

export function valveInfo(controller: Dict): ValveInfo {
  const shelly = controller.afterheat_valve_active === true;
  let pct = num(controller.actual_afterheat_valve_percent) ?? num(controller.afterheat_valve_percent);
  if (pct === null) {
    const lvl = num(controller.actual_afterheat_level) ?? num(controller.afterheat_level);
    if (lvl !== null) pct = Math.max(0, Math.min(10, lvl)) * 10;
  }
  if (pct !== null) pct = Math.max(0, Math.min(100, pct));
  return {
    pct,
    text: fmtValve(pct),
    driver: shelly ? "Pi via Shelly" : "HAC1",
    shelly,
    commanded: num(controller.afterheat_valve_command),
  };
}
