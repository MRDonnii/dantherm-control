// The commissioning guide ("indregulering") for an installation without the HCP 4 panel.
// Pure logic only, so node --test can check it (tests/fan-commissioning.test.mjs).
import type { Dict } from "./types";

/** sessionStorage key: "Jeg skriver tallene ind senere" hides the guide for this browser session. */
export const SNOOZE_KEY = "dc.fanCommissioning.later";
/** Window event that opens the guide (the row in Opsætning › Luftbalance & indregulering sends it). */
export const OPEN_EVENT = "dc:open-fan-commissioning";

// Gear on the bus for step 3: the knobs are printed 46..91 and the HCP 4 sends the value + 1.
export const NOMINAL_RANGE: [number, number] = [46, 92];
export const OFFSET_RANGE: [number, number] = [10, 30];
export const OFFSET_DEFAULT = 25;
/** The 16 numbers printed around each rotary switch on the HCP 4's rear, clockwise from the bottom. */
export const KNOB_VALUES: number[] = Array.from({ length: 16 }, (_, i) => 46 + 3 * i);
/** Measured on one HCP 4: it sends the knob value + 1 to the unit (73 -> 74). Same as the gateway. */
export const KNOB_GEAR_OFFSET = 1;
/** Seconds to wait after the lamp lights before fetching (the HCP 4 ramps softly). */
export const CAPTURE_WAIT_S = 15;

type StorageLike = Pick<Storage, "getItem" | "setItem">;

export type CapturedStep = { supply: number; extract: number; at?: number };
export type CaptureKey = "step1" | "step2" | "step3" | "step4";
const CAPTURE_KEYS: CaptureKey[] = ["step1", "step2", "step3", "step4"];
export type CommissioningInfo = {
  known: boolean;
  pending: boolean;
  source: string | null;
  text: string;
  supply: number | null;
  extract: number | null;
  offset: number | null;
  captured: Partial<Record<CaptureKey, CapturedStep>>;
  derivedOffset: number | null;
  warnings: string[];
  bus: { supply: number | null; extract: number | null; age: number | null; stable: number | null; waitLeft: number | null };
};

function int(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? Math.round(v) : null;
}

export function commissioningInfo(controller: Dict): CommissioningInfo {
  const raw = (controller.fan_commissioning && typeof controller.fan_commissioning === "object"
    ? controller.fan_commissioning : null) as Dict | null;
  const captured: CommissioningInfo["captured"] = {};
  const capturedRaw = (raw?.captured && typeof raw.captured === "object" ? raw.captured : {}) as Dict;
  for (const key of CAPTURE_KEYS) {
    const entry = capturedRaw[key] as Dict | undefined;
    const supply = int(entry?.supply);
    const extract = int(entry?.extract);
    if (supply !== null && extract !== null) captured[key] = { supply, extract, at: int(entry?.at) ?? undefined };
  }
  const bus = (raw?.bus && typeof raw.bus === "object" ? raw.bus : {}) as Dict;
  const ages = [bus.supply_age, bus.extract_age].filter(v => typeof v === "number") as number[];
  return {
    known: raw !== null,
    pending: raw !== null && raw.status !== "done",
    source: typeof raw?.source === "string" ? raw.source : null,
    text: typeof raw?.text === "string" ? raw.text : "",
    supply: int(raw?.supply_gear),
    extract: int(raw?.extract_gear),
    offset: int(raw?.offset),
    captured,
    derivedOffset: int(raw?.derived_offset),
    warnings: Array.isArray(raw?.warnings) ? (raw.warnings as unknown[]).filter(w => typeof w === "string") as string[] : [],
    bus: {
      supply: int(bus.supply),
      extract: int(bus.extract),
      age: ages.length ? Math.max(...ages) : null,
      stable: int(bus.stable_seconds),
      waitLeft: int(raw?.settle_seconds_left),
    },
  };
}

export function isSnoozed(storage: StorageLike | null | undefined): boolean {
  try {
    return storage?.getItem(SNOOZE_KEY) === "1";
  } catch {
    return false;
  }
}

export function snooze(storage: StorageLike | null | undefined): void {
  try {
    storage?.setItem(SNOOZE_KEY, "1");
  } catch {
    // Private mode without storage: the guide simply asks again.
  }
}

/** May this login save the commissioning? (Plain users may not change technical settings.) */
export function canCommission(auth: { enabled?: boolean; role?: string | null } | null | undefined): boolean {
  if (!auth?.enabled) return true;
  return auth.role === "admin" || auth.role === "technician";
}

/** Open the guide by itself? Only while pending, once per page load, and not after "senere" in this session. */
export function shouldAutoOpen(
  controller: Dict,
  storage: StorageLike | null | undefined,
  alreadyShown: boolean,
  allowed = true,
): boolean {
  if (alreadyShown || !allowed) return false;
  const info = commissioningInfo(controller);
  return info.known && info.pending && !isSnoozed(storage);
}

/** Who drives the bus right now, in plain words (the guide shows it live). */
export function masterInfo(controller: Dict): { who: "pi" | "hcp4" | "unknown"; text: string } {
  const master = controller.active_master;
  if (master === "hcp4" || controller.hcp4_active === true) {
    return { who: "hcp4", text: "HCP 4 styrer anlægget. Pi'en lytter med og skriver intet." };
  }
  if (master === "pi") return { who: "pi", text: "Pi'en styrer anlægget." };
  return { who: "unknown", text: "Pi'en lytter på bussen og har ikke taget over endnu." };
}

/** Gear the HCP 4 sends for a knob value, or null when it is not one of the 16 printed numbers. */
export function knobToGear(value: number | null | undefined): number | null {
  return typeof value === "number" && KNOB_VALUES.includes(value) ? value + KNOB_GEAR_OFFSET : null;
}

/** Degrees clockwise from straight up for a printed knob value (46 at the bottom, 70 at the top). */
export function knobAngle(value: number): number {
  return (180 + 22.5 * KNOB_VALUES.indexOf(value)) % 360;
}

/** Step 4 as the HCP 4 runs it: the higher fan at gear 100, the other keeps the step-3 difference. */
export function step4For(supply: number, extract: number): { supply: number; extract: number } {
  const difference = Math.abs(extract - supply);
  return extract >= supply ? { supply: 100 - difference, extract: 100 } : { supply: 100, extract: 100 - difference };
}

/** The four steps (gear per fan) as the HCP 4 derives them from step 3 and the offset. */
export function ladder(supply: number, extract: number, offset: number, maxSupply?: number, maxExtract?: number) {
  const top = step4For(supply, extract);
  return [1, 2, 3, 4].map(level => ({
    level,
    supply: level === 4 ? (maxSupply ?? top.supply) : Math.max(1, supply - (3 - level) * offset),
    extract: level === 4 ? (maxExtract ?? top.extract) : Math.max(1, extract - (3 - level) * offset),
  }));
}

function wholeIn(value: number, [low, high]: [number, number]): boolean {
  return Number.isInteger(value) && value >= low && value <= high;
}

/** A plain error for typed-in values, or null when they can be saved. */
export function manualError(supply: number | null, extract: number | null, offset: number | null): string | null {
  const [low, high] = NOMINAL_RANGE;
  if (supply === null || !wholeIn(supply, NOMINAL_RANGE)) return `Indblæsning på trin 3 skal være et helt tal fra ${low} til ${high}.`;
  if (extract === null || !wholeIn(extract, NOMINAL_RANGE)) return `Udsugning på trin 3 skal være et helt tal fra ${low} til ${high}.`;
  if (offset !== null && !wholeIn(offset, OFFSET_RANGE)) {
    return `Afstanden mellem trinene skal være et helt tal fra ${OFFSET_RANGE[0]} til ${OFFSET_RANGE[1]}.`;
  }
  if (supply > extract) return "Indblæsningen må ikke være højere end udsugningen.";
  return null;
}

export type GuidePath = "start" | "bus" | "manual" | "keep";
export type GuideStep = { id: string; title: string };

export const GUIDE_STEPS: Record<GuidePath, GuideStep[]> = {
  start: [{ id: "start", title: "Husets egne tal" }],
  bus: [
    { id: "bus-connect", title: "Sæt HCP 4 til" },
    { id: "bus-wait", title: "Vent på HCP 4" },
    { id: "bus-press", title: "Vælg trin 3 og hent" },
    { id: "bus-save", title: "Gem tallene" },
    { id: "bus-disconnect", title: "Tag HCP 4 af igen" },
    { id: "bus-check", title: "Tjek at Pi'en styrer" },
  ],
  manual: [
    { id: "manual-enter", title: "Aflæs drejeknapperne" },
    { id: "manual-done", title: "Færdig" },
  ],
  keep: [{ id: "keep", title: "Behold de nuværende tal" }],
};

/** Next/back inside a path; back from the first step returns to the start. */
export function stepAfter(path: GuidePath, index: number, delta: 1 | -1): { path: GuidePath; index: number } {
  const steps = GUIDE_STEPS[path];
  const next = index + delta;
  if (next < 0) return { path: "start", index: 0 };
  return { path, index: Math.min(steps.length - 1, next) };
}

export function sourceLabel(source: string | null): string {
  if (source === "hcp4_bus") return "hentet fra HCP 4";
  if (source === "manual") return "skrevet ind i hånden";
  if (source === "confirmed_current") return "de nuværende tal beholdt";
  return "mangler";
}

export type StepPair = { level: number; supply: number; extract: number };

/**
 * Six steps from the four-step commissioning, as the gateway builds them (fan_steps.six_from_commissioning):
 * [L1, L2, (L2+L3)/2, L3, (L3+L4)/2, L4] per fan, halves rounded up, supply never above extract.
 * Nominal step 3 becomes step 4.
 */
export function sixFromCommissioning(supply: number, extract: number, offset: number, maxSupply?: number, maxExtract?: number): StepPair[] {
  const four = ladder(supply, extract, offset, maxSupply, maxExtract);
  const column = (side: "supply" | "extract") => {
    const [l1, l2, l3, l4] = four.map(step => step[side]);
    return [l1, l2, Math.floor((l2 + l3 + 1) / 2), l3, Math.floor((l3 + l4 + 1) / 2), l4];
  };
  const s = column("supply");
  const e = column("extract");
  return e.map((ext, i) => ({ level: i + 1, extract: ext, supply: Math.min(s[i], ext) }));
}

/** Stored six-step table from the state, or null. */
export function storedSix(controller: Dict): StepPair[] | null {
  const raw = controller.six_step_profiles as Record<string, Dict> | undefined;
  if (!raw || typeof raw !== "object") return null;
  const rows: StepPair[] = [];
  for (let level = 1; level <= 6; level++) {
    const entry = raw[String(level)];
    const supply = int(entry?.supply);
    const extract = int(entry?.extract);
    if (supply === null || extract === null) return null;
    rows.push({ level, supply, extract });
  }
  return rows;
}

export function sameSteps(a: StepPair[] | null, b: StepPair[] | null): boolean {
  return Boolean(a && b && a.length === b.length && a.every((row, i) => row.supply === b[i].supply && row.extract === b[i].extract));
}
