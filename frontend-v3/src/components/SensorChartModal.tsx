import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  Activity,
  Droplets,
  Fan,
  Flame,
  Gauge,
  RefreshCw,
  Snowflake,
  Thermometer,
  Wind,
  X,
} from "lucide-react";
import { fetchJson } from "../api";
import { fmt, fmtValve, num, valveInfo, type Dict, type SensorChartKey } from "../types";
import { hardwareProfile } from "../hardware";

type HistoryRange = "6h" | "24h" | "7d" | "30d";
type Sample = Record<string, number | null>;

interface HistoryResponse {
  range?: string;
  samples?: Record<string, unknown>[];
}

interface SeriesSpec {
  id: string;
  key: string;
  fallbackKey?: string;
  fallbackKeys?: string[];
  label: string;
  unit: string;
  decimals: number;
  color: string;
  dashed?: boolean;
  axis?: "left" | "right";
}

interface ReferenceLineSpec {
  value: number;
  label: string;
  unit: string;
  decimals: number;
  color: string;
}

interface SensorModalConfig {
  title: string;
  note: string;
  icon: ReactNode;
  liveValue: number | null;
  primary: SeriesSpec;
  comparisons: SeriesSpec[];
  referenceLine?: ReferenceLineSpec;
  showAfterheatLevel?: boolean;
  rightUnit?: string;
  leftMinSpan?: number;
}

const RANGES: { id: HistoryRange; label: string }[] = [
  { id: "6h", label: "6 timer" },
  { id: "24h", label: "24 timer" },
  { id: "7d", label: "7 døgn" },
  { id: "30d", label: "30 døgn" },
];

const PLAUSIBLE_BOUNDS: Record<string, [number, number]> = {
  outdoor_temp: [-40, 45],
  supply_temp: [-10, 65],
  heating_coil_after_temperature: [-10, 65],
  supply_air_temperature: [-10, 65],
  afterheat_before_temperature: [-20, 60],
  heating_coil_frost_temperature: [-20, 95],
  extract_temp: [-10, 50],
  exhaust_temp: [-40, 45],
  flow_temperature: [-10, 95],
  return_temperature: [-10, 95],
  afterheat_target: [5, 45],
  afterheat_level: [0, 10],
  afterheat_valve_percent: [0, 100],
  max_room_co2: [250, 5000],
  co2: [250, 5000],
  indoor_rh_average: [0, 100],
  humidity: [0, 100],
  fan_supply_percent: [0, 100],
  fan_extract_percent: [0, 100],
  heat_recovery_efficiency: [0, 100],
  house_pressure_pa: [-150, 150],
  house_pressure_temperature: [-30, 80],
};

function cleanSamples(raw: Record<string, unknown>[]): Sample[] {
  const cleaned: Sample[] = [];
  for (const row of raw) {
    const rawTs = num(row.ts) ?? num(row.timestamp);
    if (rawTs === null) continue;
    const ts = rawTs > 1e12 ? rawTs / 1000 : rawTs;
    const item: Sample = { ts };
    for (const [k, v] of Object.entries(row)) {
      if (k === "ts" || k === "timestamp") continue;
      const val = num(v);
      if (val === null) {
        item[k] = null;
        continue;
      }
      const bounds = PLAUSIBLE_BOUNDS[k];
      item[k] = bounds && (val < bounds[0] || val > bounds[1]) ? null : val;
    }
    const flow = item.flow_temperature ?? null;
    const ret = item.return_temperature ?? null;
    item.water_delta = flow !== null && ret !== null ? flow - ret : null;
    cleaned.push(item);
  }
  cleaned.sort((a, b) => (a.ts ?? 0) - (b.ts ?? 0));
  if (cleaned.length <= 520) return cleaned;
  const stride = Math.ceil(cleaned.length / 520);
  const reduced: Sample[] = [];
  for (let i = 0; i < cleaned.length; i += stride) {
    reduced.push(cleaned[i]);
  }
  const last = cleaned[cleaned.length - 1];
  if (reduced[reduced.length - 1] !== last) reduced.push(last);
  return reduced;
}

function readSeriesValue(sample: Sample, s: SeriesSpec): number | null {
  const primary = sample[s.key];
  if (typeof primary === "number" && Number.isFinite(primary)) return primary;
  const fallbacks = s.fallbackKeys ?? (s.fallbackKey ? [s.fallbackKey] : []);
  for (const key of fallbacks) {
    const fb = sample[key];
    if (typeof fb === "number" && Number.isFinite(fb)) return fb;
  }
  return null;
}

function formatAxisLabel(tsSec: number, range: HistoryRange): string {
  const d = new Date(tsSec * 1000);
  if (range === "6h" || range === "24h") {
    return d.toLocaleTimeString("da-DK", { hour: "2-digit", minute: "2-digit" });
  }
  return d.toLocaleDateString("da-DK", { day: "numeric", month: "numeric" });
}

function formatHoverStamp(tsSec: number): string {
  return new Date(tsSec * 1000).toLocaleString("da-DK", {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatAxisTick(val: number, decimals: number): string {
  const digits = Math.abs(val) < 10 && decimals === 0 ? 0 : decimals;
  return val.toLocaleString("da-DK", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function computeDomain(
  values: number[],
  minSpan: number,
  clampRange?: [number, number],
): [number, number] {
  if (values.length === 0) return clampRange ?? [0, 10];
  let lo = Math.min(...values);
  let hi = Math.max(...values);
  if (hi - lo < minSpan) {
    const mid = (hi + lo) / 2;
    lo = mid - minSpan / 2;
    hi = mid + minSpan / 2;
  }
  const pad = (hi - lo) * 0.1;
  lo -= pad;
  hi += pad;
  if (clampRange) {
    lo = Math.max(clampRange[0], lo);
    hi = Math.min(clampRange[1], hi);
    if (hi - lo < 1) {
      lo = clampRange[0];
      hi = clampRange[1];
    }
  }
  return [lo, hi];
}

function buildLinePath(points: { x: number; y: number }[]): string {
  if (points.length === 0) return "";
  let d = `M ${points[0].x.toFixed(1)} ${points[0].y.toFixed(1)}`;
  for (let i = 1; i < points.length; i += 1) {
    d += ` L ${points[i].x.toFixed(1)} ${points[i].y.toFixed(1)}`;
  }
  return d;
}

function getSensorConfig(
  key: Exclude<SensorChartKey, null>,
  unit: Dict,
  controller: Dict,
): SensorModalConfig {
  switch (key) {
    case "outdoor":
      return {
        title: "Udeluft · T1",
        note: "Udetemperatur målt ved indsugningen før varmeveksleren.",
        icon: <Wind size={18} style={{ color: "var(--accent-blue)" }} />,
        liveValue: num(controller.outdoor_temperature) ?? num(unit.outdoor_temp),
        primary: {
          id: "outdoor_temp",
          key: "outdoor_temp",
          label: "Udeluft T1",
          unit: "°C",
          decimals: 1,
          color: "var(--accent-blue)",
        },
        comparisons: [],
      };

    case "beforeHeater":
      return {
        title: "Før varmeflade · T2 (1-Wire)",
        note: "Lufttemperatur efter varmeveksleren, lige før vandvarmefladen (HAC 1).",
        icon: <Thermometer size={18} style={{ color: "var(--accent-teal)" }} />,
        liveValue:
          num(controller.corrected_t2_temperature) ??
          num(controller.actual_supply_before_heater_temperature),
        primary: {
          id: "afterheat_before_temperature",
          key: "afterheat_before_temperature",
          label: "Før flade T2",
          unit: "°C",
          decimals: 1,
          color: "var(--accent-teal)",
        },
        comparisons: [
          {
            id: "supply_air_temperature",
            key: "supply_air_temperature",
            fallbackKey: "heating_coil_after_temperature",
            label: "Efter flade",
            unit: "°C",
            decimals: 1,
            color: "var(--accent-amber)",
            dashed: true,
          },
        ],
      };

    case "afterHeater": {
      const hw = hardwareProfile(controller);
      if (!hw.afterheat) {
        return {
          title: "Indblæsning · luft til boligen",
          note: "Temperaturen på luften, der blæses ind i boligen efter varmeveksleren.",
          icon: <Thermometer size={18} style={{ color: "var(--accent-teal)" }} />,
          liveValue:
            num(controller.actual_supply_air_temperature) ??
            num(unit.heating_coil_after_temperature) ??
            num(unit.supply_temp),
          primary: {
            id: "supply_air_temperature",
            key: "supply_air_temperature",
            fallbackKeys: ["heating_coil_after_temperature", "supply_temp"],
            label: "Indblæsning",
            unit: "°C",
            decimals: 1,
            color: "var(--accent-teal)",
          },
          comparisons: [
            {
              id: "outdoor_temp",
              key: "outdoor_temp",
              label: "Udeluft T1",
              unit: "°C",
              decimals: 1,
              color: "var(--accent-blue)",
              dashed: true,
            },
          ],
        };
      }
      const valve = valveInfo(controller);
      return {
        title: "Indblæsning · luft efter eftervarme",
        note:
          valve.controller !== "hac1"
            ? "Endelig indblæsningstemperatur til boligen sammenholdt med mål og 0–10 V Shelly-ventilens åbning."
            : hw.hac1
              ? "Endelig indblæsningstemperatur til boligen sammenholdt med mål og HAC 1 ventiltrin (0–10)."
              : "Endelig indblæsningstemperatur til boligen sammenholdt med mål og ventilens åbning.",
        icon: <Flame size={18} style={{ color: "var(--accent-amber)" }} />,
        liveValue:
          num(controller.actual_supply_air_temperature) ??
          num(unit.heating_coil_after_temperature) ??
          num(unit.supply_temp),
        primary: {
          id: "supply_air_temperature",
          key: "supply_air_temperature",
          fallbackKeys: ["heating_coil_after_temperature", "supply_temp"],
          label: "Indblæsning",
          unit: "°C",
          decimals: 1,
          color: "var(--accent-amber)",
        },
        comparisons: [
          {
            id: "afterheat_target",
            key: "afterheat_target",
            label: "Mål",
            unit: "°C",
            decimals: 1,
            color: "var(--accent-blue)",
            dashed: true,
          },
          {
            id: "afterheat_before_temperature",
            key: "afterheat_before_temperature",
            label: "Før flade T2",
            unit: "°C",
            decimals: 1,
            color: "var(--accent-teal)",
          },
          ...(hw.hac1
            ? [
                {
                  id: "heating_coil_after_temperature",
                  key: "heating_coil_after_temperature",
                  label: "HAC1 (reserve)",
                  unit: "°C",
                  decimals: 1,
                  color: "var(--text-muted)",
                  dashed: true,
                },
              ]
            : []),
        ],
        showAfterheatLevel: hw.valve,
      };
    }

    case "frost": {
      const frostLimit = num(controller.frost_lock_coil_c) ?? 8;
      return {
        title: "Frostføler · vandside (HAC 1)",
        note: "Vandtemperatur ved eftervarmefladens frostføler. Falder den mod grænsen, aktiverer styringen frostsikring.",
        icon: <Snowflake size={18} style={{ color: "var(--accent-cyan)" }} />,
        liveValue:
          num(controller.actual_afterheat_frost_temperature) ??
          num(unit.heating_coil_frost_temperature),
        primary: {
          id: "heating_coil_frost_temperature",
          key: "heating_coil_frost_temperature",
          label: "Frostføler",
          unit: "°C",
          decimals: 1,
          color: "var(--accent-cyan)",
        },
        comparisons: [],
        referenceLine: {
          value: frostLimit,
          label: "Frostlås-grænse",
          unit: "°C",
          decimals: 1,
          color: "var(--accent-red)",
        },
      };
    }

    case "flowWater":
      return {
        title: "Vandkreds · Fremløb & Retur",
        note: "Fremløbstemperatur ind i eftervarmefladen sammenlignet med returvandet.",
        icon: <Flame size={18} style={{ color: "var(--accent-red)" }} />,
        liveValue: num(unit.flow_temperature),
        primary: {
          id: "flow_temperature",
          key: "flow_temperature",
          label: "Fremløb",
          unit: "°C",
          decimals: 1,
          color: "var(--accent-red)",
        },
        comparisons: [
          {
            id: "return_temperature",
            key: "return_temperature",
            label: "Retur",
            unit: "°C",
            decimals: 1,
            color: "var(--accent-blue)",
          },
        ],
      };

    case "returnWater":
      return {
        title: "Vandkreds · Retur & Fremløb",
        note: "Returtemperatur ud af eftervarmefladen sammenlignet med fremløbsvandet.",
        icon: <Thermometer size={18} style={{ color: "var(--accent-blue)" }} />,
        liveValue: num(unit.return_temperature),
        primary: {
          id: "return_temperature",
          key: "return_temperature",
          label: "Retur",
          unit: "°C",
          decimals: 1,
          color: "var(--accent-blue)",
        },
        comparisons: [
          {
            id: "flow_temperature",
            key: "flow_temperature",
            label: "Fremløb",
            unit: "°C",
            decimals: 1,
            color: "var(--accent-red)",
          },
        ],
      };

    case "waterDelta": {
      const flow = num(unit.flow_temperature);
      const ret = num(unit.return_temperature);
      return {
        title: "Vandkreds · Afkøling (ΔT)",
        note: "Temperaturfald mellem fremløb og retur viser, hvor meget varme vandkredsen afgiver til indblæsningen.",
        icon: <Activity size={18} style={{ color: "var(--accent-purple)" }} />,
        liveValue: flow !== null && ret !== null ? flow - ret : null,
        primary: {
          id: "water_delta",
          key: "water_delta",
          label: "Afkøling ΔT",
          unit: "K",
          decimals: 1,
          color: "var(--accent-purple)",
        },
        comparisons: [],
        leftMinSpan: 1.5,
      };
    }

    case "extract":
      return {
        title: "Udsugning · T3 fra bolig",
        note: "Varm luft suget ud fra boligens opholds- og vådrum ind i varmeveksleren.",
        icon: <Thermometer size={18} style={{ color: "var(--accent-teal)" }} />,
        liveValue: num(controller.extract_temperature) ?? num(unit.extract_temp),
        primary: {
          id: "extract_temp",
          key: "extract_temp",
          label: "Udsugning T3",
          unit: "°C",
          decimals: 1,
          color: "var(--accent-teal)",
        },
        comparisons: [],
      };

    case "exhaust":
      return {
        title: "Afkast · T4 ud",
        note: "Afkastluft blæst ud efter varmeveksleren. Under 0,5 °C stiger risikoen for tilisning i veksleren.",
        icon: <Snowflake size={18} style={{ color: "var(--accent-cyan)" }} />,
        liveValue: num(controller.exhaust_temperature) ?? num(unit.exhaust_temp),
        primary: {
          id: "exhaust_temp",
          key: "exhaust_temp",
          label: "Afkast T4",
          unit: "°C",
          decimals: 1,
          color: "var(--accent-cyan)",
        },
        comparisons: [
          {
            id: "outdoor_temp",
            key: "outdoor_temp",
            label: "Udeluft T1",
            unit: "°C",
            decimals: 1,
            color: "var(--accent-blue)",
            dashed: true,
          },
        ],
        referenceLine: {
          value: 0.5,
          label: "Is-risiko",
          unit: "°C",
          decimals: 1,
          color: "var(--accent-amber)",
        },
      };

    case "recovery":
      return {
        title: "Varmegenvinding · veksler",
        note: "Andelen af varmeenergi fra udsugningsluften, som veksleren genvinder til indblæsningen.",
        icon: <Activity size={18} style={{ color: "var(--accent-teal)" }} />,
        liveValue:
          num(controller.supply_recovery_percent) ?? num(unit.heat_recovery_efficiency),
        primary: {
          id: "heat_recovery_efficiency",
          key: "heat_recovery_efficiency",
          label: "Varmegenvinding",
          unit: "%",
          decimals: 0,
          color: "var(--accent-teal)",
        },
        comparisons: [],
        leftMinSpan: 10,
      };

    case "fans":
      return {
        title: "Blæsere · Indblæsning & Udsugning",
        note: "Aktuel blæserhastighed i procent for indblæsnings- og udsugningsblæser.",
        icon: <Fan size={18} style={{ color: "var(--accent-blue)" }} />,
        liveValue:
          num(controller.actual_fan_supply_percent) ?? num(unit.fan_supply_percent),
        primary: {
          id: "fan_supply_percent",
          key: "fan_supply_percent",
          label: "Indblæsning %",
          unit: "%",
          decimals: 0,
          color: "var(--accent-blue)",
        },
        comparisons: [
          {
            id: "fan_extract_percent",
            key: "fan_extract_percent",
            label: "Udsugning %",
            unit: "%",
            decimals: 0,
            color: "var(--accent-purple)",
          },
        ],
        leftMinSpan: 10,
      };

    case "indoor":
      return {
        title: "Indeklima · CO₂ & Fugt",
        note: "Højeste målte rum-CO₂ (venstre akse) og gennemsnitlig relativ luftfugtighed (højre akse).",
        icon: <Droplets size={18} style={{ color: "var(--accent-teal)" }} />,
        liveValue: num(controller.max_room_co2) ?? num(unit.co2),
        primary: {
          id: "max_room_co2",
          key: "max_room_co2",
          fallbackKey: "co2",
          label: "CO₂",
          unit: "ppm",
          decimals: 0,
          color: "var(--accent-teal)",
          axis: "left",
        },
        comparisons: [
          {
            id: "indoor_rh_average",
            key: "indoor_rh_average",
            fallbackKey: "humidity",
            label: "Fugt",
            unit: "%",
            decimals: 0,
            color: "var(--accent-cyan)",
            axis: "right",
          },
        ],
        rightUnit: "%",
        leftMinSpan: 100,
      };

    case "pressure":
      return {
        title: "Hustryk · Inde − Ude (Pa)",
        note: "Trykforskellen mellem inde i huset og loft/ude. Negativt tal er undertryk i huset (normal drift); positivt tal er overtryk (fx ved pejsefunktion).",
        icon: <Gauge size={18} style={{ color: "var(--accent-blue)" }} />,
        liveValue: num(controller.house_pressure_pa),
        primary: {
          id: "house_pressure_pa",
          key: "house_pressure_pa",
          label: "Hustryk",
          unit: "Pa",
          decimals: 1,
          color: "var(--accent-blue)",
          axis: "left",
        },
        comparisons: [
          {
            id: "fan_supply_percent",
            key: "fan_supply_percent",
            label: "Indblæsning %",
            unit: "%",
            decimals: 0,
            color: "var(--accent-teal)",
            dashed: true,
            axis: "right",
          },
          {
            id: "fan_extract_percent",
            key: "fan_extract_percent",
            label: "Udsugning %",
            unit: "%",
            decimals: 0,
            color: "var(--accent-purple)",
            dashed: true,
            axis: "right",
          },
        ],
        referenceLine: {
          value: 0,
          label: "Balance (0 Pa)",
          unit: "Pa",
          decimals: 0,
          color: "var(--text-muted)",
        },
        rightUnit: "%",
        leftMinSpan: 4,
      };
  }
}

export function SensorChartModal({
  sensorKey,
  unit,
  controller,
  onClose,
}: {
  sensorKey: SensorChartKey;
  unit: Dict;
  controller: Dict;
  onClose: () => void;
}) {
  const [range, setRange] = useState<HistoryRange>("24h");
  const [samples, setSamples] = useState<Sample[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);
  const [hoverIndex, setHoverIndex] = useState<number | null>(null);
  const [hiddenSeries, setHiddenSeries] = useState<Record<string, boolean>>({});
  const wrapRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (sensorKey === null) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [sensorKey, onClose]);

  useEffect(() => {
    setHoverIndex(null);
    setHiddenSeries({});
  }, [sensorKey]);

  useEffect(() => {
    if (sensorKey === null) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    setHoverIndex(null);
    fetchJson<HistoryResponse>(`/history.json?range=${encodeURIComponent(range)}`, 9000)
      .then(res => {
        if (cancelled) return;
        const raw = Array.isArray(res?.samples) ? res.samples : [];
        setSamples(cleanSamples(raw));
        setLoading(false);
      })
      .catch(err => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : "Kunne ikke hente historik");
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [sensorKey, range, reloadTick]);

  const cfg = useMemo(
    () => (sensorKey ? getSensorConfig(sensorKey, unit, controller) : null),
    [sensorKey, unit, controller],
  );

  const stats = useMemo(() => {
    if (!cfg) return { min: null, avg: null, max: null };
    const vals: number[] = [];
    for (const s of samples) {
      const v = readSeriesValue(s, cfg.primary);
      if (v !== null) vals.push(v);
    }
    if (vals.length === 0) return { min: null, avg: null, max: null };
    let lo = vals[0];
    let hi = vals[0];
    let sum = 0;
    for (const v of vals) {
      if (v < lo) lo = v;
      if (v > hi) hi = v;
      sum += v;
    }
    return {
      min: lo,
      avg: sum / vals.length,
      max: hi,
    };
  }, [cfg, samples]);

  const width = 740;
  const height = 260;
  const padLeft = 52;
  const padRight = cfg?.rightUnit ? 46 : 16;
  const padTop = 16;
  const padBottom = 26;
  const levelStripHeight = cfg?.showAfterheatLevel ? 34 : 0;
  const levelStripGap = cfg?.showAfterheatLevel ? 14 : 0;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom - levelStripHeight - levelStripGap;
  const levelTop = padTop + plotH + levelStripGap;

  const allSeries = useMemo(
    () => (cfg ? [cfg.primary, ...cfg.comparisons] : []),
    [cfg],
  );

  const visibleSeries = useMemo(
    () => allSeries.filter(s => !hiddenSeries[s.id]),
    [allSeries, hiddenSeries],
  );

  const chart = useMemo(() => {
    if (!cfg) {
      return {
        leftMin: 0,
        leftMax: 10,
        xForIdx: () => padLeft,
        yLeft: () => padTop,
        paths: [] as { spec: SeriesSpec; d: string; fillD: string; yFn: (v: number) => number }[],
        yTicksLeft: [] as number[],
        yTicksRight: [] as number[],
        xTicks: [] as { x: number; label: string }[],
        refY: null as number | null,
      };
    }

    const leftVals: number[] = [];
    const rightVals: number[] = [];
    for (const s of visibleSeries) {
      for (const sample of samples) {
        const v = readSeriesValue(sample, s);
        if (v === null) continue;
        if (s.axis === "right") rightVals.push(v);
        else leftVals.push(v);
      }
    }
    if (cfg.referenceLine && leftVals.length > 0) {
      leftVals.push(cfg.referenceLine.value);
    }

    const [lMin, lMax] = computeDomain(leftVals, cfg.leftMinSpan ?? 2);
    const [rMin, rMax] = computeDomain(rightVals, 12, [0, 100]);

    const n = samples.length;
    const xAt = (idx: number) =>
      n <= 1 ? padLeft + plotW / 2 : padLeft + (idx / (n - 1)) * plotW;
    const yLeft = (v: number) =>
      padTop + plotH - ((v - lMin) / Math.max(0.0001, lMax - lMin)) * plotH;
    const yRight = (v: number) =>
      padTop + plotH - ((v - rMin) / Math.max(0.0001, rMax - rMin)) * plotH;

    const computedPaths = visibleSeries.map((spec, idx) => {
      const yFn = spec.axis === "right" ? yRight : yLeft;
      const segments: { x: number; y: number }[][] = [];
      let current: { x: number; y: number }[] = [];
      samples.forEach((sample, sIdx) => {
        const v = readSeriesValue(sample, spec);
        if (v === null) {
          if (current.length > 0) {
            segments.push(current);
            current = [];
          }
          return;
        }
        current.push({ x: xAt(sIdx), y: yFn(v) });
      });
      if (current.length > 0) segments.push(current);

      const d = segments.map(seg => buildLinePath(seg)).join(" ");
      let fillD = "";
      if (idx === 0 && spec.id === cfg.primary.id && segments.length > 0) {
        const base = padTop + plotH;
        fillD = segments
          .filter(seg => seg.length >= 2)
          .map(
            seg =>
              `${buildLinePath(seg)} L ${seg[seg.length - 1].x.toFixed(1)} ${base} L ${seg[0].x.toFixed(1)} ${base} Z`,
          )
          .join(" ");
      }
      return { spec, d, fillD, yFn };
    });

    const tickSteps = 4;
    const yTicksLeft = Array.from(
      { length: tickSteps + 1 },
      (_, i) => lMin + ((lMax - lMin) * i) / tickSteps,
    );
    const yTicksRight = cfg.rightUnit
      ? Array.from(
          { length: tickSteps + 1 },
          (_, i) => rMin + ((rMax - rMin) * i) / tickSteps,
        )
      : [];

    const xTickIndices =
      n > 1
        ? [
            0,
            Math.floor((n - 1) * 0.25),
            Math.floor((n - 1) * 0.5),
            Math.floor((n - 1) * 0.75),
            n - 1,
          ]
        : n === 1
          ? [0]
          : [];
    const xTicks = Array.from(new Set(xTickIndices)).map(idx => ({
      x: xAt(idx),
      label: samples[idx]?.ts ? formatAxisLabel(samples[idx].ts as number, range) : "",
    }));

    const refY = cfg.referenceLine ? yLeft(cfg.referenceLine.value) : null;

    return {
      leftMin: lMin,
      leftMax: lMax,
      xForIdx: xAt,
      yLeft,
      paths: computedPaths,
      yTicksLeft,
      yTicksRight,
      xTicks,
      refY,
    };
  }, [cfg, samples, visibleSeries, range, padLeft, padTop, plotW, plotH]);

  if (sensorKey === null || !cfg) return null;

  const gradId = `sensor-modal-grad-${sensorKey}`;
  const toggleSeries = (id: string) => {
    setHiddenSeries(prev => ({ ...prev, [id]: !prev[id] }));
  };

  const handlePointerMove = (clientX: number) => {
    if (samples.length === 0 || !wrapRef.current) return;
    const rect = wrapRef.current.getBoundingClientRect();
    const relX = ((clientX - rect.left) / Math.max(1, rect.width)) * width;
    const ratio = (relX - padLeft) / Math.max(1, plotW);
    const clamped = Math.max(0, Math.min(1, ratio));
    const idx = Math.round(clamped * (samples.length - 1));
    setHoverIndex(idx);
  };

  const activeSample =
    hoverIndex !== null && samples[hoverIndex]
      ? samples[hoverIndex]
      : samples[samples.length - 1] ?? null;
  const crossX = hoverIndex !== null && samples[hoverIndex] ? chart.xForIdx(hoverIndex) : null;
  const crossPercent = crossX !== null ? (crossX / width) * 100 : 50;
  const showTooltip = hoverIndex !== null && activeSample !== null && crossX !== null;
  const afterheatValveVal = activeSample
    ? num(activeSample.afterheat_valve_percent) ??
      (num(activeSample.afterheat_level) !== null ? (num(activeSample.afterheat_level) as number) * 10 : null)
    : null;
  const barStepWidth = samples.length > 1 ? Math.max(1.6, plotW / samples.length) : 8;

  return (
    <div
      className="chart-modal-backdrop"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-labelledby="sensor-chart-modal-title"
    >
      <div className="chart-modal-panel" onClick={e => e.stopPropagation()}>
        {/* Header */}
        <div
          style={{
            display: "flex",
            alignItems: "flex-start",
            justifyContent: "space-between",
            gap: 12,
          }}
        >
          <div style={{ minWidth: 0 }}>
            <h2
              id="sensor-chart-modal-title"
              style={{
                margin: 0,
                display: "flex",
                alignItems: "center",
                gap: 9,
                fontSize: "1.12rem",
                fontWeight: 670,
                letterSpacing: "-0.02em",
              }}
            >
              {cfg.icon}
              <span>{cfg.title}</span>
            </h2>
            <p
              style={{
                margin: "4px 0 0",
                fontSize: "0.82rem",
                color: "var(--text-secondary)",
                lineHeight: 1.4,
              }}
            >
              {cfg.note}
            </p>
          </div>
          <button
            type="button"
            className="btn-ghost"
            onClick={onClose}
            aria-label="Luk graf"
            style={{ padding: 7, borderRadius: 10, flexShrink: 0 }}
          >
            <X size={19} />
          </button>
        </div>

        {/* 4 Summary Stat Cards */}
        <div className="chart-stat-grid">
          <div className="chart-stat-box">
            <span>Lige nu</span>
            <strong className="tabular" style={{ color: cfg.primary.color }}>
              {fmt(cfg.liveValue, cfg.primary.decimals, cfg.primary.unit)}
            </strong>
          </div>
          <div className="chart-stat-box">
            <span>Laveste</span>
            <strong className="tabular">
              {fmt(stats.min, cfg.primary.decimals, cfg.primary.unit)}
            </strong>
          </div>
          <div className="chart-stat-box">
            <span>Gennemsnit</span>
            <strong className="tabular">
              {fmt(stats.avg, cfg.primary.decimals, cfg.primary.unit)}
            </strong>
          </div>
          <div className="chart-stat-box">
            <span>Højeste</span>
            <strong className="tabular">
              {fmt(stats.max, cfg.primary.decimals, cfg.primary.unit)}
            </strong>
          </div>
        </div>

        {/* Range Switcher & Series Legend */}
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 10,
            flexWrap: "wrap",
          }}
        >
          <div
            className="theme-seg"
            style={{ gridTemplateColumns: `repeat(${RANGES.length}, auto)`, minWidth: 260 }}
            role="group"
            aria-label="Tidsperiode"
          >
            {RANGES.map(r => (
              <button
                key={r.id}
                type="button"
                className={range === r.id ? "active" : undefined}
                onClick={() => setRange(r.id)}
                style={{ padding: "6px 11px" }}
              >
                {r.label}
              </button>
            ))}
          </div>

          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
            {allSeries.map(s => {
              const isHidden = Boolean(hiddenSeries[s.id]);
              const val = activeSample ? readSeriesValue(activeSample, s) : null;
              return (
                <button
                  key={s.id}
                  type="button"
                  onClick={() => toggleSeries(s.id)}
                  title="Klik for at vise eller skjule kurve"
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: 6,
                    padding: "4px 10px",
                    borderRadius: 999,
                    border: "1px solid var(--border-subtle)",
                    background: isHidden ? "transparent" : "var(--bg-inset)",
                    color: isHidden ? "var(--text-muted)" : "var(--text-secondary)",
                    fontSize: "0.76rem",
                    cursor: "pointer",
                    opacity: isHidden ? 0.52 : 1,
                    textDecoration: isHidden ? "line-through" : "none",
                  }}
                >
                  <span
                    style={{
                      width: 11,
                      height: s.dashed ? 0 : 3,
                      borderTop: s.dashed ? `2px dashed ${s.color}` : undefined,
                      background: s.dashed ? undefined : s.color,
                      borderRadius: 2,
                      flexShrink: 0,
                    }}
                  />
                  <span>{s.label}</span>
                  <strong className="tabular" style={{ color: "var(--text-primary)", fontWeight: 630 }}>
                    {fmt(val, s.decimals, s.unit)}
                  </strong>
                </button>
              );
            })}
            {cfg.showAfterheatLevel && (
              <span
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 6,
                  padding: "4px 10px",
                  borderRadius: 999,
                  border: "1px solid var(--border-subtle)",
                  background: "var(--bg-inset)",
                  color: "var(--text-secondary)",
                  fontSize: "0.76rem",
                }}
              >
                <span
                  style={{
                    width: 8,
                    height: 8,
                    borderRadius: 2,
                    background: "var(--accent-orange)",
                    flexShrink: 0,
                  }}
                />
                <span>Ventil</span>
                <strong className="tabular" style={{ color: "var(--text-primary)", fontWeight: 630 }}>
                  {fmtValve(afterheatValveVal)}
                </strong>
              </span>
            )}
            {cfg.referenceLine && (
              <span
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 6,
                  padding: "4px 10px",
                  borderRadius: 999,
                  border: "1px solid var(--border-subtle)",
                  background: "var(--bg-inset)",
                  color: "var(--text-secondary)",
                  fontSize: "0.76rem",
                }}
              >
                <span
                  style={{
                    width: 11,
                    height: 0,
                    borderTop: `2px dashed ${cfg.referenceLine.color}`,
                    flexShrink: 0,
                  }}
                />
                <span>{cfg.referenceLine.label}</span>
                <strong className="tabular" style={{ color: "var(--text-primary)", fontWeight: 630 }}>
                  {fmt(cfg.referenceLine.value, cfg.referenceLine.decimals, cfg.referenceLine.unit)}
                </strong>
              </span>
            )}
          </div>
        </div>

        {/* Chart Area */}
        <div
          style={{
            background: "var(--bg-inset)",
            border: "1px solid var(--border-subtle)",
            borderRadius: "var(--radius-md)",
            padding: "12px 12px 10px",
            position: "relative",
          }}
        >
          {loading && samples.length === 0 ? (
            <div
              style={{
                height: 230,
                display: "grid",
                placeItems: "center",
                color: "var(--text-secondary)",
                fontSize: "0.86rem",
              }}
            >
              Henter målinger…
            </div>
          ) : error ? (
            <div
              style={{
                height: 230,
                display: "flex",
                flexDirection: "column",
                alignItems: "center",
                justifyContent: "center",
                gap: 10,
                color: "var(--accent-red)",
                fontSize: "0.86rem",
                textAlign: "center",
              }}
            >
              <span>Kunne ikke hente historik: {error}</span>
              <button
                type="button"
                className="btn-secondary"
                onClick={() => setReloadTick(t => t + 1)}
              >
                <RefreshCw size={14} />
                Prøv igen
              </button>
            </div>
          ) : samples.length === 0 ? (
            <div
              style={{
                height: 230,
                display: "grid",
                placeItems: "center",
                color: "var(--text-muted)",
                fontSize: "0.86rem",
              }}
            >
              Ingen målinger registreret i den valgte periode.
            </div>
          ) : (
            <div
              ref={wrapRef}
              onPointerMove={e => handlePointerMove(e.clientX)}
              onPointerDown={e => handlePointerMove(e.clientX)}
              onPointerLeave={() => setHoverIndex(null)}
              style={{
                position: "relative",
                width: "100%",
                touchAction: "pan-y",
                userSelect: "none",
                cursor: "crosshair",
              }}
            >
              <svg
                viewBox={`0 0 ${width} ${height}`}
                style={{ width: "100%", height: "auto", display: "block", overflow: "visible" }}
                role="img"
                aria-label={`Historisk graf for ${cfg.title}`}
              >
                <defs>
                  <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor={cfg.primary.color} stopOpacity={0.3} />
                    <stop offset="100%" stopColor={cfg.primary.color} stopOpacity={0.02} />
                  </linearGradient>
                </defs>

                {/* Horizontal Y gridlines + tick labels */}
                {chart.yTicksLeft.map((val, idx) => {
                  const y =
                    padTop +
                    plotH -
                    (idx / Math.max(1, chart.yTicksLeft.length - 1)) * plotH;
                  return (
                    <g key={idx}>
                      <line
                        x1={padLeft}
                        y1={y}
                        x2={padLeft + plotW}
                        y2={y}
                        stroke="var(--unit-grid-line)"
                        strokeDasharray="3 4"
                      />
                      <text
                        x={padLeft - 8}
                        y={y + 3.5}
                        textAnchor="end"
                        fill="var(--text-muted)"
                        fontSize="10.5"
                        style={{ fontVariantNumeric: "tabular-nums" }}
                      >
                        {formatAxisTick(val, cfg.primary.decimals)} {cfg.primary.unit}
                      </text>
                    </g>
                  );
                })}

                {chart.yTicksRight.map((val, idx) => {
                  const y =
                    padTop +
                    plotH -
                    (idx / Math.max(1, chart.yTicksRight.length - 1)) * plotH;
                  return (
                    <text
                      key={idx}
                      x={padLeft + plotW + 8}
                      y={y + 3.5}
                      textAnchor="start"
                      fill="var(--accent-cyan)"
                      fontSize="10.5"
                      style={{ fontVariantNumeric: "tabular-nums" }}
                    >
                      {Math.round(val)} {cfg.rightUnit}
                    </text>
                  );
                })}

                {/* Optional Reference Line */}
                {cfg.referenceLine && chart.refY !== null && (
                  <g>
                    <line
                      x1={padLeft}
                      y1={chart.refY}
                      x2={padLeft + plotW}
                      y2={chart.refY}
                      stroke={cfg.referenceLine.color}
                      strokeWidth={1.5}
                      strokeDasharray="6 4"
                      opacity={0.9}
                    />
                    <rect
                      x={padLeft + 6}
                      y={Math.max(padTop + 2, chart.refY - 17)}
                      width={cfg.referenceLine.label.length * 6.4 + 48}
                      height={15}
                      rx={4}
                      fill="var(--bg-surface-solid)"
                      opacity={0.9}
                    />
                    <text
                      x={padLeft + 10}
                      y={Math.max(padTop + 12.5, chart.refY - 6)}
                      fill={cfg.referenceLine.color}
                      fontSize="10"
                      fontWeight={620}
                    >
                      {cfg.referenceLine.label} (
                      {fmt(
                        cfg.referenceLine.value,
                        cfg.referenceLine.decimals,
                        cfg.referenceLine.unit,
                      )}
                      )
                    </text>
                  </g>
                )}

                {/* Soft area fill under primary curve */}
                {chart.paths.map(p =>
                  p.fillD ? (
                    <path key={`${p.spec.id}-fill`} d={p.fillD} fill={`url(#${gradId})`} />
                  ) : null,
                )}

                {/* Series lines */}
                {chart.paths.map(p =>
                  p.d ? (
                    <path
                      key={p.spec.id}
                      d={p.d}
                      fill="none"
                      stroke={p.spec.color}
                      strokeWidth={p.spec.id === cfg.primary.id ? 2.4 : 1.75}
                      strokeDasharray={p.spec.dashed ? "5 4" : undefined}
                      strokeLinejoin="round"
                      strokeLinecap="round"
                    />
                  ) : null,
                )}

                {/* Bottom HAC 1 afterheat_level bar/step strip (0..10) */}
                {cfg.showAfterheatLevel && (
                  <g>
                    <line
                      x1={padLeft}
                      y1={levelTop}
                      x2={padLeft + plotW}
                      y2={levelTop}
                      stroke="var(--border-subtle)"
                      strokeDasharray="2 3"
                    />
                    <line
                      x1={padLeft}
                      y1={levelTop + levelStripHeight}
                      x2={padLeft + plotW}
                      y2={levelTop + levelStripHeight}
                      stroke="var(--border-subtle)"
                    />
                    <text
                      x={padLeft - 8}
                      y={levelTop + levelStripHeight / 2 + 3.5}
                      textAnchor="end"
                      fill="var(--text-muted)"
                      fontSize="9.5"
                    >
                      Ventil 0–100 %
                    </text>
                    {samples.map((sample, idx) => {
                      const lvl = num(sample.afterheat_valve_percent) ?? (num(sample.afterheat_level) !== null ? (num(sample.afterheat_level) as number) * 10 : null);
                      if (lvl === null || lvl <= 0) return null;
                      const norm = Math.max(0, Math.min(1, lvl / 100));
                      const barH = Math.max(2, norm * (levelStripHeight - 2));
                      const x = chart.xForIdx(idx) - barStepWidth / 2;
                      const y = levelTop + levelStripHeight - barH;
                      const isHovered = hoverIndex === idx;
                      return (
                        <rect
                          key={idx}
                          x={Math.max(padLeft, x)}
                          y={y}
                          width={Math.min(barStepWidth, padLeft + plotW - Math.max(padLeft, x))}
                          height={barH}
                          rx={1}
                          fill="var(--accent-orange)"
                          opacity={isHovered ? 0.98 : 0.62}
                        />
                      );
                    })}
                  </g>
                )}

                {/* X-axis clock/date labels */}
                {chart.xTicks.map((t, idx) => (
                  <text
                    key={idx}
                    x={t.x}
                    y={height - 6}
                    textAnchor={
                      idx === 0
                        ? "start"
                        : idx === chart.xTicks.length - 1
                          ? "end"
                          : "middle"
                    }
                    fill="var(--text-muted)"
                    fontSize="10.5"
                    style={{ fontVariantNumeric: "tabular-nums" }}
                  >
                    {t.label}
                  </text>
                ))}

                {/* Crosshair + highlighted points */}
                {showTooltip && crossX !== null && activeSample && (
                  <g>
                    <line
                      x1={crossX}
                      y1={padTop}
                      x2={crossX}
                      y2={padTop + plotH + levelStripGap + levelStripHeight}
                      stroke="var(--text-secondary)"
                      strokeWidth={1}
                      strokeDasharray="3 3"
                    />
                    {chart.paths.map(p => {
                      const v = readSeriesValue(activeSample, p.spec);
                      if (v === null) return null;
                      return (
                        <circle
                          key={p.spec.id}
                          cx={crossX}
                          cy={p.yFn(v)}
                          r={p.spec.id === cfg.primary.id ? 4.5 : 3.5}
                          fill="var(--bg-surface-solid)"
                          stroke={p.spec.color}
                          strokeWidth={2.2}
                        />
                      );
                    })}
                  </g>
                )}
              </svg>

              {/* Floating Hover Tooltip */}
              {showTooltip && activeSample && (
                <div
                  style={{
                    position: "absolute",
                    top: 6,
                    left: crossPercent > 58 ? undefined : `calc(${crossPercent}% + 10px)`,
                    right: crossPercent > 58 ? `calc(${100 - crossPercent}% + 10px)` : undefined,
                    background: "var(--bg-surface-solid)",
                    border: "1px solid var(--border-strong)",
                    borderRadius: 10,
                    padding: "8px 10px",
                    boxShadow: "0 10px 28px rgba(0, 0, 0, 0.35)",
                    pointerEvents: "none",
                    zIndex: 5,
                    minWidth: 165,
                    fontSize: "0.76rem",
                  }}
                >
                  <div
                    style={{
                      color: "var(--text-muted)",
                      fontWeight: 600,
                      marginBottom: 5,
                      borderBottom: "1px solid var(--border-subtle)",
                      paddingBottom: 4,
                    }}
                  >
                    {activeSample.ts ? formatHoverStamp(activeSample.ts as number) : "—"}
                  </div>
                  <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                    {visibleSeries.map(s => {
                      const v = readSeriesValue(activeSample, s);
                      return (
                        <div
                          key={s.id}
                          style={{
                            display: "flex",
                            alignItems: "center",
                            justifyContent: "space-between",
                            gap: 10,
                          }}
                        >
                          <span style={{ display: "inline-flex", alignItems: "center", gap: 6, color: "var(--text-secondary)" }}>
                            <span
                              style={{
                                width: 8,
                                height: 8,
                                borderRadius: "50%",
                                background: s.color,
                                flexShrink: 0,
                              }}
                            />
                            {s.label}
                          </span>
                          <strong className="tabular" style={{ color: "var(--text-primary)" }}>
                            {fmt(v, s.decimals, s.unit)}
                          </strong>
                        </div>
                      );
                    })}
                    {cfg.showAfterheatLevel && (
                      <div
                        style={{
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "space-between",
                          gap: 10,
                        }}
                      >
                        <span style={{ display: "inline-flex", alignItems: "center", gap: 6, color: "var(--text-secondary)" }}>
                          <span
                            style={{
                              width: 8,
                              height: 8,
                              borderRadius: 2,
                              background: "var(--accent-orange)",
                              flexShrink: 0,
                            }}
                          />
                          Ventilåbning
                        </span>
                        <strong className="tabular" style={{ color: "var(--text-primary)" }}>
                          {fmtValve(afterheatValveVal)}
                        </strong>
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
