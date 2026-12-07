import { useCallback, useEffect, useMemo, useState } from "react";
import { Calculator, ClipboardList, FileText, Gauge, Home, Plus, Printer, RotateCcw, Save, Trash2 } from "lucide-react";
import { fetchJson, postJson } from "../api";
import { fmt, num, str, type Dict } from "../types";

export type BalancingRoomType =
  | "living"
  | "bedroom"
  | "office"
  | "kitchen"
  | "bathroom"
  | "toilet"
  | "utility"
  | "hallway"
  | "other";

export interface BalancingRoom {
  id: string;
  name: string;
  type: BalancingRoomType;
  area: number;
  height: number;
  supply: boolean;
  extract: boolean;
  measured_supply: number | null;
  measured_extract: number | null;
  valve_supply: string;
  valve_extract: string;
  note: string;
}

export interface BalancingMeta {
  site: string;
  address: string;
  owner: string;
  technician: string;
  company: string;
  instrument: string;
  notes: string;
}

export interface BalancingProject {
  rooms: BalancingRoom[];
  meta: BalancingMeta;
  measure_level: number | null;
}

interface ReportSummary {
  id: string;
  created_at: number;
  created_by?: string | null;
  site?: string;
  verdict?: string;
  level?: number | null;
}

type Status = "ok" | "warn" | "bad" | "none";
type StepId = "rooms" | "design" | "measure" | "report";

interface RoomCalcResult {
  room: BalancingRoom;
  volume: number;
  designSupply: number;
  designExtract: number;
  supplyDeviation: number | null;
  extractDeviation: number | null;
  supplyStatus: Status;
  extractStatus: Status;
}

interface CalcSummary {
  rooms: RoomCalcResult[];
  area: number;
  volume: number;
  areaRequirement: number;
  wetRequirement: number;
  supplyTotal: number;
  extractExcess: number;
  extractTotal: number;
  measuredSupply: number | null;
  measuredExtract: number | null;
  airChanges: number | null;
  measuredAirChanges: number | null;
  warnings: string[];
  verdict: "Godkendt" | "Godkendt med bemærkninger" | "Ikke godkendt" | "Mangler målinger" | "Ikke målt";
}

interface SavedReport {
  id?: string;
  created_at?: number;
  created_by?: string | null;
  meta: BalancingMeta;
  level: number | null;
  profile: { supply: number; extract: number } | null;
  summary: Omit<CalcSummary, "rooms" | "warnings">;
  rooms: {
    name: string;
    type: BalancingRoomType;
    area: number;
    height: number;
    supply: boolean;
    extract: boolean;
    designSupply: number;
    designExtract: number;
    measured_supply: number | null;
    measured_extract: number | null;
    valve_supply: string;
    valve_extract: string;
    supplyDeviation: number | null;
    extractDeviation: number | null;
    supplyStatus: Status;
    extractStatus: Status;
    note: string;
  }[];
  warnings: string[];
  verdict: CalcSummary["verdict"];
}

export interface BalancingPanelProps {
  controller: Dict;
  csrf?: string | null;
}

const AREA_LS_PER_M2 = 0.3;
const LS_TO_M3H = 3.6;
const TOLERANCE_OK = 10;
const TOLERANCE_WARN = 20;

const ROOM_TYPES: Record<BalancingRoomType, { label: string; extractMin: number; supply: boolean; extract: boolean }> = {
  living: { label: "Stue / opholdsrum", extractMin: 0, supply: true, extract: false },
  bedroom: { label: "Soveværelse", extractMin: 0, supply: true, extract: false },
  office: { label: "Kontor / værelse", extractMin: 0, supply: true, extract: false },
  kitchen: { label: "Køkken", extractMin: 20, supply: false, extract: true },
  bathroom: { label: "Bad", extractMin: 15, supply: false, extract: true },
  toilet: { label: "Separat toilet", extractMin: 10, supply: false, extract: true },
  utility: { label: "Bryggers", extractMin: 10, supply: false, extract: true },
  hallway: { label: "Gang / entré", extractMin: 0, supply: false, extract: false },
  other: { label: "Andet", extractMin: 0, supply: false, extract: false },
};

const STEPS: { id: StepId; title: string; lead: string; icon: typeof Home }[] = [
  { id: "rooms", title: "1 · Rum", lead: "Stamdata, m² og loftshøjde", icon: Home },
  { id: "design", title: "2 · Beregning", lead: "BR18-krav og anbefalet trin", icon: Calculator },
  { id: "measure", title: "3 · Måling", lead: "Målt l/s ved hver ventil", icon: Gauge },
  { id: "report", title: "4 · Rapport", lead: "Gem eller udskriv rapport", icon: FileText },
];

const STATUS_LABELS: Record<Status, string> = {
  ok: "OK",
  warn: "Justér",
  bad: "Afviger",
  none: "—",
};

function emptyMeta(): BalancingMeta {
  return { site: "", address: "", owner: "", technician: "", company: "", instrument: "", notes: "" };
}

function normalizeProject(raw?: Partial<BalancingProject> | null): BalancingProject {
  return {
    rooms: Array.isArray(raw?.rooms) ? raw.rooms : [],
    meta: { ...emptyMeta(), ...(raw?.meta ?? {}) },
    measure_level: raw?.measure_level ?? null,
  };
}

function createRoom(type: BalancingRoomType = "living", height = 2.5): BalancingRoom {
  const info = ROOM_TYPES[type];
  return {
    id: Math.random().toString(16).slice(2, 10),
    name: info.label.split(" /")[0],
    type,
    area: 12,
    height,
    supply: info.supply,
    extract: info.extract,
    measured_supply: null,
    measured_extract: null,
    valve_supply: "",
    valve_extract: "",
    note: "",
  };
}

function calcDeviation(measured: number | null, design: number): number | null {
  if (measured === null || measured === undefined || !Number.isFinite(measured) || design <= 0) return null;
  return ((measured - design) / design) * 100;
}

function statusFromDev(dev: number | null): Status {
  if (dev === null) return "none";
  const abs = Math.abs(dev);
  return abs <= TOLERANCE_OK ? "ok" : abs <= TOLERANCE_WARN ? "warn" : "bad";
}

function badgeClass(status: Status): string {
  if (status === "ok") return "status-badge is-ok";
  if (status === "warn") return "status-badge is-warn";
  if (status === "bad") return "status-badge is-bad";
  return "status-badge";
}

function verdictBadgeClass(verdict: string): string {
  if (verdict === "Godkendt") return "status-badge is-ok";
  if (verdict === "Godkendt med bemærkninger" || verdict === "Mangler målinger") return "status-badge is-warn";
  if (verdict === "Ikke godkendt") return "status-badge is-bad";
  return "status-badge";
}

function formatPct(value: number | null): string {
  if (value === null) return "—";
  return `${value > 0 ? "+" : ""}${fmt(value, 0)} %`;
}

function calculateBalancing(rooms: BalancingRoom[], extractExcessPercent = 5): CalcSummary {
  const area = rooms.reduce((sum, r) => sum + (r.area || 0), 0);
  const volume = rooms.reduce((sum, r) => sum + (r.area || 0) * (r.height || 0), 0);
  const areaRequirement = area * AREA_LS_PER_M2;
  const extractRooms = rooms.filter(r => r.extract);
  const supplyRooms = rooms.filter(r => r.supply);
  const wetRequirement = extractRooms.reduce((sum, r) => sum + (ROOM_TYPES[r.type]?.extractMin ?? 0), 0);
  const extractTotal = Math.max(areaRequirement, wetRequirement);
  const excess = Math.min(20, Math.max(0, extractExcessPercent));
  const supplyTotal = Math.max(areaRequirement, extractTotal / (1 + excess / 100));
  const supplyWeight = supplyRooms.reduce((sum, r) => sum + r.area, 0);
  const extractWeight = (r: BalancingRoom) => Math.max(ROOM_TYPES[r.type]?.extractMin ?? 0, r.area * AREA_LS_PER_M2);
  const extractWeights = extractRooms.reduce((sum, r) => sum + extractWeight(r), 0);
  const minimums = extractRooms.reduce((sum, r) => sum + (ROOM_TYPES[r.type]?.extractMin ?? 0), 0);
  const surplus = Math.max(0, extractTotal - minimums);

  const calcRooms: RoomCalcResult[] = rooms.map(room => {
    const designSupply = room.supply && supplyWeight > 0 ? supplyTotal * (room.area / supplyWeight) : 0;
    const designExtract =
      room.extract && extractWeights > 0
        ? (ROOM_TYPES[room.type]?.extractMin ?? 0) + surplus * (extractWeight(room) / extractWeights)
        : 0;
    const supplyDeviation = room.supply ? calcDeviation(room.measured_supply, designSupply) : null;
    const extractDeviation = room.extract ? calcDeviation(room.measured_extract, designExtract) : null;
    return {
      room,
      volume: room.area * room.height,
      designSupply,
      designExtract,
      supplyDeviation,
      extractDeviation,
      supplyStatus: statusFromDev(supplyDeviation),
      extractStatus: statusFromDev(extractDeviation),
    };
  });

  const sumMeasured = (vals: (number | null)[]) =>
    vals.length > 0 && vals.every(v => v !== null && v !== undefined)
      ? vals.reduce<number>((acc, v) => acc + (v ?? 0), 0)
      : null;

  const measuredSupply = sumMeasured(supplyRooms.map(r => r.measured_supply));
  const measuredExtract = sumMeasured(extractRooms.map(r => r.measured_extract));

  const warnings: string[] = [];
  if (!rooms.length) warnings.push("Tilføj husets rum for at beregne luftmængderne.");
  if (rooms.length && !supplyRooms.length) warnings.push("Ingen rum har indblæsning. Stuer og soveværelser har normalt indblæsning.");
  if (rooms.length && !extractRooms.length) warnings.push("Ingen rum har udsugning. Køkken, bad, toilet og bryggers skal have udsugning.");
  if (rooms.length && !rooms.some(r => r.type === "kitchen")) warnings.push("Der er intet køkken i listen. BR18 kræver 20 l/s udsugning fra køkkenet.");
  for (const r of rooms) {
    const min = ROOM_TYPES[r.type]?.extractMin ?? 0;
    if (min > 0 && !r.extract) {
      warnings.push(`${r.name}: vådrum og køkken skal have udsugning (mindst ${min} l/s).`);
    }
  }

  const measuredAny = calcRooms.some(r => r.supplyStatus !== "none" || r.extractStatus !== "none");
  const expectedCount = calcRooms.reduce((n, r) => n + (r.room.supply ? 1 : 0) + (r.room.extract ? 1 : 0), 0);
  const statuses = calcRooms
    .flatMap(r => [r.room.supply ? r.supplyStatus : null, r.room.extract ? r.extractStatus : null])
    .filter((s): s is Status => s !== null);

  let verdict: CalcSummary["verdict"] = "Ikke målt";
  if (measuredAny && expectedCount > 0) {
    if (statuses.includes("bad")) verdict = "Ikke godkendt";
    else if (statuses.includes("none")) verdict = "Mangler målinger";
    else if (statuses.includes("warn")) verdict = "Godkendt med bemærkninger";
    else verdict = "Godkendt";
    if (measuredExtract !== null && measuredExtract + 0.5 < wetRequirement) {
      verdict = "Ikke godkendt";
    }
  }

  return {
    rooms: calcRooms,
    area,
    volume,
    areaRequirement,
    wetRequirement,
    supplyTotal,
    extractExcess: excess,
    extractTotal,
    measuredSupply,
    measuredExtract,
    airChanges: volume > 0 ? (supplyTotal * LS_TO_M3H) / volume : null,
    measuredAirChanges: volume > 0 && measuredSupply !== null ? (measuredSupply * LS_TO_M3H) / volume : null,
    warnings,
    verdict,
  };
}

function getFanLevels(controller: Dict): number[] {
  const count = num(controller.fan_step_count) === 4 ? 4 : 6;
  return Array.from({ length: count }, (_, i) => i + 1);
}

function recommendLevel(
  result: CalcSummary,
  controller: Dict,
  levels: Record<string, { supply_m3h?: number; extract_m3h?: number; measured?: boolean }> | undefined,
): number | null {
  const steps = getFanLevels(controller);
  if (steps.length === 4) return 3;
  if (!levels || result.rooms.length === 0) return null;
  for (const step of steps) {
    const entry = levels[String(step)];
    if (!entry) continue;
    if ((entry.supply_m3h ?? 0) >= result.supplyTotal * LS_TO_M3H && (entry.extract_m3h ?? 0) >= result.extractTotal * LS_TO_M3H) {
      return step;
    }
  }
  return steps[steps.length - 1] ?? null;
}

function parseDecimal(text: string): number | null {
  const cleaned = text.trim().replace(",", ".");
  if (!cleaned) return null;
  const val = Number(cleaned);
  return Number.isFinite(val) ? val : null;
}

export function BalancingPanel({ controller, csrf }: BalancingPanelProps) {
  const [step, setStep] = useState<StepId>("rooms");
  const [project, setProject] = useState<BalancingProject>(() => normalizeProject());
  const [savedSnapshot, setSavedSnapshot] = useState<string>(() => JSON.stringify(normalizeProject()));
  const [reports, setReports] = useState<ReportSummary[]>([]);
  const [openReport, setOpenReport] = useState<SavedReport | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [busy, setBusy] = useState<boolean>(false);
  const [error, setError] = useState<string>("");
  const [notice, setNotice] = useState<string>("");

  const loadBalancing = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await fetchJson<{ project?: BalancingProject; reports?: ReportSummary[] }>("/api/balancing");
      const next = normalizeProject(res.project);
      setProject(next);
      setSavedSnapshot(JSON.stringify(next));
      setReports(Array.isArray(res.reports) ? res.reports : []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kunne ikke hente indregulering.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadBalancing();
  }, [loadBalancing]);

  const dirty = useMemo(() => JSON.stringify(project) !== savedSnapshot, [project, savedSnapshot]);

  const excessPct =
    num((controller.balance as Dict | undefined)?.target_excess_percent) ??
    num(controller.balance_extract_excess_percent) ??
    5;

  const result = useMemo(() => calculateBalancing(project.rooms, excessPct), [project.rooms, excessPct]);
  const airflowLevels = (controller.airflow_plan as { levels?: Record<string, { supply_m3h?: number; extract_m3h?: number; measured?: boolean }> } | undefined)?.levels;
  const recommended = useMemo(() => recommendLevel(result, controller, airflowLevels), [result, controller, airflowLevels]);
  const activeLevel = project.measure_level ?? recommended;
  const profiles = (controller.profiles as Record<string, { supply: number; extract: number }> | undefined) ?? {};
  const activeProfile = activeLevel ? profiles[String(activeLevel)] ?? null : null;

  const setMeta = (patch: Partial<BalancingMeta>) => {
    setProject(prev => ({ ...prev, meta: { ...prev.meta, ...patch } }));
  };

  const setRoom = (id: string, patch: Partial<BalancingRoom>) => {
    setProject(prev => ({
      ...prev,
      rooms: prev.rooms.map(r => (r.id === id ? { ...r, ...patch } : r)),
    }));
  };

  const setRoomType = (id: string, type: BalancingRoomType) => {
    const info = ROOM_TYPES[type];
    setRoom(id, { type, supply: info.supply, extract: info.extract });
  };

  const addRoom = (type: BalancingRoomType) => {
    const defaultHeight = project.rooms.at(-1)?.height ?? 2.5;
    setProject(prev => ({ ...prev, rooms: [...prev.rooms, createRoom(type, defaultHeight)] }));
  };

  const removeRoom = (id: string) => {
    setProject(prev => ({ ...prev, rooms: prev.rooms.filter(r => r.id !== id) }));
  };

  const saveProject = async (quiet = false): Promise<boolean> => {
    setBusy(true);
    setError("");
    if (!quiet) setNotice("");
    try {
      const res = await postJson<{ project?: BalancingProject; reports?: ReportSummary[] }>("/api/balancing/project", project, csrf);
      const next = normalizeProject(res.project ?? project);
      setProject(next);
      setSavedSnapshot(JSON.stringify(next));
      if (Array.isArray(res.reports)) setReports(res.reports);
      if (!quiet) setNotice("Indreguleringen er gemt på Pi'en.");
      return true;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kunne ikke gemme indreguleringen.");
      return false;
    } finally {
      setBusy(false);
    }
  };

  const currentReport: SavedReport = useMemo(() => {
    const { rooms: calcRooms, warnings, ...summary } = result;
    return {
      meta: project.meta,
      level: activeLevel,
      profile: activeProfile,
      summary,
      warnings,
      verdict: result.verdict,
      rooms: calcRooms.map(r => ({
        name: r.room.name,
        type: r.room.type,
        area: r.room.area,
        height: r.room.height,
        supply: r.room.supply,
        extract: r.room.extract,
        designSupply: r.designSupply,
        designExtract: r.designExtract,
        measured_supply: r.room.measured_supply,
        measured_extract: r.room.measured_extract,
        valve_supply: r.room.valve_supply,
        valve_extract: r.room.valve_extract,
        supplyDeviation: r.supplyDeviation,
        extractDeviation: r.extractDeviation,
        supplyStatus: r.supplyStatus,
        extractStatus: r.extractStatus,
        note: r.room.note,
      })),
    };
  }, [result, project.meta, activeLevel, activeProfile]);

  const handleSaveReport = async () => {
    if (dirty && !(await saveProject(true))) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const res = await postJson<{ reports?: ReportSummary[] }>("/api/balancing/report", currentReport, csrf);
      if (Array.isArray(res.reports)) setReports(res.reports);
      setNotice("Rapporten er gemt på Pi'en.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kunne ikke gemme rapporten.");
    } finally {
      setBusy(false);
    }
  };

  const handleOpenReport = async (id: string) => {
    setError("");
    try {
      const rep = await fetchJson<SavedReport>(`/api/balancing/report?id=${encodeURIComponent(id)}`);
      setOpenReport(rep);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kunne ikke hente rapporten.");
    }
  };

  const handleDeleteReport = async (id: string) => {
    if (!window.confirm("Slet den gemte rapport?")) return;
    setError("");
    try {
      const res = await postJson<{ reports?: ReportSummary[] }>("/api/balancing/report/delete", { id }, csrf);
      setReports(Array.isArray(res.reports) ? res.reports : []);
      if (openReport?.id === id) setOpenReport(null);
      setNotice("Rapporten er slettet.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kunne ikke slette rapporten.");
    }
  };

  const displayedReport = openReport ?? currentReport;

  return (
    <div className="panel-stack">
      <nav className="step-tabs no-print" aria-label="Indreguleringstrin">
        {STEPS.map(item => {
          const Icon = item.icon;
          return (
            <button
              key={item.id}
              type="button"
              className={`step-tab${step === item.id ? " active" : ""}`}
              aria-current={step === item.id ? "step" : undefined}
              onClick={() => {
                setStep(item.id);
                setOpenReport(null);
              }}
            >
              <Icon size={18} />
              <span className="step-tab-text">
                <strong>{item.title}</strong>
                <small>{item.lead}</small>
              </span>
            </button>
          );
        })}
      </nav>

      {error && (
        <div className="panel-alert is-error no-print" role="alert">
          {error}
        </div>
      )}
      {notice && !error && (
        <div className="panel-alert is-ok no-print" role="status">
          {notice}
        </div>
      )}

      {loading ? (
        <article className="s-card">
          <span className="inline-notice">Henter indreguleringsprojekt…</span>
        </article>
      ) : (
        <>
          {step === "rooms" && (
            <div className="panel-stack">
              <article className="s-card">
                <div className="s-card-head">
                  <div>
                    <h3>Anlægsoplysninger</h3>
                    <p>Stamdata der gemmes i projektet og kommer med på den endelige rapport.</p>
                  </div>
                </div>
                <div className="form-grid">
                  <div className="field">
                    <label htmlFor="bal-site">Anlæg / sted</label>
                    <input
                      id="bal-site"
                      type="text"
                      maxLength={120}
                      placeholder="Fx Familien Hansen"
                      value={project.meta.site}
                      onChange={e => setMeta({ site: e.target.value })}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="bal-address">Adresse</label>
                    <input
                      id="bal-address"
                      type="text"
                      maxLength={120}
                      value={project.meta.address}
                      onChange={e => setMeta({ address: e.target.value })}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="bal-tech">Tekniker</label>
                    <input
                      id="bal-tech"
                      type="text"
                      maxLength={120}
                      value={project.meta.technician}
                      onChange={e => setMeta({ technician: e.target.value })}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="bal-company">Firma</label>
                    <input
                      id="bal-company"
                      type="text"
                      maxLength={120}
                      value={project.meta.company}
                      onChange={e => setMeta({ company: e.target.value })}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="bal-instrument">Måleinstrument</label>
                    <input
                      id="bal-instrument"
                      type="text"
                      maxLength={120}
                      placeholder="Fx flowmåler, model &amp; kalibrering"
                      value={project.meta.instrument}
                      onChange={e => setMeta({ instrument: e.target.value })}
                    />
                  </div>
                </div>
              </article>

              <article className="s-card">
                <div className="s-card-head">
                  <div>
                    <h3>Husets rum</h3>
                    <p>Indtast alle opvarmede rum (m² og loftshøjde) samt om de har indblæsning og/eller udsugning.</p>
                  </div>
                  <span className="chip">
                    <strong>{fmt(result.area)}</strong> m² · <strong>{fmt(result.volume, 0)}</strong> m³
                  </span>
                </div>

                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Navn</th>
                        <th>Type</th>
                        <th>Areal (m²)</th>
                        <th>Loft (m)</th>
                        <th className="cell-center">Indblæsning</th>
                        <th className="cell-center">Udsugning</th>
                        <th className="cell-actions">Fjern</th>
                      </tr>
                    </thead>
                    <tbody>
                      {project.rooms.length === 0 ? (
                        <tr>
                          <td colSpan={7}>Ingen rum tilføjet endnu. Brug knapperne herunder for at tilføje rum.</td>
                        </tr>
                      ) : (
                        project.rooms.map(room => (
                          <tr key={room.id}>
                            <td>
                              <input
                                type="text"
                                className="table-input"
                                aria-label="Rumnavn"
                                maxLength={60}
                                value={room.name}
                                onChange={e => setRoom(room.id, { name: e.target.value })}
                              />
                            </td>
                            <td>
                              <select
                                className="table-select"
                                aria-label={`${room.name} rumtype`}
                                value={room.type}
                                onChange={e => setRoomType(room.id, e.target.value as BalancingRoomType)}
                              >
                                {(Object.keys(ROOM_TYPES) as BalancingRoomType[]).map(t => (
                                  <option key={t} value={t}>
                                    {ROOM_TYPES[t].label}
                                  </option>
                                ))}
                              </select>
                            </td>
                            <td>
                              <input
                                type="number"
                                className="table-input table-input-sm"
                                aria-label={`${room.name} areal`}
                                min={0.5}
                                max={500}
                                step={0.5}
                                value={room.area}
                                onChange={e => setRoom(room.id, { area: parseDecimal(e.target.value) ?? 0 })}
                              />
                            </td>
                            <td>
                              <input
                                type="number"
                                className="table-input table-input-sm"
                                aria-label={`${room.name} loftshøjde`}
                                min={1.8}
                                max={6}
                                step={0.05}
                                value={room.height}
                                onChange={e => setRoom(room.id, { height: parseDecimal(e.target.value) ?? 2.5 })}
                              />
                            </td>
                            <td className="cell-center">
                              <input
                                type="checkbox"
                                aria-label={`${room.name} indblæsning`}
                                checked={room.supply}
                                onChange={e => setRoom(room.id, { supply: e.target.checked })}
                              />
                            </td>
                            <td className="cell-center">
                              <input
                                type="checkbox"
                                aria-label={`${room.name} udsugning`}
                                checked={room.extract}
                                onChange={e => setRoom(room.id, { extract: e.target.checked })}
                              />
                            </td>
                            <td className="cell-actions">
                              <button
                                type="button"
                                className="btn-danger-outline"
                                aria-label={`Fjern ${room.name}`}
                                onClick={() => removeRoom(room.id)}
                              >
                                <Trash2 size={14} />
                              </button>
                            </td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>

                <div className="balancing-add-row">
                  <span>Tilføj rum:</span>
                  {(Object.keys(ROOM_TYPES) as BalancingRoomType[]).map(type => (
                    <button key={type} type="button" className="btn-secondary btn-sm" onClick={() => addRoom(type)}>
                      <Plus size={13} /> {ROOM_TYPES[type].label}
                    </button>
                  ))}
                </div>

                <div className="panel-actions">
                  <button type="button" className="btn-primary" disabled={busy} onClick={() => void saveProject()}>
                    <Save size={14} /> {busy ? "Gemmer…" : "Gem projekt"}
                  </button>
                  <button type="button" className="btn-secondary" onClick={() => setStep("design")}>
                    <Calculator size={14} /> Se BR18-beregning
                  </button>
                </div>
              </article>
            </div>
          )}

          {step === "design" && (
            <article className="s-card">
              <div className="s-card-head">
                <div>
                  <h3>BR18-beregning</h3>
                  <p>
                    Udsugning sikrer vådrumsminimum (køkken 20 l/s, bad 15 l/s, toilet/bryggers 10 l/s); indblæsning balanceres efter areal (min. 0,3 l/s pr. m²).
                  </p>
                </div>
              </div>

              <div className="summary-grid">
                <div className="summary-tile">
                  <span>Samlet areal &amp; volumen</span>
                  <strong>{fmt(result.area)} m²</strong>
                  <small>{fmt(result.volume, 0)} m³ · luftskifte {fmt(result.airChanges, 2)} /h</small>
                </div>
                <div className="summary-tile">
                  <span>Krav indblæsning</span>
                  <strong>{fmt(result.supplyTotal)} l/s</strong>
                  <small>{fmt(result.supplyTotal * LS_TO_M3H, 0)} m³/h · arealmin. {fmt(result.areaRequirement)} l/s</small>
                </div>
                <div className="summary-tile">
                  <span>Krav udsugning</span>
                  <strong>{fmt(result.extractTotal)} l/s</strong>
                  <small>{fmt(result.extractTotal * LS_TO_M3H, 0)} m³/h · vådrum {fmt(result.wetRequirement, 0)} l/s</small>
                </div>
                <div className="summary-tile is-accent">
                  <span>Anbefalet grundtrin</span>
                  <strong>{recommended ? `Trin ${recommended}` : "—"}</strong>
                  <small>
                    {recommended && airflowLevels?.[String(recommended)]
                      ? `ca. ${fmt(airflowLevels[String(recommended)].supply_m3h, 0)} / ${fmt(airflowLevels[String(recommended)].extract_m3h, 0)} m³/h`
                      : "Afhænger af anlæggets trinplan"}
                  </small>
                </div>
              </div>

              {result.warnings.length > 0 && (
                <div className="panel-alert is-warn" role="status">
                  <div>
                    {result.warnings.map(w => (
                      <div key={w}>{w}</div>
                    ))}
                  </div>
                </div>
              )}

              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Rum</th>
                      <th>Type</th>
                      <th className="cell-num">Areal (m²)</th>
                      <th className="cell-num">Indblæsning (l/s)</th>
                      <th className="cell-num">Indblæsning (m³/h)</th>
                      <th className="cell-num">Udsugning (l/s)</th>
                      <th className="cell-num">Udsugning (m³/h)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.rooms.map(r => (
                      <tr key={r.room.id}>
                        <td><strong>{r.room.name}</strong></td>
                        <td>{ROOM_TYPES[r.room.type]?.label ?? r.room.type}</td>
                        <td className="cell-num">{fmt(r.room.area)}</td>
                        <td className="cell-num">{r.room.supply ? fmt(r.designSupply) : "—"}</td>
                        <td className="cell-num">{r.room.supply ? fmt(r.designSupply * LS_TO_M3H, 0) : "—"}</td>
                        <td className="cell-num">{r.room.extract ? fmt(r.designExtract) : "—"}</td>
                        <td className="cell-num">{r.room.extract ? fmt(r.designExtract * LS_TO_M3H, 0) : "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                  <tfoot>
                    <tr>
                      <td colSpan={2}>I alt</td>
                      <td className="cell-num">{fmt(result.area)}</td>
                      <td className="cell-num">{fmt(result.supplyTotal)}</td>
                      <td className="cell-num">{fmt(result.supplyTotal * LS_TO_M3H, 0)}</td>
                      <td className="cell-num">{fmt(result.extractTotal)}</td>
                      <td className="cell-num">{fmt(result.extractTotal * LS_TO_M3H, 0)}</td>
                    </tr>
                  </tfoot>
                </table>
              </div>

              <div className="panel-actions">
                <button type="button" className="btn-primary" onClick={() => setStep("measure")}>
                  <Gauge size={14} /> Videre til måling
                </button>
              </div>
            </article>
          )}

          {step === "measure" && (
            <article className="s-card">
              <div className="s-card-head">
                <div>
                  <h3>Måling ved ventiler</h3>
                  <p>Indtast målt luftmængde (l/s) og ventilindstilling. Afvigelse inden for ±10 % er godkendt.</p>
                </div>
                <span className={verdictBadgeClass(result.verdict)}>{result.verdict}</span>
              </div>

              <div className="panel-toolbar">
                <div className="field">
                  <label htmlFor="bal-measure-level">Måletrin</label>
                  <select
                    id="bal-measure-level"
                    value={activeLevel ?? ""}
                    onChange={e =>
                      setProject(prev => ({
                        ...prev,
                        measure_level: e.target.value ? Number(e.target.value) : null,
                      }))
                    }
                  >
                    {getFanLevels(controller).map(lvl => (
                      <option key={lvl} value={lvl}>
                        Trin {lvl}
                        {lvl === recommended ? " (anbefalet)" : ""}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="panel-toolbar-meta">
                  {activeProfile && (
                    <span className="chip">
                      Profil: indblæsning <strong>{activeProfile.supply}%</strong> · udsugning <strong>{activeProfile.extract}%</strong>
                    </span>
                  )}
                  <span className="chip">
                    Drift: <strong>{str(controller.mode, "—")}</strong> (trin {str(controller.effective_level, "—")})
                  </span>
                </div>
              </div>

              <div className="summary-grid">
                <div className="summary-tile">
                  <span>Målt indblæsning</span>
                  <strong>{fmt(result.measuredSupply)} l/s</strong>
                  <small>Krav {fmt(result.supplyTotal)} l/s</small>
                </div>
                <div className="summary-tile">
                  <span>Målt udsugning</span>
                  <strong>{fmt(result.measuredExtract)} l/s</strong>
                  <small>Krav {fmt(result.extractTotal)} l/s</small>
                </div>
                <div className="summary-tile">
                  <span>Balance (udsugning vs. ind)</span>
                  <strong>
                    {result.measuredSupply && result.measuredExtract !== null
                      ? formatPct(((result.measuredExtract - result.measuredSupply) / result.measuredSupply) * 100)
                      : "—"}
                  </strong>
                  <small>Mål: ca. +{fmt(result.extractExcess, 0)} %</small>
                </div>
                <div className="summary-tile">
                  <span>Samlet vurdering</span>
                  <strong>{result.verdict}</strong>
                  <small>±10 % OK · ±20 % Justér</small>
                </div>
              </div>

              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Rum</th>
                      <th className="cell-num">Ind krav</th>
                      <th>Ind målt (l/s)</th>
                      <th>Ventil (ind)</th>
                      <th>Status (ind)</th>
                      <th className="cell-num">Ud krav</th>
                      <th>Ud målt (l/s)</th>
                      <th>Ventil (ud)</th>
                      <th>Status (ud)</th>
                      <th>Note</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.rooms
                      .filter(r => r.room.supply || r.room.extract)
                      .map(r => (
                        <tr key={r.room.id}>
                          <td><strong>{r.room.name}</strong></td>
                          {r.room.supply ? (
                            <>
                              <td className="cell-num">{fmt(r.designSupply)}</td>
                              <td>
                                <input
                                  type="number"
                                  className="table-input table-input-sm"
                                  aria-label={`${r.room.name} målt indblæsning`}
                                  min={0}
                                  max={500}
                                  step={0.1}
                                  placeholder="l/s"
                                  value={r.room.measured_supply ?? ""}
                                  onChange={e => setRoom(r.room.id, { measured_supply: parseDecimal(e.target.value) })}
                                />
                              </td>
                              <td>
                                <input
                                  type="text"
                                  className="table-input table-input-sm"
                                  aria-label={`${r.room.name} ventil indblæsning`}
                                  maxLength={40}
                                  placeholder="fx 4 omg."
                                  value={r.room.valve_supply}
                                  onChange={e => setRoom(r.room.id, { valve_supply: e.target.value })}
                                />
                              </td>
                              <td>
                                <span className={badgeClass(r.supplyStatus)}>
                                  {STATUS_LABELS[r.supplyStatus]}
                                  {r.supplyDeviation !== null ? ` ${formatPct(r.supplyDeviation)}` : ""}
                                </span>
                              </td>
                            </>
                          ) : (
                            <td colSpan={4}>—</td>
                          )}

                          {r.room.extract ? (
                            <>
                              <td className="cell-num">{fmt(r.designExtract)}</td>
                              <td>
                                <input
                                  type="number"
                                  className="table-input table-input-sm"
                                  aria-label={`${r.room.name} målt udsugning`}
                                  min={0}
                                  max={500}
                                  step={0.1}
                                  placeholder="l/s"
                                  value={r.room.measured_extract ?? ""}
                                  onChange={e => setRoom(r.room.id, { measured_extract: parseDecimal(e.target.value) })}
                                />
                              </td>
                              <td>
                                <input
                                  type="text"
                                  className="table-input table-input-sm"
                                  aria-label={`${r.room.name} ventil udsugning`}
                                  maxLength={40}
                                  placeholder="fx 3 omg."
                                  value={r.room.valve_extract}
                                  onChange={e => setRoom(r.room.id, { valve_extract: e.target.value })}
                                />
                              </td>
                              <td>
                                <span className={badgeClass(r.extractStatus)}>
                                  {STATUS_LABELS[r.extractStatus]}
                                  {r.extractDeviation !== null ? ` ${formatPct(r.extractDeviation)}` : ""}
                                </span>
                              </td>
                            </>
                          ) : (
                            <td colSpan={4}>—</td>
                          )}

                          <td>
                            <input
                              type="text"
                              className="table-input"
                              aria-label={`${r.room.name} note`}
                              maxLength={120}
                              value={r.room.note}
                              onChange={e => setRoom(r.room.id, { note: e.target.value })}
                            />
                          </td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>

              <div className="panel-actions">
                <button type="button" className="btn-primary" disabled={busy} onClick={() => void saveProject()}>
                  <Save size={14} /> {busy ? "Gemmer…" : "Gem målinger"}
                </button>
                <button type="button" className="btn-secondary" onClick={() => setStep("report")}>
                  <FileText size={14} /> Gå til rapport
                </button>
              </div>
            </article>
          )}

          {step === "report" && (
            <div className="panel-stack">
              <article className="s-card no-print">
                <div className="s-card-head">
                  <div>
                    <h3>Rapport &amp; udskrift</h3>
                    <p>Gem den aktuelle indreguleringsrapport på Pi&apos;en eller udskriv til PDF.</p>
                  </div>
                </div>
                <div className="form-grid">
                  <div className="field">
                    <label htmlFor="bal-owner">Ejer</label>
                    <input
                      id="bal-owner"
                      type="text"
                      maxLength={120}
                      value={project.meta.owner}
                      onChange={e => setMeta({ owner: e.target.value })}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="bal-notes">Bemærkninger til rapport</label>
                    <textarea
                      id="bal-notes"
                      maxLength={2000}
                      value={project.meta.notes}
                      onChange={e => setMeta({ notes: e.target.value })}
                    />
                  </div>
                </div>
                <div className="panel-actions">
                  <button type="button" className="btn-primary" onClick={() => window.print()}>
                    <Printer size={14} /> Udskriv / gem som PDF
                  </button>
                  <button type="button" className="btn-secondary" disabled={busy} onClick={() => void handleSaveReport()}>
                    <Save size={14} /> Gem rapport på Pi
                  </button>
                  {openReport && (
                    <button type="button" className="btn-ghost" onClick={() => setOpenReport(null)}>
                      Vis aktuel rapport
                    </button>
                  )}
                </div>
              </article>

              <article className="s-card report-sheet">
                <div className="report-head">
                  <div>
                    <span className="report-eyebrow">Indreguleringsrapport · ventilation</span>
                    <h2>{displayedReport.meta.site || "Ventilationsanlæg"}</h2>
                    <p>
                      {[displayedReport.meta.address, displayedReport.meta.owner && `Ejer: ${displayedReport.meta.owner}`]
                        .filter(Boolean)
                        .join(" · ") || "Adresse ikke udfyldt"}
                    </p>
                  </div>
                  <span className={verdictBadgeClass(displayedReport.verdict)}>{displayedReport.verdict}</span>
                </div>

                <dl className="report-facts">
                  <div>
                    <dt>Dato</dt>
                    <dd>
                      {new Date((displayedReport.created_at ?? Date.now() / 1000) * 1000).toLocaleDateString("da-DK", {
                        day: "2-digit",
                        month: "long",
                        year: "numeric",
                      })}
                    </dd>
                  </div>
                  <div>
                    <dt>Tekniker</dt>
                    <dd>
                      {displayedReport.meta.technician || displayedReport.created_by || "—"}
                      {displayedReport.meta.company ? ` · ${displayedReport.meta.company}` : ""}
                    </dd>
                  </div>
                  <div>
                    <dt>Måleinstrument</dt>
                    <dd>{displayedReport.meta.instrument || "—"}</dd>
                  </div>
                  <div>
                    <dt>Måletrin</dt>
                    <dd>
                      {displayedReport.level ? `Trin ${displayedReport.level}` : "—"}
                      {displayedReport.profile
                        ? ` · ind ${displayedReport.profile.supply}% / ud ${displayedReport.profile.extract}%`
                        : ""}
                    </dd>
                  </div>
                </dl>

                <div className="summary-grid">
                  <div className="summary-tile">
                    <span>Opvarmet areal</span>
                    <strong>{fmt(displayedReport.summary.area)} m²</strong>
                    <small>Volumen {fmt(displayedReport.summary.volume, 0)} m³</small>
                  </div>
                  <div className="summary-tile">
                    <span>Indblæsning (målt / krav)</span>
                    <strong>{fmt(displayedReport.summary.measuredSupply)} / {fmt(displayedReport.summary.supplyTotal)} l/s</strong>
                    <small>{fmt(displayedReport.summary.supplyTotal * LS_TO_M3H, 0)} m³/h krav</small>
                  </div>
                  <div className="summary-tile">
                    <span>Udsugning (målt / krav)</span>
                    <strong>{fmt(displayedReport.summary.measuredExtract)} / {fmt(displayedReport.summary.extractTotal)} l/s</strong>
                    <small>{fmt(displayedReport.summary.extractTotal * LS_TO_M3H, 0)} m³/h krav</small>
                  </div>
                  <div className="summary-tile">
                    <span>Luftskifte</span>
                    <strong>{fmt(displayedReport.summary.measuredAirChanges ?? displayedReport.summary.airChanges, 2)} /h</strong>
                    <small>{displayedReport.summary.measuredAirChanges !== null ? "Målt" : "Beregnet"}</small>
                  </div>
                </div>

                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Rum</th>
                        <th>Type</th>
                        <th className="cell-num">m²</th>
                        <th className="cell-num">Ind krav</th>
                        <th className="cell-num">Ind målt</th>
                        <th>Ventil</th>
                        <th>Afv.</th>
                        <th className="cell-num">Ud krav</th>
                        <th className="cell-num">Ud målt</th>
                        <th>Ventil</th>
                        <th>Afv.</th>
                      </tr>
                    </thead>
                    <tbody>
                      {displayedReport.rooms.map((r, idx) => (
                        <tr key={`${r.name}-${idx}`}>
                          <td><strong>{r.name}</strong></td>
                          <td>{ROOM_TYPES[r.type]?.label ?? r.type}</td>
                          <td className="cell-num">{fmt(r.area)}</td>
                          <td className="cell-num">{r.supply ? fmt(r.designSupply) : "—"}</td>
                          <td className="cell-num">{r.supply ? fmt(r.measured_supply) : "—"}</td>
                          <td>{r.supply ? r.valve_supply || "—" : "—"}</td>
                          <td>
                            {r.supply ? (
                              <span className={badgeClass(r.supplyStatus)}>{formatPct(r.supplyDeviation)}</span>
                            ) : (
                              "—"
                            )}
                          </td>
                          <td className="cell-num">{r.extract ? fmt(r.designExtract) : "—"}</td>
                          <td className="cell-num">{r.extract ? fmt(r.measured_extract) : "—"}</td>
                          <td>{r.extract ? r.valve_extract || "—" : "—"}</td>
                          <td>
                            {r.extract ? (
                              <span className={badgeClass(r.extractStatus)}>{formatPct(r.extractDeviation)}</span>
                            ) : (
                              "—"
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                    <tfoot>
                      <tr>
                        <td colSpan={3}>I alt</td>
                        <td className="cell-num">{fmt(displayedReport.summary.supplyTotal)}</td>
                        <td className="cell-num">{fmt(displayedReport.summary.measuredSupply)}</td>
                        <td colSpan={2} />
                        <td className="cell-num">{fmt(displayedReport.summary.extractTotal)}</td>
                        <td className="cell-num">{fmt(displayedReport.summary.measuredExtract)}</td>
                        <td colSpan={2} />
                      </tr>
                    </tfoot>
                  </table>
                </div>

                {displayedReport.meta.notes && (
                  <p className="report-basis">
                    <strong>Bemærkninger:</strong> {displayedReport.meta.notes}
                  </p>
                )}

                <p className="report-basis">
                  Krav efter BR18 §447: udeluft mindst 0,3 l/s pr. m² opvarmet etageareal; udsugning mindst 20 l/s fra køkken, 15 l/s fra bad og 10 l/s fra separat toilet og bryggers. Tolerance ±{TOLERANCE_OK} % godkendt, ±{TOLERANCE_WARN} % bemærkning.
                </p>

                <div className="report-signatures">
                  <div>Tekniker{displayedReport.meta.technician ? `: ${displayedReport.meta.technician}` : ""}</div>
                  <div>Ejer{displayedReport.meta.owner ? `: ${displayedReport.meta.owner}` : ""}</div>
                </div>
              </article>

              {reports.length > 0 && (
                <article className="s-card no-print">
                  <div className="s-card-head">
                    <div>
                      <h3>Gemte rapporter på Pi</h3>
                      <p>Tidligere indreguleringsrapporter, nyeste først.</p>
                    </div>
                    <ClipboardList size={18} />
                  </div>
                  <div className="table-wrap">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>Dato</th>
                          <th>Anlæg / sted</th>
                          <th>Trin</th>
                          <th>Resultat</th>
                          <th>Af</th>
                          <th className="cell-actions">Handling</th>
                        </tr>
                      </thead>
                      <tbody>
                        {reports.map(r => (
                          <tr key={r.id}>
                            <td>
                              {new Date(r.created_at * 1000).toLocaleString("da-DK", {
                                dateStyle: "short",
                                timeStyle: "short",
                              })}
                            </td>
                            <td>{r.site || "—"}</td>
                            <td>{r.level ?? "—"}</td>
                            <td>
                              <span className={verdictBadgeClass(r.verdict || "")}>{r.verdict || "—"}</span>
                            </td>
                            <td>{r.created_by || "—"}</td>
                            <td className="cell-actions">
                              <span className="action-icon-row">
                                <button
                                  type="button"
                                  className="btn-secondary btn-sm"
                                  onClick={() => void handleOpenReport(r.id)}
                                >
                                  Vis
                                </button>
                                <button
                                  type="button"
                                  className="btn-danger-outline"
                                  aria-label="Slet rapport"
                                  onClick={() => void handleDeleteReport(r.id)}
                                >
                                  <Trash2 size={14} />
                                </button>
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </article>
              )}
            </div>
          )}
        </>
      )}

      {dirty && (
        <div className="save-bar no-print" role="region" aria-label="Ikke-gemt indregulering">
          <div className="save-bar-info">
            <strong>Indreguleringen har ændringer, der ikke er gemt</strong>
            <span>Gem projektet på Pi&apos;en, så rum og målinger bevares.</span>
          </div>
          <div className="save-bar-actions">
            <button
              type="button"
              className="btn-secondary"
              disabled={busy}
              onClick={() => {
                setProject(JSON.parse(savedSnapshot) as BalancingProject);
                setError("");
                setNotice("");
              }}
            >
              <RotateCcw size={14} /> Fortryd
            </button>
            <button type="button" className="btn-primary" disabled={busy} onClick={() => void saveProject()}>
              <Save size={14} /> {busy ? "Gemmer…" : "Gem projekt"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
