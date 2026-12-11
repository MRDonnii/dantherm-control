import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Flame, Gauge, RefreshCw, Sparkles } from "lucide-react";
import { fetchJson, postJson } from "../api";
import { fmt, fmtInt, fmtTemp, fmtValve, num, relearnInfo, str, valveInfo, type Dict } from "../types";
import { ValveGauge } from "./ValveGauge";
import { ModelProgressLine } from "./ModelProgressLine";
import { hardwareProfile } from "../hardware";
import { ValveDetails, ValveTakeoverNotice } from "./ValveStatus";

interface PerformanceRow {
  algorithm: string;
  label?: string;
  minutes?: number | null;
  measured_minutes?: number | null;
  enough?: boolean;
  mean_error?: number | null;
  mean_abs_error?: number | null;
  air_min?: number | null;
  under_floor_percent?: number | null;
  level_changes_per_hour?: number | null;
  safety_minutes?: number | null;
}

interface PerformanceBucket {
  algorithms?: PerformanceRow[];
  compare?: boolean;
}

interface RefitInfo {
  at?: number | null;
  prior_rmse?: number | null;
  fitted_rmse?: number | null;
  accepted?: number | null;
}

interface AfterheatModel {
  state?: string | null;
  step_k_now?: (number | null)[] | null;
  tau_up_s?: number | null;
  tau_down_s?: number | null;
  dead_s?: number | null;
  learned_minutes?: number | null;
  samples?: number | null;
  prediction_error_k?: number | null;
  refits?: number | null;
  refit_attempts?: number | null;
  refit_last?: RefitInfo | null;
  algorithms?: Record<string, Dict> | null;
  /** Sidste "Lær forfra" (sekunder siden 1970) og hvorfor: "owner" eller "basis changed" (1.14.0-beta.19). */
  relearn_at?: number | null;
  relearn_reason?: string | null;
}

const RELEARN_CONFIRM =
  "Lær forfra?\n\nPi'en glemmer, hvad den har lært om eftervarmefladen, og begynder forfra med at lære. " +
  "Brug det, når målingen af luften er ændret, fx en ny føler eller en ny korrektion af T2. " +
  "De første par timer styrer den lidt mere forsigtigt. Styringen fortsætter hele tiden.";

interface PilotLearned {
  step_k?: (number | null)[];
  steps_measured?: number | null;
  fall_overrun_s?: Record<string, number | null>;
}

interface AlgorithmNow extends Dict {
  afterheat_control_reason?: string | null;
  afterheat_level?: number | null;
  afterheat_level_target?: number | null;
  afterheat_level_wanted?: number | null;
  afterheat_target?: number | null;
  afterheat_algorithm_active?: string | null;
  afterheat_algorithm_wanted?: number | null;
  afterheat_algorithm_why?: string | null;
  afterheat_algorithm_state?: string | null;
  afterheat_safety_override?: number | null;
  afterheat_model?: AfterheatModel | null;
  afterheat_pilot_learned?: PilotLearned | null;
  heating_coil_after_temperature?: number | null;
  actual_supply_air_temperature?: number | null;
}

interface AlgorithmReport {
  now?: AlgorithmNow;
  performance?: Record<string, PerformanceBucket>;
  algorithms?: { key: string; label: string; help?: string }[];
  overrides?: Record<string, string>;
}

interface ScaleLevel {
  level: number;
  valve_percent: number;
  minutes: number;
  air: number | null;
  lift: number | null;
  step_k: number | null;
  flow_temperature: number | null;
  return_temperature: number | null;
}

interface ScaleFanGroup {
  fan_percent: number;
  minutes: number;
  levels: ScaleLevel[];
}

interface ScaleResponse {
  hours: number;
  settle_minutes: number;
  min_points: number;
  before_source: string | null;
  fans: ScaleFanGroup[];
}

type PerfRange = "1h" | "24h" | "7d";
type ScaleHours = 72 | 168;

const ALGO_LABELS: Record<string, string> = {
  standard: "Standard (Pi-pilot)",
  mpc: "Forudseende (MPC)",
  mpc_simple: "Forudseende enkel",
  pid: "Klassisk regulator (PID)",
  tpi: "Tidsdeling (TPI)",
  heat_power: "Varmeeffekt",
};

const MODEL_STATE_BADGE: Record<string, { label: string; tone: string }> = {
  ready: { label: "Klar", tone: "ok" },
  learning: { label: "Lærer stadig", tone: "warn" },
  uncertain: { label: "Usikker", tone: "warn" },
};

const SCALE_SOURCES: Record<string, string> = {
  measured: "målt før fladen (T2)",
  estimated: "anslået ud fra T1, T3 og T4",
  mixed: "blandet (T2 og T1/T3/T4)",
};

const PERF_RANGES: { id: PerfRange; label: string }[] = [
  { id: "1h", label: "1 time" },
  { id: "24h", label: "24 timer" },
  { id: "7d", label: "7 dage" },
];

const SCALE_PERIODS: { hours: ScaleHours; label: string }[] = [
  { hours: 72, label: "72 timer" },
  { hours: 168, label: "168 timer" },
];

function algoDisplay(key: string | null | undefined, custom?: { key: string; label: string }[], shellyDrives = false): string {
  if (!key) return shellyDrives ? "Shelly styrer" : "HAC1 styrer selv";
  const found = custom?.find(item => item.key === key);
  return found?.label ?? ALGO_LABELS[key] ?? key;
}

function fmtSigned(value: unknown, digits = 2, unit = ""): string {
  const n = num(value);
  if (n === null) return "—";
  const sign = n > 0 ? "+" : n < 0 ? "−" : "";
  const formatted = Math.abs(n).toLocaleString("da-DK", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
  return unit ? `${sign}${formatted} ${unit}` : `${sign}${formatted}`;
}

function fmtDurationSec(sec: unknown): string {
  const n = num(sec);
  if (n === null) return "—";
  if (n >= 120) return `ca. ${Math.round(n / 60).toLocaleString("da-DK")} min`;
  return `${Math.round(n).toLocaleString("da-DK")} s`;
}

function fmtClock(ts: unknown): string {
  const n = num(ts);
  if (n === null) return "—";
  return new Date(n * 1000).toLocaleString("da-DK", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function AfterheatControlPanel({
  controller,
  csrf,
  onUpdated,
}: {
  controller: Dict;
  csrf?: string | null;
  onUpdated?: (next?: Dict) => void;
}) {
  const [relearnBusy, setRelearnBusy] = useState(false);
  const [relearnError, setRelearnError] = useState("");
  const [report, setReport] = useState<AlgorithmReport | null>(null);
  const [algoLoading, setAlgoLoading] = useState(true);
  const [algoError, setAlgoError] = useState("");

  const [scaleHours, setScaleHours] = useState<ScaleHours>(72);
  const [scale, setScale] = useState<ScaleResponse | null>(null);
  const [scaleLoading, setScaleLoading] = useState(true);
  const [scaleError, setScaleError] = useState("");

  const [perfRange, setPerfRange] = useState<PerfRange>("24h");

  const loadAlgorithm = useCallback(async () => {
    setAlgoLoading(true);
    setAlgoError("");
    try {
      const data = await fetchJson<AlgorithmReport>("/api/afterheat/algorithm", 15000);
      setReport(data);
    } catch (err) {
      setAlgoError(err instanceof Error ? err.message : "Kunne ikke hente eftervarmestyring.");
    } finally {
      setAlgoLoading(false);
    }
  }, []);

  const relearn = async () => {
    if (!window.confirm(RELEARN_CONFIRM)) return;
    setRelearnBusy(true);
    setRelearnError("");
    try {
      const res = await postJson<Dict>("/api/controller/config", { afterheat_model_relearn: true }, csrf);
      onUpdated?.(res);
      window.setTimeout(() => void loadAlgorithm(), 4000);
    } catch (err) {
      setRelearnError(err instanceof Error ? err.message : "Kunne ikke starte forfra");
    } finally {
      setRelearnBusy(false);
    }
  };

  const loadScale = useCallback(async (hours: ScaleHours) => {
    setScaleLoading(true);
    setScaleError("");
    try {
      const data = await fetchJson<ScaleResponse>(`/api/afterheat/scale?hours=${hours}`, 15000);
      setScale(data);
    } catch (err) {
      setScale(null);
      setScaleError(err instanceof Error ? err.message : "Kunne ikke hente trinskala.");
    } finally {
      setScaleLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAlgorithm();
  }, [loadAlgorithm]);

  useEffect(() => {
    void loadScale(scaleHours);
  }, [loadScale, scaleHours]);

  const now = report?.now;
  const activeAlgoKey = str(controller.afterheat_algorithm_active ?? now?.afterheat_algorithm_active) || null;
  const wantedLevel = num(controller.afterheat_algorithm_wanted ?? now?.afterheat_algorithm_wanted ?? controller.afterheat_level_wanted ?? now?.afterheat_level_wanted);
  const currentLevel = num(controller.afterheat_level ?? now?.afterheat_level);
  const valveSrc = { ...(now ?? {}), ...controller } as Dict;
  const valveNow = valveInfo(valveSrc);
  const hw = hardwareProfile(controller);
  const targetTemp = num(controller.afterheat_target ?? now?.afterheat_target);
  // The air the control steers by (own 1-Wire sensor when chosen, else HAC1's T2AH).
  const coilTemp = num(controller.actual_supply_air_temperature ?? now?.actual_supply_air_temperature ??
    controller.heating_coil_after_temperature ?? now?.heating_coil_after_temperature);
  const reason = str(controller.afterheat_control_reason ?? now?.afterheat_control_reason, "—");
  const safetyCode = num(controller.afterheat_safety_override ?? now?.afterheat_safety_override) ?? 0;
  const safetyOverrideText =
    safetyCode > 0
      ? report?.overrides?.[String(Math.round(safetyCode))] ?? `kode ${Math.round(safetyCode)}`
      : null;

  const model = (now?.afterheat_model ?? (controller.afterheat_model as AfterheatModel | undefined)) ?? null;
  const pilot = (now?.afterheat_pilot_learned ?? (controller.afterheat_pilot_learned as PilotLearned | undefined)) ?? null;
  const modelBadge = MODEL_STATE_BADGE[str(model?.state)] ?? { label: str(model?.state, "Ukendt"), tone: "info" };
  const relearnNow = relearnInfo(model as Dict | null);
  // How far the model has come (afterheat_model_*, 1.14.0-beta.23): the same line as on the front page.
  const progressSource: Dict = { ...controller, ...((now ?? {}) as Dict) };
  const learnedMin = num(progressSource.afterheat_model_learned_minutes);
  const neededMin = num(progressSource.afterheat_model_needed_minutes);
  const sinceMin = num(progressSource.afterheat_model_since_relearn_minutes);

  const perfBucket = report?.performance?.[perfRange];
  const perfRows = perfBucket?.algorithms ?? [];
  const scaleFans = (scale?.fans ?? []).filter(f => f.levels.some(l => l.minutes > 0));

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      {/* Live status & algorithm decision */}
      <article className="s-card">
        <div className="s-card-head">
          <div style={{ display: "flex", alignItems: "flex-start", gap: 11 }}>
            <div
              style={{
                width: 34,
                height: 34,
                borderRadius: 10,
                display: "grid",
                placeItems: "center",
                background: "var(--accent-amber-soft)",
                color: "var(--accent-amber)",
                flexShrink: 0,
              }}
              aria-hidden="true"
            >
              <Flame size={18} />
            </div>
            <div>
              <h2>Eftervarme · Algoritme & Live Status</h2>
              <p>Aktuel regulering, måltemperatur, ventiltrin og sikkerhedsovervågning</p>
            </div>
          </div>
          <button
            type="button"
            className="btn-secondary"
            disabled={algoLoading}
            onClick={() => void loadAlgorithm()}
          >
            <RefreshCw size={14} /> {algoLoading ? "Henter…" : "Opdatér"}
          </button>
        </div>

        {algoError && (
          <div className="badge-pill err" role="alert" style={{ marginBottom: 12 }}>
            <AlertTriangle size={14} /> {algoError}
          </div>
        )}

        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: 10,
            padding: "10px 14px",
            borderRadius: 12,
            marginBottom: 14,
            background: safetyOverrideText ? "var(--accent-amber-soft)" : "var(--accent-teal-soft)",
            color: safetyOverrideText ? "var(--accent-amber)" : "var(--accent-teal)",
            fontSize: "0.84rem",
            fontWeight: 600,
          }}
          role="status"
        >
          {safetyOverrideText ? <AlertTriangle size={16} /> : <CheckCircle2 size={16} />}
          <span>
            {safetyOverrideText
              ? `Sikkerhed indgreb aktiv (${Math.round(safetyCode)}): ${safetyOverrideText}`
              : "Ingen aktiv sikkerhedsbegrænsning"}
          </span>
        </div>

        {valveNow.takeover && (
          <div style={{ marginBottom: 14 }}>
            <ValveTakeoverNotice info={valveNow} />
          </div>
        )}

        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(175px, 1fr))",
            gap: 10,
            marginBottom: 14,
          }}
        >
          <div className="chart-stat-box">
            <span>Aktiv algoritme</span>
            <strong style={{ fontSize: "0.96rem" }}>{algoDisplay(activeAlgoKey, report?.algorithms, valveNow.shelly)}</strong>
          </div>
          {valveNow.controller === "hac1" && (
            <>
            <div className="chart-stat-box">
              <span>Aktuelt trin / Ønsket</span>
              <strong className="tabular">
                {currentLevel !== null ? `Trin ${fmtInt(currentLevel)}` : "—"}
                <small style={{ color: "var(--text-secondary)", fontWeight: 540, marginLeft: 6 }}>
                  ({wantedLevel !== null ? `ønske ${fmt(wantedLevel, 1)}` : "—"})
                </small>
              </strong>
            </div>
            <div className="chart-stat-box">
              <span>Ventilåbning · {valveNow.driver}</span>
              <strong className="tabular">{valveNow.text}</strong>
              <div
                style={{ height: 6, borderRadius: 3, background: "var(--bg-inset)", marginTop: 6, overflow: "hidden" }}
                aria-hidden="true"
              >
                <div
                  style={{
                    width: `${valveNow.pct ?? 0}%`,
                    height: "100%",
                    background: valveNow.shelly ? "var(--accent-amber)" : "var(--accent-teal)",
                  }}
                />
              </div>
              {valveNow.shelly && valveNow.commanded !== null && (
                <small style={{ color: "var(--text-secondary)" }}>Bedt om {fmtValve(valveNow.commanded)}</small>
              )}
            </div>
            </>
          )}
          <div className="chart-stat-box">
            <span>Luft efter fladen</span>
            <strong className="tabular">{fmtTemp(coilTemp)}</strong>
          </div>
          <div className="chart-stat-box">
            <span>Måltemperatur</span>
            <strong className="tabular">{fmtTemp(targetTemp)}</strong>
          </div>
        </div>

        {hw.valve && valveNow.controller !== "hac1" && (
          <div style={{ marginBottom: 14 }}>
            <ValveGauge info={valveNow} />
            {valveNow.controller === "shelly" &&
              valveNow.commanded !== null &&
              valveNow.actual !== null &&
              Math.abs(valveNow.commanded - valveNow.actual) >= 0.05 && (
                <small style={{ display: "block", marginTop: 6, color: "var(--text-secondary)" }}>
                  Shelly'en har fået besked om {fmtValve(valveNow.commanded)}
                </small>
              )}
          </div>
        )}

        {hw.valve && (valveNow.shelly || valveNow.shellyConfigured) && (
          <div style={{ marginBottom: 14 }}>
            <ValveDetails info={valveNow} controller={valveSrc} />
          </div>
        )}

        <div className="kv-list">
          {valveNow.controller === "hac1" && (
            <div className="kv-row">
              <span>Begrundelse</span>
              <strong style={{ maxWidth: "68%", textAlign: "right" }}>{reason}</strong>
            </div>
          )}
          {now?.afterheat_algorithm_why && (
            <div className="kv-row">
              <span>Algoritmens vurdering</span>
              <strong style={{ maxWidth: "68%", textAlign: "right" }}>{now.afterheat_algorithm_why}</strong>
            </div>
          )}
        </div>
      </article>

      {/* Learned model & Pilot parameters */}
      <article className="s-card">
        <div className="s-card-head">
          <div style={{ display: "flex", alignItems: "flex-start", gap: 11 }}>
            <div
              style={{
                width: 34,
                height: 34,
                borderRadius: 10,
                display: "grid",
                placeItems: "center",
                background: "var(--accent-purple-soft)",
                color: "var(--accent-purple)",
                flexShrink: 0,
              }}
              aria-hidden="true"
            >
              <Sparkles size={18} />
            </div>
            <div>
              <h2>Indlært varmemodel & Pilotdata</h2>
              <p>Estimeret temperaturstigning pr. trin, tidskonstanter (tau) og forsinkelse</p>
            </div>
          </div>
          {model && <span className={`badge-pill ${modelBadge.tone}`}>{modelBadge.label}</span>}
        </div>

        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))",
            gap: 16,
          }}
        >
          <div
            style={{
              padding: "14px 16px",
              borderRadius: 14,
              background: "var(--bg-inset)",
              border: "1px solid var(--border-subtle)",
            }}
          >
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginBottom: 10, flexWrap: "wrap" }}>
              <div style={{ fontSize: "0.84rem", fontWeight: 640 }}>Fælles dynamisk model (afterheat_model)</div>
              <button type="button" className="btn-secondary" disabled={relearnBusy} onClick={() => void relearn()}>
                Lær forfra
              </button>
            </div>
            <div style={{ marginBottom: 8 }}>
              <ModelProgressLine controller={progressSource} full />
            </div>
            {relearnNow.text && (
              <div style={{ fontSize: "0.78rem", color: "var(--accent-amber)", marginBottom: 8 }}>{relearnNow.text}</div>
            )}
            {relearnError && (
              <div style={{ fontSize: "0.78rem", color: "var(--danger, #c0392b)", marginBottom: 8 }}>{relearnError}</div>
            )}
            {!model ? (
              <div style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>
                Modellen er ikke indlæst endnu.
              </div>
            ) : (
              <div className="kv-list">
                {["0 → 1", "1 → 2", "2 → 3", "3 → 4"].map((stepLabel, idx) => (
                  <div key={stepLabel} className="kv-row" style={{ padding: "5px 0", fontSize: "0.81rem" }}>
                    <span>Varme pr. trin ({stepLabel})</span>
                    <strong>{fmt(model.step_k_now?.[idx], 2, "K")}</strong>
                  </div>
                ))}
                <div className="kv-row" style={{ padding: "5px 0", fontSize: "0.81rem" }}>
                  <span>Tidskonstant op / ned (tau)</span>
                  <strong>
                    {fmtDurationSec(model.tau_up_s)} / {fmtDurationSec(model.tau_down_s)}
                  </strong>
                </div>
                <div className="kv-row" style={{ padding: "5px 0", fontSize: "0.81rem" }}>
                  <span>Dødtid / forsinkelse (delay)</span>
                  <strong>{fmtDurationSec(model.dead_s)}</strong>
                </div>
                {learnedMin !== null && neededMin !== null && (
                  <div className="kv-row" style={{ padding: "5px 0", fontSize: "0.81rem" }}>
                    <span>Lært i rolig drift</span>
                    <strong>
                      {fmtInt(Math.min(learnedMin, neededMin))} af {fmtInt(neededMin)} min
                    </strong>
                  </div>
                )}
                {sinceMin !== null && (
                  <div className="kv-row" style={{ padding: "5px 0", fontSize: "0.81rem" }}>
                    <span>Fulgt anlægget siden Lær forfra</span>
                    <strong>{fmtInt(sinceMin)} min</strong>
                  </div>
                )}
                <div className="kv-row" style={{ padding: "5px 0", fontSize: "0.81rem" }}>
                  <span>Forudsigelsesfejl (1 min)</span>
                  <strong>{fmt(model.prediction_error_k, 2, "K")}</strong>
                </div>
                <div className="kv-row" style={{ padding: "5px 0", fontSize: "0.81rem" }}>
                  <span>Datagrundlag</span>
                  <strong>
                    {fmtInt(model.samples)} målinger ({fmtInt(model.learned_minutes)} min)
                  </strong>
                </div>
                <div className="kv-row" style={{ padding: "5px 0", fontSize: "0.81rem" }}>
                  <span>Genberegninger (refits)</span>
                  <strong>
                    {fmtInt(model.refits)} brugt af {fmtInt(model.refit_attempts)}
                    {model.refit_last?.at ? ` · ${fmtClock(model.refit_last.at)}` : ""}
                  </strong>
                </div>
              </div>
            )}
          </div>

          <div
            style={{
              padding: "14px 16px",
              borderRadius: 14,
              background: "var(--bg-inset)",
              border: "1px solid var(--border-subtle)",
            }}
          >
            <div style={{ fontSize: "0.84rem", fontWeight: 640, marginBottom: 10 }}>
              Standard Pi-pilot (afterheat_pilot_learned)
            </div>
            {!pilot ? (
              <div style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>
                Ingen indlærte pilotdata rapporteret endnu.
              </div>
            ) : (
              <div className="kv-list">
                <div className="kv-row" style={{ padding: "5px 0", fontSize: "0.81rem" }}>
                  <span>Målte trinskift</span>
                  <strong>{fmtInt(pilot.steps_measured)}</strong>
                </div>
                {["0 → 1", "1 → 2", "2 → 3", "3 → 4"].map((stepLabel, idx) => (
                  <div key={stepLabel} className="kv-row" style={{ padding: "5px 0", fontSize: "0.81rem" }}>
                    <span>Pilot-varme ({stepLabel})</span>
                    <strong>{fmt(pilot.step_k?.[idx], 2, "K")}</strong>
                  </div>
                ))}
                {Object.entries(pilot.fall_overrun_s ?? {}).map(([fan, sec]) => (
                  <div key={fan} className="kv-row" style={{ padding: "5px 0", fontSize: "0.81rem" }}>
                    <span>Efterløb ved blæser {fan} %</span>
                    <strong>{fmtDurationSec(sec)}</strong>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </article>

      {/* Performance comparison table */}
      <article className="s-card">
        <div className="s-card-head" style={{ flexWrap: "wrap" }}>
          <div>
            <h2>Sammenligning af algoritmer</h2>
            <p>Målt temperaturafvigelse, minimumsgrænse og trinskift pr. time</p>
          </div>
          <div className="subtab-bar" role="group" aria-label="Periode for algoritmesammenligning" style={{ marginBottom: 0 }}>
            {PERF_RANGES.map(item => (
              <button
                key={item.id}
                type="button"
                className={`subtab-btn${perfRange === item.id ? " active" : ""}`}
                onClick={() => setPerfRange(item.id)}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>

        {perfRows.length === 0 ? (
          <div style={{ fontSize: "0.84rem", color: "var(--text-muted)" }}>
            Ingen måledata tilgængelige for den valgte periode.
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Algoritme</th>
                  <th>Middelafvigelse</th>
                  <th>Min. luft</th>
                  <th>Under bund</th>
                  <th>Skift / time</th>
                  <th>Målte min</th>
                </tr>
              </thead>
              <tbody>
                {perfRows.map(row => (
                  <tr key={row.algorithm}>
                    <td>
                      <strong>{row.label ?? algoDisplay(row.algorithm, report?.algorithms)}</strong>
                      {row.enough === false && (
                        <span className="badge-pill warn" style={{ marginLeft: 8 }}>
                          Få data
                        </span>
                      )}
                    </td>
                    <td>{fmtSigned(row.mean_error, 2, "K")}</td>
                    <td>{fmtTemp(row.air_min)}</td>
                    <td>{fmt(row.under_floor_percent, 0, "%")}</td>
                    <td>{fmt(row.level_changes_per_hour, 1)}</td>
                    <td>{fmtInt(row.measured_minutes ?? row.minutes, "min")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </article>

      {/* Step scale table grouped by fan_percent (HAC 1-trin, kun med HAC 1) */}
      {hw.hac1 && (
      <article className="s-card">
        <div className="s-card-head" style={{ flexWrap: "wrap" }}>
          <div style={{ display: "flex", alignItems: "flex-start", gap: 11 }}>
            <div
              style={{
                width: 34,
                height: 34,
                borderRadius: 10,
                display: "grid",
                placeItems: "center",
                background: "var(--accent-blue-soft)",
                color: "var(--accent-blue)",
                flexShrink: 0,
              }}
              aria-hidden="true"
            >
              <Gauge size={18} />
            </div>
            <div>
              <h2>Trinskala pr. blæserhastighed</h2>
              <p>Målt løft og vandtemperaturer pr. HAC1-trin i stabil drift</p>
            </div>
          </div>

          <div className="subtab-bar" role="group" aria-label="Periode for trinskala" style={{ marginBottom: 0 }}>
            {SCALE_PERIODS.map(item => (
              <button
                key={item.hours}
                type="button"
                className={`subtab-btn${scaleHours === item.hours ? " active" : ""}`}
                onClick={() => setScaleHours(item.hours)}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>

        {scaleError && (
          <div className="badge-pill err" role="alert" style={{ marginBottom: 12 }}>
            <AlertTriangle size={14} /> {scaleError}
          </div>
        )}

        {scaleLoading && !scale ? (
          <div style={{ fontSize: "0.84rem", color: "var(--text-secondary)" }}>Henter trinskala…</div>
        ) : scaleFans.length === 0 ? (
          <div style={{ fontSize: "0.84rem", color: "var(--text-muted)" }}>
            Ingen trin har været holdt længe nok i den valgte periode ({scaleHours} timer).
          </div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            {scaleFans.map(group => {
              const rows = group.levels.filter(l => l.minutes > 0);
              return (
                <div key={group.fan_percent} style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                    <strong style={{ fontSize: "0.88rem" }}>
                      Indblæsningsblæser {fmtInt(group.fan_percent, "%")}
                    </strong>
                    <span className="badge-pill info">{fmtInt(group.minutes, "min")} samlet</span>
                  </div>
                  <div className="table-wrap">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>Trin</th>
                          <th>Ventil</th>
                          <th>Luft</th>
                          <th>Løft</th>
                          <th>Trinstørrelse</th>
                          <th>Fremløb</th>
                          <th>Retur</th>
                          <th>Minutter</th>
                        </tr>
                      </thead>
                      <tbody>
                        {rows.map(row => (
                          <tr key={row.level}>
                            <td>
                              <strong>Trin {row.level}</strong>
                            </td>
                            <td>{fmtInt(row.valve_percent, "%")}</td>
                            <td>{fmtTemp(row.air)}</td>
                            <td>{fmt(row.lift, 1, "K")}</td>
                            <td>{row.step_k === null ? "—" : fmtSigned(row.step_k, 1, "K")}</td>
                            <td>{fmtTemp(row.flow_temperature)}</td>
                            <td>{fmtTemp(row.return_temperature)}</td>
                            <td>{fmtInt(row.minutes, "min")}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              );
            })}

            {scale && (
              <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                Kræver mindst {fmtInt(scale.settle_minutes)} min på uændret trin og blæser ({fmtInt(scale.min_points)}{" "}
                målepunkter). Luft før fladen: {SCALE_SOURCES[scale.before_source ?? ""] ?? "ukendt"}.
              </div>
            )}
          </div>
        )}
      </article>
      )}
    </div>
  );
}
