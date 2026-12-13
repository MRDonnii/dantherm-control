// Hvilke dele af anlægget findes? (HCH 5 med eller uden HAC 1, Shelly-ventil og 1-Wire-følere)
//
// Gatewayen sender flade felter i controller-tilstanden:
//   hw_afterheat        "yes" | "no" | "detecting"
//   hw_hac1             "yes" | "no" | "fault" | "detecting"
//   hw_water_sensors    "yes" | "no" | "fault"
//   hw_afterheat_valve  "shelly" | "hac1" | "no"
//   hw_*_text           korte danske tekster
//   afterheat_installed "auto" | "yes" | "no"   (installatørens valg)
//   hac1_ever_seen      boolean
//
// Et felt, der mangler (ældre gateway), betyder "vis alt". Der skjules kun på et
// klart "no". En HAC 1 med fejl ("fault") har svaret før og vises altid.

export type AfterheatInstalled = "auto" | "yes" | "no";

/** Valgene for installatørens indstilling afterheat_installed. */
export const AFTERHEAT_INSTALLED_CHOICES: { id: AfterheatInstalled; label: string }[] = [
  { id: "auto", label: "Find selv (anbefalet)" },
  { id: "yes", label: "Ja, der er eftervarme (HAC 1)" },
  { id: "no", label: "Nej, ingen eftervarme" },
];

export interface HardwareProfile {
  /** Eftervarme findes (eller vi ved det ikke endnu). */
  afterheat: boolean;
  /** HAC 1-målinger (T2AH, frostføler, HAC 1-ventil, T5 via HAC 1) vises. */
  hac1: boolean;
  /** 1-Wire-følere på vandsiden (t2, efter flade, fremløb, retur) vises. */
  waterSensors: boolean;
  /** Ventilmåler og ventilstatus vises. */
  valve: boolean;
  /** HAC 1 har svaret før, men svarer ikke nu. */
  hac1Fault: boolean;
  /** Gatewayen leder stadig efter udstyret. */
  detecting: boolean;
  /** Gatewayen sender udstyrsfelterne (ny gateway). */
  known: boolean;
  afterheatInstalled: AfterheatInstalled;
  hac1EverSeen: boolean;
  texts: {
    summary: string;
    hac1: string;
    afterheat: string;
    waterSensors: string;
    valve: string;
  };
}

type Dict = Record<string, unknown>;

const s = (v: unknown): string => (typeof v === "string" ? v.trim() : "");

export function hardwareProfile(controller: Dict | null | undefined): HardwareProfile {
  const c = controller ?? {};
  const hwAfterheat = s(c.hw_afterheat);
  const hwHac1 = s(c.hw_hac1);
  const hwWater = s(c.hw_water_sensors);
  const hwValve = s(c.hw_afterheat_valve);
  const afterheat = hwAfterheat !== "no";
  const setting = s(c.afterheat_installed);
  return {
    afterheat,
    hac1: afterheat && hwHac1 !== "no",
    waterSensors: afterheat && hwWater !== "no",
    valve: afterheat && hwValve !== "no",
    hac1Fault: hwHac1 === "fault",
    detecting: hwAfterheat === "detecting" || hwHac1 === "detecting",
    known: hwAfterheat !== "" || hwHac1 !== "",
    afterheatInstalled: setting === "yes" || setting === "no" ? setting : "auto",
    hac1EverSeen: c.hac1_ever_seen === true,
    texts: {
      summary: s(c.hw_profile_text),
      hac1: s(c.hw_hac1_text),
      afterheat: s(c.hw_afterheat_text),
      waterSensors: s(c.hw_water_sensors_text),
      valve: s(c.hw_afterheat_valve_text),
    },
  };
}

export type AfterheatDriverMode = "shelly" | "starting" | "takeover" | "hac1";

/** Hvilken styring der faktisk driver eftervarmeventilen lige nu (til overskrifter og tegning). */
export function afterheatDriverMode(valve: { controller?: string; takeover?: unknown } | null | undefined): AfterheatDriverMode {
  if (!valve) return "hac1";
  if (valve.controller === "shelly") return "shelly";
  if (valve.controller === "starting") return "starting";
  if (valve.takeover) return "takeover";
  return "hac1";
}

/** Navnet under logoet. */
export function studioSubtitle(hw: HardwareProfile, driver?: AfterheatDriverMode): string {
  if (hw.afterheat && (driver === "shelly" || driver === "starting")) return "HCH 5 · 0–10 V Shelly";
  if (hw.afterheat && driver === "takeover") return "HCH 5 · HAC 1 (reserve)";
  return hw.hac1 ? "HCH 5 · HAC 1 Studio" : "HCH 5 Studio";
}

/** Undertitel på anlægsbilledet på forsiden. */
export function plantSubtitle(hw: HardwareProfile, driver?: AfterheatDriverMode): string {
  const parts = ["HCH 5 MK1", "bypass"];
  if (hw.afterheat) {
    if (driver === "shelly" || driver === "starting") parts.push("0–10 V Shelly-varmeflade");
    else if (driver === "takeover") parts.push("HAC 1 (reserve)");
    else parts.push(hw.hac1 ? "HAC 1 varmeflade" : "varmeflade");
  }
  if (hw.waterSensors) parts.push("1-Wire vandkreds");
  const last = parts.pop();
  return `Live-snit af ${parts.join(", ")} og ${last}`;
}

/** Titel på det fjerde nøgletal på forsiden. */
export function afterheatKpiTitle(hw: HardwareProfile): string {
  return hw.afterheat ? "Eftervarme & Filter" : "Filter";
}

export type TechniqueTab = "afterheat" | "hardware" | "diagnostics";

/** Fanerne under Teknik & Styring, der giver mening for anlægget. */
export function techniqueTabs(hw: HardwareProfile): TechniqueTab[] {
  return hw.afterheat ? ["afterheat", "hardware", "diagnostics"] : ["hardware", "diagnostics"];
}

/** Fanen der vises: den ønskede, hvis den findes, ellers den første der findes. */
export function normalizeTechniqueTab(tab: string | undefined, hw: HardwareProfile): TechniqueTab {
  const tabs = techniqueTabs(hw);
  return tabs.find(t => t === tab) ?? tabs[0];
}
