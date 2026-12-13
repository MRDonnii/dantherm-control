import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  CalendarClock,
  CheckCircle2,
  Copy,
  Moon,
  Palmtree,
  Plus,
  RotateCcw,
  Save,
  Trash2,
} from "lucide-react";
import { postJson } from "../api";
import { fmt, formatRemaining, num, str, type Dict } from "../types";
import { hardwareProfile } from "../hardware";

type PeriodMode = "set" | "min";

interface SchedulePeriod {
  start: string;
  end: string;
  level: number;
  mode: PeriodMode;
  label: string;
}

type WeekPeriods = Record<string, SchedulePeriod[]>;

interface Segment {
  day: number;
  index: number;
  from: number;
  to: number;
  continued: boolean;
  period: SchedulePeriod;
}

interface NightDraft {
  night_enabled: boolean;
  night_start: string;
  night_end: string;
  night_level: number;
  night_air_quality_max_level: number;
}

interface VacationDraft {
  vacation_enabled: boolean;
  vacation_level: number;
  vacation_from: string;
  vacation_until: string;
  vacation_afterheat_enabled: boolean;
  vacation_afterheat_drop_k: number;
}

const DAY_NAMES = ["Mandag", "Tirsdag", "Onsdag", "Torsdag", "Fredag", "Lørdag", "Søndag"];
const DAY_SHORT = ["Man", "Tir", "Ons", "Tor", "Fre", "Lør", "Søn"];
const WEEKDAYS = [0, 1, 2, 3, 4];
const WEEKEND = [5, 6];
const MAX_PERIODS_PER_DAY = 8;
const LABEL_SUGGESTIONS = ["Hjemme", "Ude", "Madlavning", "Gæster", "Nat", "Morgen"];

const LEVEL_COLORS: Record<number, string> = {
  1: "var(--accent-purple)",
  2: "var(--accent-cyan)",
  3: "var(--accent-teal)",
  4: "var(--accent-blue)",
  5: "var(--accent-amber)",
  6: "var(--accent-red)",
};

function toMinutes(value: string): number {
  const [h, m] = value.split(":").map(Number);
  return (Number.isFinite(h) ? h : 0) * 60 + (Number.isFinite(m) ? m : 0);
}

function toTime(minutes: number): string {
  const v = ((Math.round(minutes) % 1440) + 1440) % 1440;
  return `${String(Math.floor(v / 60)).padStart(2, "0")}:${String(v % 60).padStart(2, "0")}`;
}

function spanMinutes(period: SchedulePeriod): [number, number] {
  const start = toMinutes(period.start);
  let end = toMinutes(period.end);
  if (end <= start) end += 1440;
  return [start, end];
}

function emptyWeek(): WeekPeriods {
  return { "0": [], "1": [], "2": [], "3": [], "4": [], "5": [], "6": [] };
}

function cloneWeek(week: unknown): WeekPeriods {
  const out = emptyWeek();
  if (!week || typeof week !== "object") return out;
  const src = week as Record<string, unknown>;
  for (const day of Object.keys(out)) {
    const rawList = src[day];
    if (!Array.isArray(rawList)) continue;
    out[day] = rawList
      .filter((p): p is Record<string, unknown> => Boolean(p && typeof p === "object"))
      .map(p => ({
        start: str(p.start, "08:00"),
        end: str(p.end, "16:00"),
        level: num(p.level) ?? 3,
        mode: p.mode === "min" ? "min" : "set",
        label: str(p.label),
      }));
  }
  return out;
}

function sortDay(list: SchedulePeriod[]): SchedulePeriod[] {
  return [...list].sort((a, b) => toMinutes(a.start) - toMinutes(b.start));
}

function buildSegments(week: WeekPeriods): Segment[][] {
  const rows: Segment[][] = [[], [], [], [], [], [], []];
  for (let day = 0; day < 7; day += 1) {
    (week[String(day)] ?? []).forEach((period, index) => {
      const [from, to] = spanMinutes(period);
      rows[day].push({ day, index, from, to: Math.min(to, 1440), continued: false, period });
      if (to > 1440) {
        rows[(day + 1) % 7].push({ day, index, from: 0, to: to - 1440, continued: true, period });
      }
    });
  }
  return rows;
}

function hasOverlap(week: WeekPeriods, day: number, index: number): boolean {
  const rows = buildSegments(week);
  const own = rows[day].filter(s => s.day === day && s.index === index);
  return rows.some((row, rowDay) =>
    row.some(
      other =>
        !(other.day === day && other.index === index) &&
        own.some(mine => rowDay === day && mine.from < other.to && other.from < mine.to),
    ),
  );
}

function toLocalInput(value: unknown): string {
  const n = num(value);
  if (n === null) {
    if (typeof value === "string" && value.includes("T")) return value.slice(0, 16);
    return "";
  }
  const d = new Date(n * 1000);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (x: number) => String(x).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function fromLocalInput(value: string): string | null {
  if (!value) return null;
  const ms = new Date(value).getTime();
  return Number.isFinite(ms) ? String(Math.floor(ms / 1000)) : null;
}

function readNight(ctrl: Dict): NightDraft {
  return {
    night_enabled: ctrl.night_enabled === true,
    night_start: str(ctrl.night_start, "22:00"),
    night_end: str(ctrl.night_end, "06:00"),
    night_level: num(ctrl.night_level) ?? 2,
    night_air_quality_max_level: num(ctrl.night_air_quality_max_level) ?? 3,
  };
}

function readVacation(ctrl: Dict): VacationDraft {
  return {
    vacation_enabled: ctrl.vacation_enabled === true,
    vacation_level: num(ctrl.vacation_level) ?? 1,
    vacation_from: toLocalInput(ctrl.vacation_from),
    vacation_until: toLocalInput(ctrl.vacation_until),
    vacation_afterheat_enabled: ctrl.vacation_afterheat_enabled === true,
    vacation_afterheat_drop_k: num(ctrl.vacation_afterheat_drop_k) ?? 2.0,
  };
}

function formatClockEpoch(epoch: number): string {
  const d = new Date(epoch * 1000);
  const today = new Date();
  const t = d.toLocaleTimeString("da-DK", { hour: "2-digit", minute: "2-digit" });
  if (d.toDateString() === today.toDateString()) return `i dag kl. ${t}`;
  return `${DAY_NAMES[(d.getDay() + 6) % 7].toLowerCase()} kl. ${t}`;
}

export function ScheduleView({
  controller,
  csrf,
  onUpdated,
}: {
  controller: Dict;
  csrf?: string | null;
  onUpdated: (next?: Dict) => void;
}) {
  const hw = hardwareProfile(controller);
  const maxLevel = useMemo(() => {
    if (controller.fan_step_count === 4 || controller.max_level === 4) return 4;
    if (controller.fan_step_count === 6 || controller.max_level === 6) return 6;
    return num(controller.max_level) ?? 6;
  }, [controller.fan_step_count, controller.max_level]);

  const levels = useMemo(() => Array.from({ length: maxLevel }, (_, i) => i + 1), [maxLevel]);

  // Night settings state
  const [night, setNight] = useState<NightDraft>(() => readNight(controller));
  // Week schedule state
  const [scheduleEnabled, setScheduleEnabled] = useState(() => controller.schedule_enabled === true);
  const [weekDraft, setWeekDraft] = useState<WeekPeriods>(() => cloneWeek(controller.schedule_periods));
  const [selected, setSelected] = useState<{ day: number; index: number } | null>(null);
  // Vacation settings state
  const [vacation, setVacation] = useState<VacationDraft>(() => readVacation(controller));

  const [busySection, setBusySection] = useState<"night" | "schedule" | "vacation" | null>(null);
  const [notice, setNotice] = useState<{ tone: "ok" | "err"; text: string } | null>(null);

  const serverNight = useMemo(() => readNight(controller), [controller]);
  const serverWeek = useMemo(() => cloneWeek(controller.schedule_periods), [controller.schedule_periods]);
  const serverScheduleEnabled = controller.schedule_enabled === true;
  const serverVacation = useMemo(() => readVacation(controller), [controller]);

  const nightDirty = JSON.stringify(night) !== JSON.stringify(serverNight);
  const scheduleDirty =
    scheduleEnabled !== serverScheduleEnabled || JSON.stringify(weekDraft) !== JSON.stringify(serverWeek);
  const vacationDirty = JSON.stringify(vacation) !== JSON.stringify(serverVacation);

  // Sync incoming live controller updates ONLY for sections without local unsaved edits.
  useEffect(() => {
    if (!nightDirty) setNight(serverNight);
  }, [serverNight, nightDirty]);

  useEffect(() => {
    if (!scheduleDirty) {
      setWeekDraft(serverWeek);
      setScheduleEnabled(serverScheduleEnabled);
    }
  }, [serverWeek, serverScheduleEnabled, scheduleDirty]);

  useEffect(() => {
    if (!vacationDirty) setVacation(serverVacation);
  }, [serverVacation, vacationDirty]);

  const rows = useMemo(() => buildSegments(weekDraft), [weekDraft]);
  const todayIdx = (new Date().getDay() + 6) % 7;

  const selectedPeriod =
    selected && weekDraft[String(selected.day)]?.[selected.index]
      ? weekDraft[String(selected.day)][selected.index]
      : null;

  const selectedOverlaps = selected && selectedPeriod ? hasOverlap(weekDraft, selected.day, selected.index) : false;

  const nightBands = useMemo(() => {
    if (!night.night_enabled) return [];
    const s = toMinutes(night.night_start);
    const e = toMinutes(night.night_end);
    if (s === e) return [];
    return s < e ? [[s, e]] : [[s, 1440], [0, e]];
  }, [night.night_enabled, night.night_start, night.night_end]);

  const showSavedNotice = (text: string) => {
    setNotice({ tone: "ok", text });
  };

  const showErrorNotice = (err: unknown) => {
    setNotice({ tone: "err", text: err instanceof Error ? err.message : "Kunne ikke gemme ændringerne" });
  };

  const saveConfig = async (section: "night" | "schedule" | "vacation", patch: Dict, okText: string) => {
    if (!csrf) {
      setNotice({ tone: "err", text: "Sikkerhedstoken mangler. Genindlæs siden." });
      return;
    }
    setBusySection(section);
    setNotice(null);
    try {
      const next = await postJson<Dict>("/api/controller/config", patch, csrf);
      onUpdated(next);
      showSavedNotice(okText);
    } catch (err) {
      showErrorNotice(err);
    } finally {
      setBusySection(null);
    }
  };

  const addPeriod = (day: number, startMinutes = 8 * 60) => {
    const key = String(day);
    const list = weekDraft[key] ?? [];
    if (list.length >= MAX_PERIODS_PER_DAY) {
      setNotice({ tone: "err", text: `Højst ${MAX_PERIODS_PER_DAY} perioder pr. dag.` });
      return;
    }
    const snapped = Math.max(0, Math.min(22 * 60, Math.round(startMinutes / 30) * 30));
    const newPeriod: SchedulePeriod = {
      start: toTime(snapped),
      end: toTime(Math.min(1440, snapped + 120)),
      level: Math.min(maxLevel, 3),
      mode: "set",
      label: "Hjemme",
    };
    const nextList = sortDay([...list, newPeriod]);
    const nextIdx = nextList.indexOf(newPeriod);
    setWeekDraft(prev => ({ ...prev, [key]: nextList }));
    setSelected({ day, index: nextIdx >= 0 ? nextIdx : nextList.length - 1 });
  };

  const updateSelectedPeriod = (patch: Partial<SchedulePeriod>) => {
    if (!selected) return;
    const key = String(selected.day);
    const list = [...(weekDraft[key] ?? [])];
    const current = list[selected.index];
    if (!current) return;
    list[selected.index] = { ...current, ...patch };
    setWeekDraft(prev => ({ ...prev, [key]: list }));
  };

  const removeSelectedPeriod = () => {
    if (!selected) return;
    const key = String(selected.day);
    const list = [...(weekDraft[key] ?? [])];
    list.splice(selected.index, 1);
    setWeekDraft(prev => ({ ...prev, [key]: list }));
    setSelected(null);
  };

  const copySelectedToDays = (targetDays: number[], label: string) => {
    if (!selected || !selectedPeriod) return;
    const next = cloneWeek(weekDraft);
    for (const day of targetDays) {
      if (day === selected.day) continue;
      const key = String(day);
      const filtered = next[key].filter(p => !(p.start === selectedPeriod.start && p.end === selectedPeriod.end));
      if (filtered.length >= MAX_PERIODS_PER_DAY) continue;
      next[key] = sortDay([...filtered, { ...selectedPeriod }]);
    }
    setWeekDraft(next);
    showSavedNotice(`Perioden blev kopieret til ${label} (husk at gemme ugeplanen).`);
  };

  const applyTemplate = (kind: "away" | "home" | "clear") => {
    const w = emptyWeek();
    if (kind === "away") {
      const cookLvl = Math.min(maxLevel, 4);
      for (const d of WEEKDAYS) {
        w[String(d)] = [
          { start: "08:00", end: "16:00", level: 1, mode: "set", label: "Ude" },
          { start: "17:00", end: "19:00", level: cookLvl, mode: "min", label: "Madlavning" },
        ];
      }
      for (const d of WEEKEND) {
        w[String(d)] = [{ start: "17:00", end: "19:00", level: cookLvl, mode: "min", label: "Madlavning" }];
      }
    } else if (kind === "home") {
      const homeLvl = Math.min(maxLevel, 3);
      const cookLvl = Math.min(maxLevel, 4);
      for (const d of [...WEEKDAYS, ...WEEKEND]) {
        w[String(d)] = [
          ...(WEEKDAYS.includes(d) ? [{ start: "08:00", end: "16:00", level: homeLvl, mode: "min" as const, label: "Hjemme" }] : []),
          { start: "17:00", end: "19:00", level: cookLvl, mode: "min", label: "Madlavning" },
        ];
      }
    }
    setWeekDraft(w);
    setSelected(null);
  };

  const applyVacationDays = (days: number) => {
    const start = vacation.vacation_from ? new Date(vacation.vacation_from) : new Date();
    const end = new Date(start.getTime() + days * 86400000);
    setVacation(v => ({ ...v, vacation_until: toLocalInput(end.getTime() / 1000) }));
  };

  const nowPeriod = (controller.schedule_now as Record<string, unknown> | null) ?? null;
  const nextChange = (controller.schedule_next_change as Record<string, unknown> | null) ?? null;
  const scheduleActive = controller.schedule_active === true;
  const vacationActive = controller.vacation_active === true;
  const vacationPending = controller.vacation_pending === true;
  const nightActive = controller.night_active === true;
  const effLevel = num(controller.effective_level);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      {/* Confirmation / Error Notice */}
      {notice && (
        <div
          className="s-card"
          role="status"
          style={{
            padding: "12px 18px",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 12,
            borderColor: notice.tone === "ok" ? "var(--accent-teal)" : "var(--accent-red)",
            background: notice.tone === "ok" ? "var(--accent-teal-soft)" : "var(--accent-red-soft)",
            color: notice.tone === "ok" ? "var(--accent-teal)" : "var(--accent-red)",
          }}
        >
          <span style={{ display: "inline-flex", alignItems: "center", gap: 8, fontWeight: 600, fontSize: "0.86rem" }}>
            {notice.tone === "ok" ? <CheckCircle2 size={17} /> : <AlertTriangle size={17} />}
            {notice.text}
          </span>
          <button
            type="button"
            className="btn-ghost"
            style={{ padding: "4px 8px", color: "inherit" }}
            onClick={() => setNotice(null)}
          >
            Luk
          </button>
        </div>
      )}

      {/* Live Summary Strip */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(230px, 1fr))",
          gap: 12,
        }}
      >
        <article className="s-card" style={{ padding: "14px 18px" }}>
          <div style={{ fontSize: "0.75rem", color: "var(--text-secondary)", fontWeight: 580 }}>Kører lige nu</div>
          <div style={{ fontSize: "1.08rem", fontWeight: 680, marginTop: 4 }}>
            {vacationActive
              ? `Ferietilstand · trin ${num(controller.vacation_level) ?? 1}`
              : nightActive
                ? `Natsænkning · trin ${effLevel ?? night.night_level}`
                : scheduleActive && nowPeriod
                  ? `${str(nowPeriod.label, `${str(nowPeriod.start)}–${str(nowPeriod.end)}`)} · trin ${num(nowPeriod.set_level) ?? num(nowPeriod.min_level) ?? effLevel ?? "—"}`
                  : `Normal drift · trin ${effLevel ?? "—"}`}
          </div>
          <div style={{ fontSize: "0.76rem", color: "var(--text-muted)", marginTop: 3 }}>
            {str(controller.effective_reason, "Følger automatikken")}
          </div>
        </article>

        <article className="s-card" style={{ padding: "14px 18px" }}>
          <div style={{ fontSize: "0.75rem", color: "var(--text-secondary)", fontWeight: 580 }}>Næste planlagte skift</div>
          <div style={{ fontSize: "1.08rem", fontWeight: 680, marginTop: 4 }}>
            {controller.schedule_enabled === true && nextChange && num(nextChange.at) !== null
              ? formatClockEpoch(num(nextChange.at) as number)
              : "Ingen planlagt"}
          </div>
          <div style={{ fontSize: "0.76rem", color: "var(--text-muted)", marginTop: 3 }}>
            {controller.schedule_enabled === true && nextChange
              ? num(nextChange.level) !== null
                ? `${str(nextChange.label, nextChange.mode === "min" ? "Mindst" : "Grundtrin")} · trin ${num(nextChange.level)}`
                : "Tilbage til normal drift"
              : controller.schedule_enabled === true
                ? "Tilføj perioder i ugeplanen nedenfor"
                : "Ugeplanen er slået fra"}
          </div>
        </article>

        <article className="s-card" style={{ padding: "14px 18px" }}>
          <div style={{ fontSize: "0.75rem", color: "var(--text-secondary)", fontWeight: 580 }}>Ferietilstand</div>
          <div style={{ fontSize: "1.08rem", fontWeight: 680, marginTop: 4 }}>
            {vacationActive ? "Aktiv nu" : vacationPending ? "Planlagt" : "Slået fra"}
          </div>
          <div style={{ fontSize: "0.76rem", color: "var(--text-muted)", marginTop: 3 }}>
            {vacationActive
              ? num(controller.vacation_remaining_seconds)
                ? `Slutter om ${formatRemaining(controller.vacation_remaining_seconds)}`
                : `Kører på trin ${num(controller.vacation_level) ?? 1} indtil den slås fra`
              : vacationPending && num(controller.vacation_starts_in_seconds)
                ? `Starter om ${formatRemaining(controller.vacation_starts_in_seconds)}`
                : "Ferie går forud for både ugeplan og natsænkning"}
          </div>
        </article>
      </div>

      {/* 1. Night Setback Card */}
      <section className="s-card">
        <div className="s-card-head" style={{ flexWrap: "wrap" }}>
          <div>
            <h2 style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <Moon size={18} style={{ color: "var(--accent-purple)" }} />
              Natsænkning (Nattero)
            </h2>
            <p>Sænk ventilationen om natten for lavest muligt lydniveau, mens luftkvaliteten stadig overvåges</p>
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            {nightDirty && (
              <button
                type="button"
                className="btn-ghost"
                onClick={() => setNight(serverNight)}
                disabled={busySection === "night"}
              >
                <RotateCcw size={14} /> Fortryd
              </button>
            )}
            <button
              type="button"
              className="btn-primary"
              disabled={!nightDirty || busySection === "night"}
              onClick={() =>
                void saveConfig(
                  "night",
                  {
                    night_enabled: night.night_enabled,
                    night_start: night.night_start,
                    night_end: night.night_end,
                    night_level: night.night_level,
                    night_air_quality_max_level: night.night_air_quality_max_level,
                  },
                  night.night_enabled ? "Natsænkning er gemt og aktiveret." : "Natsænkning er gemt (slået fra).",
                )
              }
            >
              <Save size={15} />
              {busySection === "night" ? "Gemmer…" : "Gem natsænkning"}
            </button>
          </div>
        </div>

        <div className="form-grid" style={{ alignItems: "end" }}>
          <label className="switch-row">
            <div>
              <strong style={{ display: "block", fontSize: "0.86rem" }}>Aktivér natsænkning</strong>
              <span style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                Gælder automatisk i tidsrummet nedenfor
              </span>
            </div>
            <input
              type="checkbox"
              checked={night.night_enabled}
              onChange={e => setNight(n => ({ ...n, night_enabled: e.target.checked }))}
            />
          </label>

          <div className="field">
            <label htmlFor="night-start">Starttidspunkt</label>
            <input
              id="night-start"
              type="time"
              value={night.night_start}
              onChange={e => setNight(n => ({ ...n, night_start: e.target.value }))}
            />
            <small>Tidspunkt hvor nattero starter (fx 22:00)</small>
          </div>

          <div className="field">
            <label htmlFor="night-end">Sluttidspunkt</label>
            <input
              id="night-end"
              type="time"
              value={night.night_end}
              onChange={e => setNight(n => ({ ...n, night_end: e.target.value }))}
            />
            <small>Tidspunkt hvor normal drift vender tilbage (fx 06:00)</small>
          </div>

          <div className="field">
            <label htmlFor="night-level">Grundtrin om natten</label>
            <select
              id="night-level"
              value={night.night_level}
              onChange={e => {
                const lvl = Number(e.target.value);
                setNight(n => ({
                  ...n,
                  night_level: lvl,
                  night_air_quality_max_level: Math.max(lvl, n.night_air_quality_max_level),
                }));
              }}
            >
              {levels.map(l => (
                <option key={l} value={l}>
                  Trin {l}
                </option>
              ))}
            </select>
            <small>Standard blæsertrin i nattetimerne</small>
          </div>

          <div className="field">
            <label htmlFor="night-aq-max">Maks. trin ved CO₂ / fugt om natten</label>
            <select
              id="night-aq-max"
              value={night.night_air_quality_max_level}
              onChange={e => setNight(n => ({ ...n, night_air_quality_max_level: Number(e.target.value) }))}
            >
              {levels
                .filter(l => l >= night.night_level)
                .map(l => (
                  <option key={l} value={l}>
                    Maks. trin {l}
                  </option>
                ))}
            </select>
            <small>Begrænser støj om natten, hvis luftkvaliteten kræver ekstra luft</small>
          </div>
        </div>
      </section>

      {/* 2. Weekly Schedule Card */}
      <section className="s-card">
        <div className="s-card-head" style={{ flexWrap: "wrap" }}>
          <div>
            <h2 style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <CalendarClock size={18} style={{ color: "var(--accent-blue)" }} />
              Ugeplan
            </h2>
            <p>
              Visuel 7-dages oversigt. Klik på en blok for at redigere, eller klik på{" "}
              <strong>+ Tilføj</strong> ud for en dag.
            </p>
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <label className="switch-row" style={{ padding: "7px 12px", gap: 10 }}>
              <span style={{ fontSize: "0.83rem", fontWeight: 600 }}>
                {scheduleEnabled ? "Ugeplan aktiv" : "Ugeplan slået fra"}
              </span>
              <input
                type="checkbox"
                checked={scheduleEnabled}
                onChange={e => setScheduleEnabled(e.target.checked)}
              />
            </label>

            {scheduleDirty && (
              <button
                type="button"
                className="btn-ghost"
                onClick={() => {
                  setWeekDraft(serverWeek);
                  setScheduleEnabled(serverScheduleEnabled);
                  setSelected(null);
                }}
                disabled={busySection === "schedule"}
              >
                <RotateCcw size={14} /> Fortryd
              </button>
            )}

            <button
              type="button"
              className="btn-primary"
              disabled={!scheduleDirty || busySection === "schedule"}
              onClick={() =>
                void saveConfig(
                  "schedule",
                  { schedule_enabled: scheduleEnabled, schedule_periods: weekDraft },
                  scheduleEnabled ? "Ugeplanen er gemt og aktiveret." : "Ugeplanen er gemt (slået fra).",
                )
              }
            >
              <Save size={15} />
              {busySection === "schedule" ? "Gemmer…" : "Gem ugeplan"}
            </button>
          </div>
        </div>

        {/* Preset Templates */}
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", marginBottom: 14 }}>
          <span style={{ fontSize: "0.78rem", color: "var(--text-muted)", fontWeight: 560 }}>Skabeloner:</span>
          <button type="button" className="btn-secondary" style={{ padding: "5px 11px", fontSize: "0.78rem" }} onClick={() => applyTemplate("away")}>
            Arbejdsdage ude
          </button>
          <button type="button" className="btn-secondary" style={{ padding: "5px 11px", fontSize: "0.78rem" }} onClick={() => applyTemplate("home")}>
            Hjemmearbejde
          </button>
          <button type="button" className="btn-ghost" style={{ padding: "5px 11px", fontSize: "0.78rem" }} onClick={() => applyTemplate("clear")}>
            Ryd hele ugen
          </button>
        </div>

        {/* 7-day 24h visual grid */}
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {/* Hour scale header */}
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "64px minmax(0, 1fr) 76px",
              alignItems: "center",
              gap: 10,
              fontSize: "0.72rem",
              color: "var(--text-muted)",
            }}
          >
            <span />
            <div style={{ display: "flex", justifyContent: "space-between", padding: "0 2px" }} className="tabular">
              <span>00:00</span>
              <span>06:00</span>
              <span>12:00</span>
              <span>18:00</span>
              <span>24:00</span>
            </div>
            <span />
          </div>

          {DAY_NAMES.map((dayName, day) => {
            const isToday = day === todayIdx;
            const daySegments = rows[day];
            return (
              <div
                key={dayName}
                style={{
                  display: "grid",
                  gridTemplateColumns: "64px minmax(0, 1fr) 76px",
                  alignItems: "center",
                  gap: 10,
                }}
              >
                <div style={{ display: "flex", flexDirection: "column" }}>
                  <strong
                    style={{
                      fontSize: "0.83rem",
                      color: isToday ? "var(--accent-blue)" : "var(--text-primary)",
                    }}
                  >
                    {DAY_SHORT[day]}
                  </strong>
                  {isToday && (
                    <span style={{ fontSize: "0.68rem", color: "var(--accent-blue)", fontWeight: 600 }}>I dag</span>
                  )}
                </div>

                {/* 24h Track */}
                <div
                  onClick={e => {
                    const rect = e.currentTarget.getBoundingClientRect();
                    const mins = ((e.clientX - rect.left) / Math.max(1, rect.width)) * 1440;
                    addPeriod(day, mins);
                  }}
                  style={{
                    position: "relative",
                    height: 36,
                    borderRadius: 10,
                    background: "var(--bg-inset)",
                    border: isToday ? "1px solid rgba(56, 189, 248, 0.35)" : "1px solid var(--border-subtle)",
                    overflow: "hidden",
                    cursor: "pointer",
                  }}
                  title={`Klik for at tilføje periode ${dayName.toLowerCase()}`}
                >
                  {/* Vertical 6h grid lines */}
                  {[25, 50, 75].map(pct => (
                    <span
                      key={pct}
                      style={{
                        position: "absolute",
                        left: `${pct}%`,
                        top: 0,
                        bottom: 0,
                        width: 1,
                        background: "var(--border-subtle)",
                        pointerEvents: "none",
                      }}
                    />
                  ))}

                  {/* Night band shading */}
                  {nightBands.map(([from, to], idx) => (
                    <span
                      key={idx}
                      style={{
                        position: "absolute",
                        left: `${(from / 1440) * 100}%`,
                        width: `${((to - from) / 1440) * 100}%`,
                        top: 0,
                        bottom: 0,
                        background: "var(--accent-purple-soft)",
                        opacity: 0.55,
                        pointerEvents: "none",
                      }}
                      title="Natsænkning"
                    />
                  ))}

                  {/* Scheduled period blocks */}
                  {daySegments.map(seg => {
                    const leftPct = (seg.from / 1440) * 100;
                    const widthPct = Math.max(2.5, ((seg.to - seg.from) / 1440) * 100);
                    const isSelected = selected?.day === seg.day && selected?.index === seg.index;
                    const color = LEVEL_COLORS[seg.period.level] ?? "var(--accent-blue)";
                    return (
                      <button
                        key={`${seg.day}-${seg.index}-${seg.continued ? "c" : "m"}`}
                        type="button"
                        onClick={e => {
                          e.stopPropagation();
                          setSelected({ day: seg.day, index: seg.index });
                        }}
                        style={{
                          position: "absolute",
                          left: `${leftPct}%`,
                          width: `${widthPct}%`,
                          top: 4,
                          bottom: 4,
                          borderRadius: 7,
                          border: isSelected ? "2px solid var(--text-primary)" : `1px solid ${color}`,
                          background: color,
                          color: "#fff",
                          fontSize: "0.73rem",
                          fontWeight: 630,
                          padding: "0 7px",
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "space-between",
                          gap: 4,
                          overflow: "hidden",
                          whiteSpace: "nowrap",
                          cursor: "pointer",
                          opacity: scheduleEnabled ? 0.94 : 0.52,
                          boxShadow: isSelected ? "0 0 0 2px var(--accent-blue-soft)" : undefined,
                        }}
                        title={`${seg.period.label || "Periode"} (${seg.period.start}–${seg.period.end}) · Trin ${seg.period.level}`}
                      >
                        <span style={{ overflow: "hidden", textOverflow: "ellipsis" }}>
                          {seg.continued ? `↳ ${seg.period.label || "Fortsat"}` : seg.period.label || `${seg.period.start}–${seg.period.end}`}
                        </span>
                        <span className="tabular" style={{ opacity: 0.92 }}>
                          T{seg.period.level}
                        </span>
                      </button>
                    );
                  })}
                </div>

                <button
                  type="button"
                  className="btn-secondary"
                  style={{ padding: "6px 8px", fontSize: "0.74rem" }}
                  onClick={() => addPeriod(day, 8 * 60)}
                >
                  <Plus size={13} /> Tilføj
                </button>
              </div>
            );
          })}
        </div>

        {/* Selected Period Editor */}
        {selected && selectedPeriod && (
          <div
            style={{
              marginTop: 18,
              padding: "16px 18px",
              borderRadius: "var(--radius-md)",
              background: "var(--bg-elevated)",
              border: "1px solid var(--border-strong)",
              display: "flex",
              flexDirection: "column",
              gap: 14,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
              <div>
                <strong style={{ fontSize: "0.94rem" }}>
                  Redigér periode · {DAY_NAMES[selected.day]}
                </strong>
                <span style={{ display: "block", fontSize: "0.76rem", color: "var(--text-secondary)" }}>
                  {selectedPeriod.mode === "set"
                    ? "Grundtrin: Erstatter det normale grundtrin, men CO₂ og fugt kan stadig skrue op."
                    : "Mindst: Ventilationen kører mindst på dette trin; automatikken må gerne gå højere."}
                </span>
              </div>
              <button type="button" className="btn-ghost" style={{ color: "var(--accent-red)" }} onClick={removeSelectedPeriod}>
                <Trash2 size={14} /> Slet periode
              </button>
            </div>

            {selectedOverlaps && (
              <div
                style={{
                  padding: "8px 12px",
                  borderRadius: 10,
                  background: "var(--accent-amber-soft)",
                  color: "var(--accent-amber)",
                  fontSize: "0.8rem",
                  display: "flex",
                  alignItems: "center",
                  gap: 8,
                }}
              >
                <AlertTriangle size={15} />
                <span>Bemærk: Denne periode overlapper en anden periode samme dag.</span>
              </div>
            )}

            <div className="form-grid">
              <div className="field">
                <label htmlFor="period-start">Starttid</label>
                <input
                  id="period-start"
                  type="time"
                  value={selectedPeriod.start}
                  onChange={e => updateSelectedPeriod({ start: e.target.value })}
                />
              </div>

              <div className="field">
                <label htmlFor="period-end">Sluttid</label>
                <input
                  id="period-end"
                  type="time"
                  value={selectedPeriod.end}
                  onChange={e => updateSelectedPeriod({ end: e.target.value })}
                />
              </div>

              <div className="field">
                <label htmlFor="period-level">Ventilationstrin</label>
                <select
                  id="period-level"
                  value={selectedPeriod.level}
                  onChange={e => updateSelectedPeriod({ level: Number(e.target.value) })}
                >
                  {levels.map(l => (
                    <option key={l} value={l}>
                      Trin {l}
                    </option>
                  ))}
                </select>
              </div>

              <div className="field">
                <label htmlFor="period-mode">Reguleringstype</label>
                <select
                  id="period-mode"
                  value={selectedPeriod.mode}
                  onChange={e => updateSelectedPeriod({ mode: e.target.value === "min" ? "min" : "set" })}
                >
                  <option value="set">Grundtrin (normalt udgangspunkt)</option>
                  <option value="min">Mindst (garanteret minimum)</option>
                </select>
              </div>

              <div className="field">
                <label htmlFor="period-label">Etiket</label>
                <input
                  id="period-label"
                  type="text"
                  maxLength={32}
                  value={selectedPeriod.label}
                  placeholder="Fx Madlavning"
                  onChange={e => updateSelectedPeriod({ label: e.target.value })}
                />
              </div>
            </div>

            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
              <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                <span style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>Hurtig etiket:</span>
                {LABEL_SUGGESTIONS.map(lbl => (
                  <button
                    key={lbl}
                    type="button"
                    className="btn-secondary"
                    style={{ padding: "4px 9px", fontSize: "0.74rem" }}
                    onClick={() => updateSelectedPeriod({ label: lbl })}
                  >
                    {lbl}
                  </button>
                ))}
              </div>

              <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                <button
                  type="button"
                  className="btn-secondary"
                  style={{ padding: "5px 10px", fontSize: "0.75rem" }}
                  onClick={() => copySelectedToDays(WEEKDAYS, "alle hverdage")}
                >
                  <Copy size={13} /> Kopiér til hverdage
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  style={{ padding: "5px 10px", fontSize: "0.75rem" }}
                  onClick={() => copySelectedToDays(WEEKEND, "weekend")}
                >
                  <Copy size={13} /> Kopiér til weekend
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  style={{ padding: "5px 10px", fontSize: "0.75rem" }}
                  onClick={() => copySelectedToDays([0, 1, 2, 3, 4, 5, 6], "alle dage")}
                >
                  <Copy size={13} /> Alle dage
                </button>
              </div>
            </div>
          </div>
        )}
      </section>

      {/* 3. Vacation Mode Card */}
      <section className="s-card">
        <div className="s-card-head" style={{ flexWrap: "wrap" }}>
          <div>
            <h2 style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <Palmtree size={18} style={{ color: "var(--accent-teal)" }} />
              Ferietilstand
            </h2>
            <p>
              {hw.afterheat
                ? "Kører anlægget stabilt på et lavere trin og kan automatisk sænke eftervarmens måltemperatur, når huset står tomt"
                : "Kører anlægget stabilt på et lavere trin, når huset står tomt"}
            </p>
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            {vacationDirty && (
              <button
                type="button"
                className="btn-ghost"
                onClick={() => setVacation(serverVacation)}
                disabled={busySection === "vacation"}
              >
                <RotateCcw size={14} /> Fortryd
              </button>
            )}
            <button
              type="button"
              className="btn-primary"
              disabled={!vacationDirty || busySection === "vacation"}
              onClick={() => {
                const vacationAfterheatChanged =
                  hw.afterheat &&
                  (vacation.vacation_afterheat_enabled !== serverVacation.vacation_afterheat_enabled ||
                    vacation.vacation_afterheat_drop_k !== serverVacation.vacation_afterheat_drop_k);
                void saveConfig(
                  "vacation",
                  {
                    vacation_enabled: vacation.vacation_enabled,
                    vacation_level: vacation.vacation_level,
                    vacation_from: vacation.vacation_enabled ? fromLocalInput(vacation.vacation_from) : null,
                    vacation_until: vacation.vacation_enabled ? fromLocalInput(vacation.vacation_until) : null,
                    ...(vacationAfterheatChanged
                      ? {
                          vacation_afterheat_enabled: vacation.vacation_afterheat_enabled,
                          vacation_afterheat_drop_k: vacation.vacation_afterheat_drop_k,
                        }
                      : {}),
                  },
                  vacation.vacation_enabled ? "Ferietilstand er gemt." : "Ferietilstand er gemt (slået fra).",
                );
              }}
            >
              <Save size={15} />
              {busySection === "vacation" ? "Gemmer…" : "Gem ferietilstand"}
            </button>
          </div>
        </div>

        <div className="form-grid" style={{ alignItems: "end" }}>
          <label className="switch-row">
            <div>
              <strong style={{ display: "block", fontSize: "0.86rem" }}>Aktivér ferietilstand</strong>
              <span style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                Går forud for ugeplan og natsænkning
              </span>
            </div>
            <input
              type="checkbox"
              checked={vacation.vacation_enabled}
              onChange={e => setVacation(v => ({ ...v, vacation_enabled: e.target.checked }))}
            />
          </label>

          <div className="field">
            <label htmlFor="vac-level">Ventilationstrin under ferie</label>
            <select
              id="vac-level"
              value={vacation.vacation_level}
              onChange={e => setVacation(v => ({ ...v, vacation_level: Number(e.target.value) }))}
            >
              {levels.map(l => (
                <option key={l} value={l}>
                  Trin {l}
                </option>
              ))}
            </select>
            <small>Typisk trin 1 for minimalt strøm- og varmeforbrug</small>
          </div>

          <div className="field">
            <label htmlFor="vac-from">Ferie start (valgfri)</label>
            <input
              id="vac-from"
              type="datetime-local"
              value={vacation.vacation_from}
              onChange={e => setVacation(v => ({ ...v, vacation_from: e.target.value }))}
            />
            <small>Tom = starter med det samme</small>
          </div>

          <div className="field">
            <label htmlFor="vac-until">Ferie slut (valgfri)</label>
            <input
              id="vac-until"
              type="datetime-local"
              value={vacation.vacation_until}
              onChange={e => setVacation(v => ({ ...v, vacation_until: e.target.value }))}
            />
            <small>Tom = kører indtil du slår ferie fra</small>
          </div>

          {hw.afterheat && (
          <>
          <label className="switch-row">
            <div>
              <strong style={{ display: "block", fontSize: "0.86rem" }}>Sænk indblæsningstemperatur</strong>
              <span style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                Sparer varme på vandfladen i tomme rum
              </span>
            </div>
            <input
              type="checkbox"
              checked={vacation.vacation_afterheat_enabled}
              onChange={e => setVacation(v => ({ ...v, vacation_afterheat_enabled: e.target.checked }))}
            />
          </label>

          <div className="field">
            <label htmlFor="vac-drop">Sænk eftervarmemål med (°C)</label>
            <input
              id="vac-drop"
              type="number"
              min={0.5}
              max={8}
              step={0.5}
              value={vacation.vacation_afterheat_drop_k}
              disabled={!vacation.vacation_afterheat_enabled}
              onChange={e =>
                setVacation(v => ({
                  ...v,
                  vacation_afterheat_drop_k: Math.max(0.5, Math.min(8, Number(e.target.value) || 2)),
                }))
              }
            />
            <small>
              Sænker indblæsningen med {fmt(vacation.vacation_afterheat_drop_k, 1, "°C")} mens ferie er aktiv
            </small>
          </div>
          </>
          )}
        </div>

        {/* Quick vacation duration presets */}
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", marginTop: 14 }}>
          <span style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>Hurtig varighed:</span>
          <button type="button" className="btn-secondary" style={{ padding: "5px 10px", fontSize: "0.76rem" }} onClick={() => applyVacationDays(3)}>
            +3 dage
          </button>
          <button type="button" className="btn-secondary" style={{ padding: "5px 10px", fontSize: "0.76rem" }} onClick={() => applyVacationDays(7)}>
            +1 uge
          </button>
          <button type="button" className="btn-secondary" style={{ padding: "5px 10px", fontSize: "0.76rem" }} onClick={() => applyVacationDays(14)}>
            +2 uger
          </button>
          <button
            type="button"
            className="btn-ghost"
            style={{ padding: "5px 10px", fontSize: "0.76rem" }}
            onClick={() => setVacation(v => ({ ...v, vacation_from: "", vacation_until: "" }))}
          >
            Ryd datoer
          </button>
        </div>
      </section>
    </div>
  );
}
