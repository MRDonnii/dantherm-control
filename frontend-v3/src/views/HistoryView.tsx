import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Clock,
  Fan,
  Flame,
  Gauge,
  History,
  RefreshCw,
  SlidersHorizontal,
  Thermometer,
  Wind,
} from "lucide-react";
import { fetchJson } from "../api";
import { fmt, fmtInt, num, str, type Dict } from "../types";
import { hardwareProfile } from "../hardware";

type HistoryRange = "6h" | "24h" | "7d" | "30d";
type Sample = Record<string, number | null>;

interface HistoryResponse {
  range?: string;
  samples?: Record<string, unknown>[];
  recording?: { state?: string };
}

interface EventsResponse {
  events?: Record<string, unknown>[];
}

interface SeriesConfig {
  key: string;
  fallbackKey?: string;
  fallbackKeys?: string[];
  label: string;
  unit: string;
  color: string;
  dashed?: boolean;
  stepped?: boolean;
  fill?: boolean;
  axis?: "left" | "right";
  decimals?: number;
}

interface TimelineEntry {
  id: string;
  ts: number;
  kind: "decision" | "change" | "event";
  badge: string;
  tone: "blue" | "teal" | "amber" | "red" | "purple";
  title: string;
  reason: string;
  meta?: string;
}

const RANGES: { id: HistoryRange; label: string }[] = [
  { id: "6h", label: "6 timer" },
  { id: "24h", label: "24 timer" },
  { id: "7d", label: "7 døgn" },
  { id: "30d", label: "30 døgn" },
];

const PLAUSIBLE_BOUNDS: Record<string, [number, number]> = {
  outdoor_temp: [-40, 45],
  supply_temp: [-10, 60],
  heating_coil_after_temperature: [-10, 60],
  supply_air_temperature: [-10, 60],
  extract_temp: [-10, 50],
  exhaust_temp: [-40, 45],
  flow_temperature: [-10, 95],
  return_temperature: [-10, 95],
  afterheat_target: [5, 40],
  afterheat_setpoint: [5, 40],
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
    const ts = num(row.ts) ?? num(row.timestamp);
    if (ts === null) continue;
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
    if (item.afterheat_valve_percent == null && typeof item.afterheat_level === "number") {
      item.afterheat_valve_percent = item.afterheat_level * 10;
    }
    cleaned.push(item);
  }
  cleaned.sort((a, b) => (a.ts ?? 0) - (b.ts ?? 0));
  if (cleaned.length <= 650) return cleaned;
  // Downsample uniformly when long ranges return very dense points so SVG stays crisp and fast.
  const stride = Math.ceil(cleaned.length / 650);
  const reduced: Sample[] = [];
  for (let i = 0; i < cleaned.length; i += stride) {
    reduced.push(cleaned[i]);
  }
  const last = cleaned[cleaned.length - 1];
  if (reduced[reduced.length - 1] !== last) reduced.push(last);
  return reduced;
}

function readSeriesValue(sample: Sample, s: SeriesConfig): number | null {
  const primary = sample[s.key];
  if (typeof primary === "number" && Number.isFinite(primary)) return primary;
  const fallbacks = s.fallbackKeys ?? (s.fallbackKey ? [s.fallbackKey] : []);
  for (const key of fallbacks) {
    const fb = sample[key];
    if (typeof fb === "number" && Number.isFinite(fb)) return fb;
  }
  return null;
}

function formatAxisTime(ts: number, range: HistoryRange): string {
  const d = new Date(ts * 1000);
  if (range === "6h" || range === "24h") {
    return d.toLocaleTimeString("da-DK", { hour: "2-digit", minute: "2-digit" });
  }
  return d.toLocaleDateString("da-DK", { day: "numeric", month: "numeric" });
}

function formatHoverTime(ts: number): string {
  return new Date(ts * 1000).toLocaleString("da-DK", {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatTimelineStamp(ts: number): string {
  const d = new Date(ts * 1000);
  const today = new Date();
  const time = d.toLocaleTimeString("da-DK", { hour: "2-digit", minute: "2-digit" });
  if (d.toDateString() === today.toDateString()) return time;
  return `${d.toLocaleDateString("da-DK", { day: "numeric", month: "short" })} ${time}`;
}

function formatDurationDa(seconds: number | null): string {
  if (seconds === null || seconds < 0) return "";
  const mins = Math.round(seconds / 60);
  if (mins < 1) return "under 1 min";
  if (mins < 60) return `${mins} min`;
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  if (h < 48) return m > 0 ? `${h} t ${m} min` : `${h} t`;
  return `${Math.round(h / 24)} døgn`;
}

const SOURCE_LABELS: Record<string, string> = {
  local_auto: "Anlægsautomatik",
  local_fallback: "Anlægsautomatik (HA mangler)",
  ha_smart: "Rumautomatik",
  manual: "Manuel drift",
  night: "Natsænkning",
  night_air_quality: "Nat · luftkvalitet",
  vacation: "Ferietilstand",
  quick_boost: "Kort boost",
  free_cooling: "Frikøling",
  dry_protection: "Fugtbeskyttelse",
  dry_release: "Fugtfrigivelse",
  schedule: "Ugeplan",
};

const SETTING_LABELS: Record<string, string> = {
  afterheat_setpoint: "Eftervarme setpunkt",
  afterheat_enabled: "Eftervarme",
  afterheat_control_mode: "Eftervarmestyring",
  mode: "Driftstilstand",
  manual_level: "Manuelt trin",
  local_normal_level: "Normaltrin",
  bypass: "Bypass",
  standby_minutes: "Standby",
  bonfire_minutes: "Bål i haven",
  fireplace_minutes: "Pejsefunktion",
  schedule_enabled: "Ugeplan",
  schedule_periods: "Ugeplanens perioder",
  night_enabled: "Natsænkning",
  night_start: "Nat start",
  night_end: "Nat slut",
  night_level: "Nattrin",
  vacation_enabled: "Ferietilstand",
  vacation_level: "Ferietrin",
  vacation_from: "Ferie fra",
  vacation_until: "Ferie til",
};

function translateReason(raw: string): string {
  const place = (room: string) =>
    room.trim() === "HCH5 / lokale sensorer" ? "ved anlæggets føler" : `i ${room.trim()}`;
  let text = raw
    .replace(/RH rise (.+?) \+([\d.]+)%\/(\d+)m(?: \(\w+\))?/g, (_, room, rise, min) =>
      `Fugten steg ${String(rise).replace(".", ",")} % på ${min} min ${place(room)}`,
    )
    .replace(/(?:Badeværelse )?RH (.+?) ([\d.]+)% \/ ([\d.]+)%(?: \(\w+\))?/g, (_, room, val, lim) =>
      `Fugt ${String(val).replace(".", ",")} % ${place(room)} (grænse ${lim} %)`,
    )
    .replace(/CO2 (.+?) (\d+)(?: \(\w+\))?(?=;|$)/g, (_, room, val) => `CO₂ ${val} ppm ${place(room)}`)
    .replace(/PM2\.5 (.+?) ([\d.]+) µg\/m³(?: \(\w+\))?(?=;|$)/g, (_, room, val) =>
      `Partikler ${String(val).replace(".", ",")} µg/m³ ${place(room)}`,
    )
    .replace(/Downshift delay/g, "venter før nedgang")
    .replace(/Upshift delay/g, "venter før optrapning")
    .replace(/Boost hold/g, "holder boost")
    .replace(/Hysteresis/g, "afventer stabilisering")
    .replace(/RH\/CO2 normal/g, "fugt og CO₂ er normal")
    .replace(/HA offline/g, "Home Assistant offline")
    .replace(/\(auto\)|\(low\)|\(normal\)|\(high\)|\(critical\)/g, "")
    .replace(/\s+;/g, ";")
    .replace(/\s{2,}/g, " ")
    .trim();
  return text || "Automatisk vurdering af luftkvalitet og temperatur";
}

function formatChangeSource(source: string): string {
  if (source === "home_assistant") return "Home Assistant";
  if (source.startsWith("webui:")) return `WebUI (${source.slice(6)})`;
  if (source.startsWith("apikey:")) return `API (${source.slice(7)})`;
  return source || "System";
}

function formatChangeValue(key: string, val: unknown): string {
  if (val === null || val === undefined || val === "") return "—";
  if (val === true) return "til";
  if (val === false) return "fra";
  if ((key === "vacation_from" || key === "vacation_until") && Number.isFinite(Number(val))) {
    return new Date(Number(val) * 1000).toLocaleString("da-DK", {
      day: "2-digit",
      month: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  }
  if (typeof val === "object") return "opdateret";
  return String(val);
}

function computeDomain(
  values: number[],
  fixed?: [number, number],
  minSpan = 2,
): [number, number] {
  if (fixed) return fixed;
  if (values.length === 0) return [0, 10];
  let lo = Math.min(...values);
  let hi = Math.max(...values);
  if (hi - lo < minSpan) {
    const mid = (hi + lo) / 2;
    lo = mid - minSpan / 2;
    hi = mid + minSpan / 2;
  }
  const pad = (hi - lo) * 0.1;
  return [lo - pad, hi + pad];
}

function buildLinePath(
  points: { x: number; y: number }[],
  stepped: boolean,
): string {
  if (points.length === 0) return "";
  let d = `M ${points[0].x.toFixed(1)} ${points[0].y.toFixed(1)}`;
  for (let i = 1; i < points.length; i += 1) {
    const p = points[i];
    if (stepped) {
      d += ` H ${p.x.toFixed(1)} V ${p.y.toFixed(1)}`;
    } else {
      d += ` L ${p.x.toFixed(1)} ${p.y.toFixed(1)}`;
    }
  }
  return d;
}

interface SyncChartPanelProps {
  id: string;
  title: string;
  subtitle: string;
  icon: React.ReactNode;
  samples: Sample[];
  range: HistoryRange;
  series: SeriesConfig[];
  leftUnit: string;
  rightUnit?: string;
  leftDomain?: [number, number];
  rightDomain?: [number, number];
  zeroLine?: boolean;
  hoverIndex: number | null;
  activeChart: string | null;
  onHover: (index: number | null, chartId: string | null) => void;
}

function SyncChartPanel({
  id,
  title,
  subtitle,
  icon,
  samples,
  range,
  series,
  leftUnit,
  rightUnit,
  leftDomain,
  rightDomain,
  zeroLine,
  hoverIndex,
  activeChart,
  onHover,
}: SyncChartPanelProps) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const [hidden, setHidden] = useState<Record<string, boolean>>({});

  const toggleSeries = (key: string) => {
    setHidden(prev => ({ ...prev, [key]: !prev[key] }));
  };

  const visibleSeries = series.filter(s => !hidden[s.key]);

  // Grafen tegnes i sin rigtige bredde, så tal og streger har samme størrelse på telefon og PC.
  const [measured, setMeasured] = useState<number | null>(null);
  const hasSamples = samples.length > 0;
  useEffect(() => {
    const el = wrapRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(entries => {
      const w = Math.round(entries[0]?.contentRect.width ?? 0);
      if (w > 0) setMeasured(prev => (prev !== null && Math.abs(prev - w) < 2 ? prev : w));
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [hasSamples]);
  const width = measured !== null ? Math.max(260, Math.min(1600, measured)) : 680;
  const height = width < 520 ? 200 : 230;
  const gradId = `hg-${id}`;
  const padLeft = 44;
  const padRight = rightUnit ? 42 : 14;
  const padTop = 14;
  const padBottom = 26;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;

  const { leftMin, leftMax, rightMin, rightMax, xForIdx, paths, yTicksLeft, yTicksRight, xTicks } = useMemo(() => {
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
    const [lMin, lMax] = computeDomain(leftVals, leftDomain, leftUnit === "ppm" ? 100 : 2);
    const [rMin, rMax] = computeDomain(rightVals, rightDomain, 10);

    const n = samples.length;
    const xAt = (idx: number) => (n <= 1 ? padLeft + plotW / 2 : padLeft + (idx / (n - 1)) * plotW);
    const yLeft = (v: number) => padTop + plotH - ((v - lMin) / Math.max(0.0001, lMax - lMin)) * plotH;
    const yRight = (v: number) => padTop + plotH - ((v - rMin) / Math.max(0.0001, rMax - rMin)) * plotH;

    const computedPaths = visibleSeries.map(s => {
      const yFn = s.axis === "right" ? yRight : yLeft;
      const segments: { x: number; y: number }[][] = [];
      let current: { x: number; y: number }[] = [];
      samples.forEach((sample, idx) => {
        const v = readSeriesValue(sample, s);
        if (v === null) {
          if (current.length > 0) {
            segments.push(current);
            current = [];
          }
          return;
        }
        current.push({ x: xAt(idx), y: yFn(v) });
      });
      if (current.length > 0) segments.push(current);

      const d = segments.map(seg => buildLinePath(seg, Boolean(s.stepped))).join(" ");
      let fillD = "";
      if (s.fill && segments.length > 0) {
        fillD = segments
          .filter(seg => seg.length >= 2)
          .map(seg => {
            const line = buildLinePath(seg, Boolean(s.stepped));
            const base = padTop + plotH;
            return `${line} L ${seg[seg.length - 1].x.toFixed(1)} ${base} L ${seg[0].x.toFixed(1)} ${base} Z`;
          })
          .join(" ");
      }
      return { series: s, d, fillD, yFn };
    });

    const tickSteps = 4;
    const lTicks = Array.from({ length: tickSteps + 1 }, (_, i) => lMin + ((lMax - lMin) * i) / tickSteps);
    const rTicks = rightUnit
      ? Array.from({ length: tickSteps + 1 }, (_, i) => rMin + ((rMax - rMin) * i) / tickSteps)
      : [];

    const xTickIndices = n > 1 ? [0, Math.floor((n - 1) * 0.25), Math.floor((n - 1) * 0.5), Math.floor((n - 1) * 0.75), n - 1] : [];
    const xTickList = Array.from(new Set(xTickIndices)).map(idx => ({
      x: xAt(idx),
      label: samples[idx]?.ts ? formatAxisTime(samples[idx].ts as number, range) : "",
    }));

    return {
      leftMin: lMin,
      leftMax: lMax,
      rightMin: rMin,
      rightMax: rMax,
      xForIdx: xAt,
      paths: computedPaths,
      yTicksLeft: lTicks,
      yTicksRight: rTicks,
      xTicks: xTickList,
    };
  }, [samples, visibleSeries, leftDomain, rightDomain, leftUnit, rightUnit, range, plotW, plotH]);

  const handlePointerMove = (clientX: number) => {
    if (samples.length === 0 || !wrapRef.current) return;
    const rect = wrapRef.current.getBoundingClientRect();
    const relX = ((clientX - rect.left) / Math.max(1, rect.width)) * width;
    const ratio = (relX - padLeft) / Math.max(1, plotW);
    const clamped = Math.max(0, Math.min(1, ratio));
    const idx = Math.round(clamped * (samples.length - 1));
    onHover(idx, id);
  };

  const activeSample = hoverIndex !== null && samples[hoverIndex] ? samples[hoverIndex] : samples[samples.length - 1];
  const crossX = hoverIndex !== null && samples[hoverIndex] ? xForIdx(hoverIndex) : null;
  const crossPercent = crossX !== null ? (crossX / width) * 100 : 50;
  const showTooltip = activeChart === id && hoverIndex !== null && activeSample && crossX !== null;

  // Keep lint happy on computed ranges used inside hooks
  void leftMin;
  void leftMax;
  void rightMin;
  void rightMax;

  return (
    <article className="s-card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div className="s-card-head" style={{ marginBottom: 0 }}>
        <div>
          <h3 style={{ display: "flex", alignItems: "center", gap: 8 }}>
            {icon}
            {title}
          </h3>
          <p>{subtitle}</p>
        </div>
      </div>

      {/* Interactive legend with dynamic hover values */}
      <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
        {series.map(s => {
          const isHidden = Boolean(hidden[s.key]);
          const val = activeSample ? readSeriesValue(activeSample, s) : null;
          const valStr = val === null ? "—" : fmt(val, s.decimals ?? 1, s.unit);
          return (
            <button
              key={s.key}
              type="button"
              onClick={() => toggleSeries(s.key)}
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 6,
                padding: "4px 10px",
                borderRadius: 999,
                border: "1px solid var(--border-subtle)",
                background: isHidden ? "transparent" : "var(--bg-inset)",
                color: isHidden ? "var(--text-muted)" : "var(--text-secondary)",
                fontSize: "0.75rem",
                cursor: "pointer",
                opacity: isHidden ? 0.55 : 1,
                textDecoration: isHidden ? "line-through" : "none",
              }}
              title="Klik for at vise/skjule kurve"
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
                {valStr}
              </strong>
            </button>
          );
        })}
      </div>

      {samples.length === 0 ? (
        <div
          style={{
            height: 185,
            display: "grid",
            placeItems: "center",
            background: "var(--bg-inset)",
            borderRadius: "var(--radius-md)",
            border: "1px dashed var(--border-subtle)",
            color: "var(--text-muted)",
            fontSize: "0.84rem",
          }}
        >
          Ingen historikdata for denne periode endnu
        </div>
      ) : (
        <div
          ref={wrapRef}
          onPointerMove={e => handlePointerMove(e.clientX)}
          onPointerLeave={() => onHover(null, null)}
          style={{ position: "relative", width: "100%", touchAction: "pan-y", userSelect: "none" }}
        >
          <svg
            viewBox={`0 0 ${width} ${height}`}
            style={{ width: "100%", height: "auto", display: "block", overflow: "visible" }}
            role="img"
            aria-label={title}
          >
            <defs>
              {paths.filter(p => p.fillD).map(({ series: s }) => (
                <linearGradient key={s.key} id={`${gradId}-${s.key}`} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor={s.color} stopOpacity={0.24} />
                  <stop offset="100%" stopColor={s.color} stopOpacity={0.02} />
                </linearGradient>
              ))}
            </defs>
            {/* Horizontal grid + left/right Y ticks */}
            {yTicksLeft.map((val, idx) => {
              const y = padTop + plotH - (idx / Math.max(1, yTicksLeft.length - 1)) * plotH;
              return (
                <g key={idx}>
                  <line
                    x1={padLeft}
                    y1={y}
                    x2={width - padRight}
                    y2={y}
                    stroke="var(--border-subtle)"
                    strokeWidth={1}
                  />
                  <text
                    x={padLeft - 6}
                    y={y + 3.5}
                    textAnchor="end"
                    fill="var(--text-muted)"
                    fontSize="10"
                    className="tabular"
                  >
                    {leftUnit === "ppm" ? Math.round(val) : val.toFixed(0)}
                  </text>
                  {rightUnit && yTicksRight[idx] !== undefined && (
                    <text
                      x={width - padRight + 6}
                      y={y + 3.5}
                      textAnchor="start"
                      fill="var(--text-muted)"
                      fontSize="10"
                      className="tabular"
                    >
                      {yTicksRight[idx].toFixed(0)}
                    </text>
                  )}
                </g>
              );
            })}

            {/* Axis unit hints */}
            <text x={padLeft - 6} y={10} textAnchor="end" fill="var(--text-muted)" fontSize="9.5">
              {leftUnit}
            </text>
            {rightUnit && (
              <text x={width - padRight + 6} y={10} textAnchor="start" fill="var(--text-muted)" fontSize="9.5">
                {rightUnit}
              </text>
            )}

            {/* Bottom time ticks */}
            {xTicks.map((t, i) => (
              <text
                key={i}
                x={t.x}
                y={height - 6}
                textAnchor={i === 0 ? "start" : i === xTicks.length - 1 ? "end" : "middle"}
                fill="var(--text-muted)"
                fontSize="10"
                className="tabular"
              >
                {t.label}
              </text>
            ))}

            {/* Optional 0-reference line (e.g. 0 Pa balance line) */}
            {zeroLine && leftMin < 0 && leftMax > 0 && (() => {
              const y0 = padTop + plotH - ((0 - leftMin) / Math.max(0.0001, leftMax - leftMin)) * plotH;
              return (
                <g>
                  <line
                    x1={padLeft}
                    y1={y0}
                    x2={width - padRight}
                    y2={y0}
                    stroke="var(--text-muted)"
                    strokeWidth={1.25}
                    strokeDasharray="4 4"
                    opacity={0.75}
                  />
                  <text x={padLeft + 4} y={y0 - 4} fill="var(--text-muted)" fontSize="9.5" fontWeight={600}>
                    0 {leftUnit} (balance)
                  </text>
                </g>
              );
            })()}

            {/* Series fills & lines */}
            {paths.map(({ series: s, d, fillD }) => (
              <g key={s.key}>
                {fillD && <path d={fillD} fill={`url(#${gradId}-${s.key})`} />}
                {d && (
                  <path
                    d={d}
                    className={s.dashed ? undefined : "chart-line"}
                    pathLength={s.dashed ? undefined : 1}
                    fill="none"
                    stroke={s.color}
                    strokeWidth={s.dashed ? 1.8 : 2.1}
                    strokeDasharray={s.dashed ? "6 4" : undefined}
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                )}
              </g>
            ))}

            {/* Synchronized crosshair & active dots */}
            {crossX !== null && activeSample && (
              <g>
                <line
                  x1={crossX}
                  y1={padTop}
                  x2={crossX}
                  y2={padTop + plotH}
                  stroke="var(--text-secondary)"
                  strokeWidth={1}
                  strokeDasharray="3 3"
                  opacity={0.75}
                />
                {paths.map(({ series: s, yFn }) => {
                  const val = readSeriesValue(activeSample, s);
                  if (val === null) return null;
                  return (
                    <circle
                      key={s.key}
                      cx={crossX}
                      cy={yFn(val)}
                      r={4}
                      fill={s.color}
                      stroke="var(--bg-surface-solid)"
                      strokeWidth={2}
                    />
                  );
                })}
              </g>
            )}
          </svg>

          {/* Floating tooltip on hovered chart */}
          {showTooltip && (
            <div
              style={{
                position: "absolute",
                top: 8,
                left: crossPercent > 58 ? undefined : `calc(${crossPercent}% + 10px)`,
                right: crossPercent > 58 ? `calc(${100 - crossPercent}% + 10px)` : undefined,
                background: "var(--bg-surface-solid)",
                border: "1px solid var(--border-strong)",
                borderRadius: 12,
                padding: "8px 11px",
                boxShadow: "var(--shadow-card)",
                pointerEvents: "none",
                zIndex: 20,
                minWidth: 168,
                maxWidth: 230,
                fontSize: "0.75rem",
              }}
            >
              <div style={{ fontWeight: 640, marginBottom: 5, color: "var(--text-primary)" }}>
                {formatHoverTime(activeSample.ts as number)}
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                {visibleSeries.map(s => {
                  const v = readSeriesValue(activeSample, s);
                  return (
                    <div
                      key={s.key}
                      style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}
                    >
                      <span style={{ display: "inline-flex", alignItems: "center", gap: 5, color: "var(--text-secondary)" }}>
                        <span style={{ width: 7, height: 7, borderRadius: "50%", background: s.color }} />
                        {s.label}
                      </span>
                      <strong className="tabular" style={{ color: "var(--text-primary)" }}>
                        {v === null ? "—" : fmt(v, s.decimals ?? 1, s.unit)}
                      </strong>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      )}
    </article>
  );
}

export function HistoryView({ controller }: { controller: Dict }) {
  const hw = hardwareProfile(controller);
  const [range, setRange] = useState<HistoryRange>("24h");
  const [samples, setSamples] = useState<Sample[]>([]);
  const [fullState, setFullState] = useState<Dict>({});
  const [events, setEvents] = useState<Record<string, unknown>[]>([]);
  const [recordingState, setRecordingState] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [hoverIndex, setHoverIndex] = useState<number | null>(null);
  const [activeChart, setActiveChart] = useState<string | null>(null);
  const [timelineFilter, setTimelineFilter] = useState<"all" | "decision" | "other">("all");
  const [showAllTimeline, setShowAllTimeline] = useState(false);

  const loadData = useCallback(async (selectedRange: HistoryRange) => {
    setLoading(true);
    setError(null);
    try {
      const [histRes, stateRes, eventsRes] = await Promise.all([
        fetchJson<HistoryResponse>(`/history.json?range=${selectedRange}`, 9000),
        fetchJson<Dict>("/api/controller/state", 8000).catch(() => null),
        fetchJson<EventsResponse>("/api/events?limit=80", 6000).catch(() => null),
      ]);
      setSamples(cleanSamples(Array.isArray(histRes?.samples) ? histRes.samples : []));
      setRecordingState(str(histRes?.recording?.state));
      if (stateRes && typeof stateRes === "object") setFullState(stateRes);
      if (eventsRes && Array.isArray(eventsRes.events)) setEvents(eventsRes.events);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kunne ikke hente historik");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData(range);
  }, [range, loadData]);

  const handleHover = useCallback((idx: number | null, chartId: string | null) => {
    setHoverIndex(idx);
    setActiveChart(chartId);
  }, []);

  const timeline = useMemo<TimelineEntry[]>(() => {
    const items: TimelineEntry[] = [];
    const decisionSource = Array.isArray(fullState.decision_log)
      ? fullState.decision_log
      : Array.isArray(controller.decision_log)
        ? controller.decision_log
        : [];
    const changeSource = Array.isArray(fullState.change_log)
      ? fullState.change_log
      : Array.isArray(controller.change_log)
        ? controller.change_log
        : [];

    // 1. Decision log transitions (sorted ascending first to compute deltas and duration)
    const entryTs = (e: Record<string, unknown>) => num(e.timestamp ?? e.ts ?? e.time ?? e.at);
    const rawDecisions: Record<string, unknown>[] = (decisionSource as Record<string, unknown>[])
      .filter(e => e && entryTs(e) !== null)
      .map(e => ({ ...e, timestamp: entryTs(e) }))
      .sort((a, b) => (num(a.timestamp) ?? 0) - (num(b.timestamp) ?? 0));

    let prev: Record<string, unknown> | null = null;
    const transitions: {
      ts: number;
      fromLevel: number | null;
      toLevel: number | null;
      source: string;
      master: string;
      fireplace: boolean;
      reason: string;
      room: string;
      lasted: number | null;
    }[] = [];

    for (const entry of rawDecisions) {
      const ts = num(entry.timestamp) as number;
      const lvl = num(entry.level);
      const src = str(entry.source);
      const master = str(entry.master);
      const fp = entry.fireplace === true;
      const same =
        prev !== null &&
        num(prev.level) === lvl &&
        str(prev.source) === src &&
        str(prev.master) === master &&
        (prev.fireplace === true) === fp;
      if (!same) {
        if (transitions.length > 0) {
          transitions[transitions.length - 1].lasted = ts - transitions[transitions.length - 1].ts;
        }
        transitions.push({
          ts,
          fromLevel: prev ? num(prev.level) : null,
          toLevel: lvl,
          source: src,
          master,
          fireplace: fp,
          reason: str(entry.reason),
          room: str(entry.controlling_room),
          lasted: null,
        });
      }
      prev = entry;
    }

    for (let i = 0; i < transitions.length; i += 1) {
      const t = transitions[i];
      const badge =
        t.fromLevel !== null && t.toLevel !== null && t.fromLevel !== t.toLevel
          ? `Trin ${t.fromLevel} → ${t.toLevel}`
          : t.toLevel !== null
            ? `Trin ${t.toLevel}`
            : "Afventer";
      const title = t.fireplace
        ? "Pejsefunktion"
        : t.master === "hcp4"
          ? "HCP4-panelet styrer"
          : SOURCE_LABELS[t.source] ?? (t.source || "Regulering");
      const tone: TimelineEntry["tone"] = t.fireplace || t.source === "quick_boost" || (t.toLevel ?? 0) >= 5
        ? "amber"
        : t.source === "night" || t.source === "vacation" || t.source === "dry_protection"
          ? "purple"
          : "teal";
      const reasonText = t.fireplace
        ? "Overtryk aktiveret og bypass lukket under fyring."
        : translateReason(t.reason);
      const metaParts: string[] = [];
      if (t.room) metaParts.push(`Styrende rum: ${t.room}`);
      metaParts.push(t.lasted === null ? "gælder stadig" : `holdt i ${formatDurationDa(t.lasted)}`);
      items.push({
        id: `dec-${t.ts}-${i}`,
        ts: t.ts,
        kind: "decision",
        badge,
        tone,
        title,
        reason: reasonText,
        meta: metaParts.join(" · "),
      });
    }

    // 2. Config change log
    for (let i = 0; i < changeSource.length; i += 1) {
      const ch = changeSource[i] as Record<string, unknown>;
      const ts = num(ch?.timestamp);
      if (ts === null) continue;
      const changesObj = (ch.changes && typeof ch.changes === "object" ? ch.changes : {}) as Record<string, unknown>;
      const parts: string[] = [];
      for (const [k, pair] of Object.entries(changesObj)) {
        const label = SETTING_LABELS[k] ?? k;
        if (Array.isArray(pair) && pair.length >= 2) {
          parts.push(`${label}: ${formatChangeValue(k, pair[0])} → ${formatChangeValue(k, pair[1])}`);
        } else {
          parts.push(`${label} opdateret`);
        }
      }
      items.push({
        id: `chg-${ts}-${i}`,
        ts,
        kind: "change",
        badge: "Indstilling",
        tone: "blue",
        title: `Ændring via ${formatChangeSource(str(ch.source))}`,
        reason: parts.join(" · ") || "Konfiguration opdateret",
      });
    }

    // 3. Gateway / alarm events
    for (let i = 0; i < events.length; i += 1) {
      const ev = events[i];
      const ts = num(ev?.time) ?? num(ev?.timestamp);
      if (ts === null) continue;
      const kind = str(ev.kind);
      const isAlarm = kind === "alarm_raised";
      const isCleared = kind === "alarm_cleared";
      const badge = isAlarm ? "Alarm" : isCleared ? "Afklaret" : "Hændelse";
      const tone: TimelineEntry["tone"] = isAlarm ? "red" : isCleared ? "teal" : "blue";
      const dur = num(ev.duration);
      items.push({
        id: `ev-${ts}-${i}`,
        ts,
        kind: "event",
        badge,
        tone,
        title: isAlarm ? "Alarm aktiveret" : isCleared ? "Alarm ophørt" : "Systemhændelse",
        reason: str(ev.text, kind),
        meta: dur !== null ? `varede ${formatDurationDa(dur)}` : undefined,
      });
    }

    return items.sort((a, b) => b.ts - a.ts);
  }, [fullState, controller, events]);

  const filteredTimeline = useMemo(() => {
    if (timelineFilter === "decision") return timeline.filter(t => t.kind === "decision");
    if (timelineFilter === "other") return timeline.filter(t => t.kind !== "decision");
    return timeline;
  }, [timeline, timelineFilter]);

  const visibleTimeline = showAllTimeline ? filteredTimeline : filteredTimeline.slice(0, 18);

  const badgeColors: Record<TimelineEntry["tone"], { bg: string; color: string }> = {
    blue: { bg: "var(--accent-blue-soft)", color: "var(--accent-blue)" },
    teal: { bg: "var(--accent-teal-soft)", color: "var(--accent-teal)" },
    amber: { bg: "var(--accent-amber-soft)", color: "var(--accent-amber)" },
    red: { bg: "var(--accent-red-soft)", color: "var(--accent-red)" },
    purple: { bg: "var(--accent-purple-soft)", color: "var(--accent-purple)" },
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      {/* Header & Range Switcher */}
      <section
        className="s-card"
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 14,
          flexWrap: "wrap",
          padding: "16px 20px",
        }}
      >
        <div>
          <h2 style={{ margin: 0, fontSize: "1.12rem", fontWeight: 660, display: "flex", alignItems: "center", gap: 8 }}>
            <History size={19} style={{ color: "var(--accent-blue)" }} />
            Historik & Tidslinje
          </h2>
          <p style={{ margin: "3px 0 0", fontSize: "0.8rem", color: "var(--text-secondary)" }}>
            {hw.afterheat
              ? "Synkroniserede målinger for temperatur, luftkvalitet, eftervarme og blæserdrift"
              : "Synkroniserede målinger for temperatur, luftkvalitet og blæserdrift"}
            {samples.length > 0 && ` · ${fmtInt(samples.length)} målepunkter`}
            {recordingState && ` · logning: ${recordingState === "active" ? "aktiv" : recordingState}`}
          </p>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <div className="theme-seg" style={{ display: "inline-flex", gridTemplateColumns: "none", gap: 3 }} role="group" aria-label="Vælg tidsperiode">
            {RANGES.map(r => (
              <button
                key={r.id}
                type="button"
                className={range === r.id ? "active" : ""}
                style={{ padding: "6px 12px", whiteSpace: "nowrap" }}
                onClick={() => setRange(r.id)}
              >
                {r.label}
              </button>
            ))}
          </div>

          <button
            type="button"
            className="btn-secondary"
            onClick={() => void loadData(range)}
            disabled={loading}
            title="Genindlæs historik"
          >
            <RefreshCw size={15} className={loading ? "spin" : ""} />
            Opdatér
          </button>
        </div>
      </section>

      {error && (
        <div
          className="s-card"
          role="alert"
          style={{
            borderColor: "var(--accent-red)",
            background: "var(--accent-red-soft)",
            color: "var(--accent-red)",
            display: "flex",
            alignItems: "center",
            gap: 10,
            padding: "13px 18px",
          }}
        >
          <AlertTriangle size={18} />
          <span>Kunne ikke hente historik: {error}</span>
        </div>
      )}

      {/* 4 Synchronized Chart Panels (3 uden eftervarme) */}
      <div
        className="history-chart-grid"
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 520px), 1fr))",
          gap: 18,
        }}
      >
        <SyncChartPanel
          id="temps"
          title="Temperaturer (°C)"
          subtitle={hw.afterheat ? "Indblæsning, eftervarmemål, udsugning, udeluft og afkast" : "Indblæsning, udsugning, udeluft og afkast"}
          icon={<Thermometer size={17} style={{ color: "var(--accent-blue)" }} />}
          samples={samples}
          range={range}
          leftUnit="°C"
          hoverIndex={hoverIndex}
          activeChart={activeChart}
          onHover={handleHover}
          series={[
            {
              key: "supply_air_temperature",
              fallbackKeys: ["heating_coil_after_temperature", "supply_temp"],
              label: "Indblæsning",
              fill: true,
              unit: "°C",
              color: "var(--accent-blue)",
            },
            ...(hw.afterheat
              ? [
                  {
                    key: "afterheat_target",
                    fallbackKey: "afterheat_setpoint",
                    label: "Mål",
                    unit: "°C",
                    color: "var(--accent-amber)",
                    dashed: true,
                  },
                ]
              : []),
            {
              key: "extract_temp",
              label: "Udsugning",
              unit: "°C",
              color: "var(--accent-teal)",
            },
            {
              key: "outdoor_temp",
              label: "Udeluft",
              unit: "°C",
              color: "var(--accent-cyan)",
            },
            {
              key: "exhaust_temp",
              label: "Afkast",
              unit: "°C",
              color: "var(--accent-purple)",
            },
          ]}
        />

        <SyncChartPanel
          id="iaq"
          title="Luftkvalitet (CO₂ & Fugt)"
          subtitle="Højeste rum-CO₂ (ppm) og gennemsnitlig indendørs luftfugtighed (%)"
          icon={<Wind size={17} style={{ color: "var(--accent-teal)" }} />}
          samples={samples}
          range={range}
          leftUnit="ppm"
          rightUnit="%"
          rightDomain={[20, 85]}
          hoverIndex={hoverIndex}
          activeChart={activeChart}
          onHover={handleHover}
          series={[
            {
              key: "max_room_co2",
              fallbackKey: "co2",
              label: "Højeste rum-CO₂",
              fill: true,
              unit: "ppm",
              color: "var(--accent-teal)",
              decimals: 0,
              axis: "left",
            },
            {
              key: "indoor_rh_average",
              fallbackKey: "humidity",
              label: "Indendørs fugt",
              unit: "%",
              color: "var(--accent-blue)",
              decimals: 1,
              axis: "right",
            },
          ]}
        />

        {(hw.valve || hw.waterSensors) && (
        <SyncChartPanel
          id="water"
          title={hw.waterSensors ? "Eftervarme & Vandkreds" : "Eftervarme"}
          subtitle={
            hw.valve && hw.waterSensors
              ? "Ventilåbning (0–100 % med én decimal) samt fremløbs- og returtemperatur"
              : hw.valve
                ? "Ventilåbning (0–100 % med én decimal)"
                : "Fremløbs- og returtemperatur"
          }
          icon={<Flame size={17} style={{ color: "var(--accent-amber)" }} />}
          samples={samples}
          range={range}
          leftUnit="°C"
          rightUnit="%"
          rightDomain={[0, 100]}
          hoverIndex={hoverIndex}
          activeChart={activeChart}
          onHover={handleHover}
          series={[
            ...(hw.valve ? [{
              key: "afterheat_valve_percent",
              label: "Ventilåbning",
              unit: "%",
              color: "var(--accent-amber)",
              decimals: 1,
              fill: true,
              axis: "right" as const,
            }] : []),
            ...(hw.waterSensors ? [{
              key: "flow_temperature",
              label: "Fremløb",
              unit: "°C",
              color: "var(--accent-red)",
              decimals: 1,
              axis: "left" as const,
            },
            {
              key: "return_temperature",
              label: "Retur",
              unit: "°C",
              color: "var(--accent-cyan)",
              decimals: 1,
              axis: "left" as const,
            }] : []),
          ]}
        />
        )}

        <SyncChartPanel
          id="fans"
          title="Blæser & Varmegenvinding"
          subtitle="Indblæsnings- og udsugningsblæser (%) samt vekslerens virkningsgrad"
          icon={<Fan size={17} style={{ color: "var(--accent-purple)" }} />}
          samples={samples}
          range={range}
          leftUnit="%"
          leftDomain={[0, 100]}
          hoverIndex={hoverIndex}
          activeChart={activeChart}
          onHover={handleHover}
          series={[
            {
              key: "fan_supply_percent",
              label: "Indblæsning",
              unit: "%",
              color: "var(--accent-blue)",
              decimals: 0,
            },
            {
              key: "fan_extract_percent",
              label: "Udsugning",
              unit: "%",
              color: "var(--accent-teal)",
              decimals: 0,
            },
            {
              key: "heat_recovery_efficiency",
              label: "Varmegenvinding",
              unit: "%",
              color: "var(--accent-purple)",
              decimals: 0,
            },
          ]}
        />

        {(str(controller.house_pressure_status) === "ok"
          || num(controller.house_pressure_pa) !== null
          || samples.some(s => s.house_pressure_pa !== null && s.house_pressure_pa !== undefined)) && (
          <SyncChartPanel
            id="pressure"
            title="Hustryk (inde − ude)"
            subtitle="Differenstryk fra SDP810-måleren i Pascal (negativ = undertryk, positiv = overtryk) samt sensortemperatur"
            icon={<Gauge size={17} style={{ color: "var(--accent-blue)" }} />}
            samples={samples}
            range={range}
            leftUnit="Pa"
            rightUnit="°C"
            zeroLine
            hoverIndex={hoverIndex}
            activeChart={activeChart}
            onHover={handleHover}
            series={[
              {
                key: "house_pressure_pa",
                label: "Hustryk (inde − ude)",
                unit: "Pa",
                color: "var(--accent-blue)",
                decimals: 1,
                fill: true,
                axis: "left",
              },
              {
                key: "house_pressure_temperature",
                label: "Måler-temp.",
                unit: "°C",
                color: "var(--accent-amber)",
                decimals: 1,
                dashed: true,
                axis: "right",
              },
            ]}
          />
        )}
      </div>

      {/* Decision & Event Timeline */}
      <section className="s-card" aria-label="Hvorfor skiftede anlægget">
        <div className="s-card-head" style={{ flexWrap: "wrap" }}>
          <div>
            <h3 style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <Activity size={17} style={{ color: "var(--accent-teal)" }} />
              Hvorfor skiftede anlægget?
            </h3>
            <p>Beslutnings- og hændelsestidslinje fra regulator, indstillingsændringer og systemalarmer</p>
          </div>

          <div className="theme-seg" style={{ display: "inline-flex", gridTemplateColumns: "none", gap: 3 }}>
            <button
              type="button"
              className={timelineFilter === "all" ? "active" : ""}
              style={{ padding: "5px 10px" }}
              onClick={() => setTimelineFilter("all")}
            >
              Alle ({timeline.length})
            </button>
            <button
              type="button"
              className={timelineFilter === "decision" ? "active" : ""}
              style={{ padding: "5px 10px" }}
              onClick={() => setTimelineFilter("decision")}
            >
              Trin & drift
            </button>
            <button
              type="button"
              className={timelineFilter === "other" ? "active" : ""}
              style={{ padding: "5px 10px" }}
              onClick={() => setTimelineFilter("other")}
            >
              Ændringer & alarmer
            </button>
          </div>
        </div>

        {visibleTimeline.length === 0 ? (
          <div
            style={{
              padding: "22px 16px",
              textAlign: "center",
              color: "var(--text-muted)",
              background: "var(--bg-inset)",
              borderRadius: "var(--radius-md)",
              fontSize: "0.85rem",
            }}
          >
            Ingen registrerede skift eller hændelser endnu.
          </div>
        ) : (
          <div className="timeline-list">
            {visibleTimeline.map(item => {
              const palette = badgeColors[item.tone];
              return (
                <div
                  key={item.id}
                  className="timeline-item"
                  style={{
                    padding: "8px 10px",
                    borderRadius: 12,
                    background: "var(--bg-inset)",
                    border: "1px solid var(--border-subtle)",
                    gridTemplateColumns: "92px 12px minmax(0, 1fr)",
                  }}
                >
                  <span className="timeline-time" style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
                    <Clock size={12} />
                    {formatTimelineStamp(item.ts)}
                  </span>
                  <span className="timeline-dot" style={{ background: palette.color }} />
                  <div style={{ display: "flex", flexDirection: "column", gap: 4, minWidth: 0 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                      <span
                        style={{
                          padding: "2px 8px",
                          borderRadius: 999,
                          fontSize: "0.73rem",
                          fontWeight: 650,
                          background: palette.bg,
                          color: palette.color,
                        }}
                      >
                        {item.badge}
                      </span>
                      <strong style={{ fontSize: "0.86rem", fontWeight: 630, overflowWrap: "anywhere", minWidth: 0 }}>{item.title}</strong>
                      {item.meta && (
                        <span style={{ fontSize: "0.75rem", color: "var(--text-muted)", marginLeft: "auto" }}>
                          {item.meta}
                        </span>
                      )}
                    </div>
                    <span
                      style={{
                        color: "var(--text-secondary)",
                        lineHeight: 1.4,
                        fontSize: "0.82rem",
                        overflowWrap: "anywhere",
                        minWidth: 0,
                      }}
                    >
                      {item.reason}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {filteredTimeline.length > 18 && (
          <div style={{ marginTop: 12, display: "flex", justifyContent: "center" }}>
            <button
              type="button"
              className="btn-secondary"
              onClick={() => setShowAllTimeline(v => !v)}
            >
              <SlidersHorizontal size={14} />
              {showAllTimeline ? "Vis færre" : `Vis alle ${filteredTimeline.length} hændelser`}
            </button>
          </div>
        )}
      </section>
    </div>
  );
}
