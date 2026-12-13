import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowUpCircle,
  CheckCircle2,
  GitCompare,
  RefreshCw,
  Rocket,
  ShieldCheck,
} from "lucide-react";
import { fetchJson, postJson } from "../api";
import { fmtInt, str, type Dict } from "../types";

type Channel = "stable" | "beta";
type CompareWindow = "24h" | "3d" | "7d";

interface UpdateState {
  running?: boolean;
  channel?: Channel | null;
  started_at?: number | null;
  finished_at?: number | null;
  progress?: number;
  phase?: string;
  detail?: string;
  last_error?: string | null;
  from_version?: string | null;
  target_version?: string | null;
  result?: "complete" | "failed" | "up_to_date" | string | null;
  log_tail?: string | null;
}

interface UpdateInfo extends Dict {
  ok?: boolean;
  channel?: Channel;
  current_version?: string;
  current_build?: string;
  available_version?: string;
  available_build?: string | null;
  published_at?: string | null;
  update_available?: boolean;
  ahead_of_release?: boolean;
  update?: UpdateState;
  message?: string;
  error?: string;
}

interface ComparisonUpdate {
  id: string;
  version: string;
  previous_version: string | null;
  at: number;
}

interface ComparisonSide {
  start: number;
  end: number;
  window_minutes: number;
  supply_minutes: number;
  gap_minutes: number;
  coverage_percent: number;
  outdoor_min: number | null;
  outdoor_mean: number | null;
  outdoor_max: number | null;
  target_mean: number | null;
  ongoing?: boolean;
}

interface ComparisonMetric {
  key: string;
  label: string;
  unit: string;
  before: number | null;
  after: number | null;
  delta: number | null;
  verdict: string;
  verdict_text: string;
}

interface ComparisonResponse {
  updates?: ComparisonUpdate[];
  comparison?: {
    update: ComparisonUpdate;
    enough: boolean;
    before: ComparisonSide;
    after: ComparisonSide;
    metrics: ComparisonMetric[];
    summary: string;
    note: string;
    settle_minutes: number;
    min_minutes: number;
  } | null;
  history?: {
    available?: boolean;
    read_error?: string | null;
  };
}

const PHASE_LABELS: Record<string, string> = {
  idle: "Klar",
  starting: "Starter",
  checking: "Kontrollerer",
  preparing: "Forbereder",
  downloading: "Downloader",
  extracting: "Pakker ud",
  validating: "Validerer",
  installing: "Installerer",
  verifying: "Verificerer",
  complete: "Færdig",
  failed: "Fejlet",
  up_to_date: "Ingen nyere build",
  deferred: "Udsat (frost)",
  dismissed: "Klar",
};

const COMPARE_WINDOWS: { id: CompareWindow; label: string }[] = [
  { id: "24h", label: "24 timer" },
  { id: "3d", label: "3 døgn" },
  { id: "7d", label: "7 døgn" },
];

function shortBuild(value?: string | null): string {
  if (!value || value === "unknown") return "—";
  return value.slice(0, 8);
}

function clampProgress(value: unknown): number {
  const n = Number(value);
  return Number.isFinite(n) ? Math.max(0, Math.min(100, Math.round(n))) : 0;
}

function fmtWhen(ts: number): string {
  return new Date(ts * 1000).toLocaleString("da-DK", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function fmtMetric(value: number | null, unit = ""): string {
  if (value === null || !Number.isFinite(value)) return "—";
  const text = value.toLocaleString("da-DK", { maximumFractionDigits: 2 });
  return unit ? `${text} ${unit}` : text;
}

export function UpdatesPanel({ csrf }: { csrf?: string | null }) {
  const [info, setInfo] = useState<UpdateInfo | null>(null);
  const [channel, setChannel] = useState<Channel>("stable");
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(false);
  const [forceInstall, setForceInstall] = useState(false);
  const [frostBlocked, setFrostBlocked] = useState(false);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const [compareWindow, setCompareWindow] = useState<CompareWindow>("24h");
  const [selectedUpdateId, setSelectedUpdateId] = useState("");
  const [comparison, setComparison] = useState<ComparisonResponse | null>(null);
  const [compareLoading, setCompareLoading] = useState(true);
  const [compareError, setCompareError] = useState("");

  const pollTimer = useRef<number | null>(null);

  const stopPolling = useCallback(() => {
    if (pollTimer.current !== null) {
      window.clearInterval(pollTimer.current);
      pollTimer.current = null;
    }
  }, []);

  const loadStatus = useCallback(async () => {
    try {
      const data = await postJson<UpdateInfo>(
        "/api/admin/action",
        { action: "get_update_status" },
        csrf,
      );
      setInfo(prev => ({ ...prev, ...data, update: data.update ?? prev?.update }));
      setNotice(prev => (prev && !prev.ok && prev.text.startsWith("Kunne ikke hente") ? null : prev));
      if (data.channel === "stable" || data.channel === "beta") {
        setChannel(data.channel);
      }
      return data;
    } catch (err) {
      setNotice({
        ok: false,
        text: err instanceof Error ? err.message : "Kunne ikke hente opdateringsstatus.",
      });
      return null;
    }
  }, [csrf]);

  const startPolling = useCallback(() => {
    if (pollTimer.current !== null) return;
    pollTimer.current = window.setInterval(async () => {
      const status = await loadStatus();
      if (!status) return;
      if (status.update?.running !== true) {
        stopPolling();
        if (status.update?.last_error) {
          setNotice({ ok: false, text: `Opdatering fejlede: ${status.update.last_error}` });
        } else if (status.update?.phase === "up_to_date") {
          setNotice({ ok: true, text: status.update.detail ?? "Ingen nyere version at installere." });
        } else if (status.update?.phase === "deferred") {
          setFrostBlocked(true);
          setNotice({ ok: false, text: status.update.detail ?? "Opdatering udsat pga. frostsikring." });
        } else if (clampProgress(status.update?.progress) >= 100 || status.update?.result === "complete") {
          const ver = status.current_version ? ` (version ${status.current_version})` : "";
          setNotice({ ok: true, text: `Opdatering gennemført${ver}.` });
        }
      }
    }, 1500);
  }, [loadStatus, stopPolling]);

  useEffect(() => {
    let active = true;
    void (async () => {
      const data = await loadStatus();
      if (active && data?.update?.running) {
        startPolling();
      }
    })();
    return () => {
      active = false;
      stopPolling();
    };
  }, [loadStatus, startPolling, stopPolling]);

  const loadComparison = useCallback(async () => {
    setCompareLoading(true);
    setCompareError("");
    try {
      const qs = new URLSearchParams({ window: compareWindow, context: "all" });
      if (selectedUpdateId) qs.set("update", selectedUpdateId);
      const data = await fetchJson<ComparisonResponse>(`/api/health/update-comparison?${qs}`, 15000);
      setComparison(data);
    } catch (err) {
      setComparison(null);
      setCompareError(err instanceof Error ? err.message : "Kunne ikke hente før/efter-sammenligning.");
    } finally {
      setCompareLoading(false);
    }
  }, [compareWindow, selectedUpdateId]);

  useEffect(() => {
    void loadComparison();
  }, [loadComparison]);

  const handleCheckUpdate = async (targetChannel: Channel = channel) => {
    setChecking(true);
    setNotice(null);
    try {
      const data = await postJson<UpdateInfo>(
        "/api/admin/action",
        { action: "check_update", target: targetChannel },
        csrf,
        15000,
      );
      setInfo(prev => ({ ...prev, ...data }));
      if (data.channel === "stable" || data.channel === "beta") {
        setChannel(data.channel);
      }
      const msg = data.ahead_of_release
        ? `Du kører ${data.current_version} – nyere end seneste udgivelse (${data.available_version}).`
        : data.update_available
          ? `Ny version tilgængelig: ${data.available_version}`
          : "Anlægget kører nyeste version på denne kanal.";
      setNotice({ ok: true, text: msg });
    } catch (err) {
      setNotice({
        ok: false,
        text: err instanceof Error ? err.message : "Kunne ikke tjekke for opdateringer.",
      });
    } finally {
      setChecking(false);
    }
  };

  const handleChannelChange = async (next: Channel) => {
    if (busy || next === channel) return;
    setBusy(true);
    setNotice(null);
    try {
      await postJson("/api/admin/action", { action: "set_update_channel", target: next }, csrf);
      setChannel(next);
      await handleCheckUpdate(next);
    } catch (err) {
      setNotice({
        ok: false,
        text: err instanceof Error ? err.message : "Kunne ikke skifte opdateringskanal.",
      });
    } finally {
      setBusy(false);
    }
  };

  const handleInstall = async () => {
    if (busy) return;
    setBusy(true);
    setNotice(null);
    try {
      await postJson(
        "/api/admin/action",
        { action: "install_update", target: channel, ...(forceInstall ? { force: true } : {}) },
        csrf,
      );
      setFrostBlocked(false);
      setInfo(prev => ({
        ...prev,
        update: {
          ...prev?.update,
          running: true,
          progress: 2,
          phase: "starting",
          detail: "Forbereder sikker opdatering…",
          last_error: null,
        },
      }));
      startPolling();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Kunne ikke starte opdatering.";
      if (msg.toLowerCase().includes("frost") || msg.toLowerCase().includes("tø")) {
        setFrostBlocked(true);
      }
      setNotice({ ok: false, text: msg });
    } finally {
      setBusy(false);
    }
  };

  const handleDismissError = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const data = await postJson<UpdateInfo>("/api/admin/action", { action: "dismiss_update_error" }, csrf);
      setInfo(prev => ({ ...prev, update: data.update ?? prev?.update }));
      setNotice(null);
    } catch (err) {
      setNotice({
        ok: false,
        text: err instanceof Error ? err.message : "Kunne ikke rydde fejlmeddelelse.",
      });
    } finally {
      setBusy(false);
    }
  };

  const update = info?.update;
  const isRunning = update?.running === true;
  const progress = clampProgress(update?.progress);
  const phaseText = PHASE_LABELS[str(update?.phase, "idle")] ?? str(update?.phase, "Klar");
  const comp = comparison?.comparison;
  const updatesList = comparison?.updates ?? [];

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      {/* Software version & update controls */}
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
              <Rocket size={18} />
            </div>
            <div>
              <h2>Softwareopdateringer & Kanal</h2>
              <p>Hent og installér nye builds med automatisk validering og rollback ved fejl</p>
            </div>
          </div>

          <div className="subtab-bar" role="group" aria-label="Opdateringskanal" style={{ marginBottom: 0 }}>
            <button
              type="button"
              className={`subtab-btn${channel === "stable" ? " active" : ""}`}
              disabled={busy || isRunning}
              onClick={() => void handleChannelChange("stable")}
            >
              Stable
            </button>
            <button
              type="button"
              className={`subtab-btn${channel === "beta" ? " active" : ""}`}
              disabled={busy || isRunning}
              onClick={() => void handleChannelChange("beta")}
            >
              Beta
            </button>
          </div>
        </div>

        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))",
            gap: 12,
            marginBottom: 14,
          }}
        >
          <div className="chart-stat-box">
            <span>Installeret version</span>
            <strong className="tabular">{str(info?.current_version, "—")}</strong>
            <span style={{ marginTop: 2 }}>Build {shortBuild(info?.current_build)}</span>
          </div>
          <div className="chart-stat-box">
            <span>{info?.ahead_of_release ? "Seneste udgivelse" : "Tilgængelig version"}</span>
            <strong className="tabular">{str(info?.available_version, "Ikke tjekket")}</strong>
            <span style={{ marginTop: 2 }}>
              {info?.available_build ? `Build ${shortBuild(info.available_build)}` : "Tryk Tjek for opdatering"}
            </span>
          </div>
          <div className="chart-stat-box">
            <span>Status</span>
            <strong style={{ fontSize: "0.95rem" }}>
              {isRunning
                ? `${phaseText} (${progress}%)`
                : info?.update_available
                  ? "Opdatering klar"
                  : info?.ahead_of_release
                    ? "Nyere end udgivelse"
                    : "Opdateret"}
            </strong>
            <span style={{ marginTop: 2 }}>{str(update?.detail, phaseText)}</span>
          </div>
        </div>

        {/* Progress bar while running or when progress > 0 */}
        {(isRunning || progress > 0) && (
          <div style={{ marginBottom: 14 }} aria-live="polite">
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                fontSize: "0.8rem",
                marginBottom: 6,
                color: "var(--text-secondary)",
              }}
            >
              <span>
                <strong>{phaseText}</strong>
                {update?.detail ? ` · ${update.detail}` : ""}
              </span>
              <strong className="tabular">{progress}%</strong>
            </div>
            <div
              style={{
                height: 9,
                width: "100%",
                borderRadius: 999,
                background: "var(--bg-inset)",
                border: "1px solid var(--border-subtle)",
                overflow: "hidden",
              }}
              role="progressbar"
              aria-valuenow={progress}
              aria-valuemin={0}
              aria-valuemax={100}
            >
              <div
                style={{
                  height: "100%",
                  width: `${progress}%`,
                  borderRadius: 999,
                  background: update?.last_error ? "var(--accent-red)" : "var(--accent-blue)",
                  transition: "width 0.3s ease",
                }}
              />
            </div>
          </div>
        )}

        {/* Notice banner */}
        {notice && (
          <div
            role="status"
            style={{
              display: "flex",
              alignItems: "center",
              gap: 8,
              padding: "10px 13px",
              borderRadius: 12,
              marginBottom: 14,
              fontSize: "0.83rem",
              fontWeight: 580,
              background: notice.ok ? "var(--accent-teal-soft)" : "var(--accent-red-soft)",
              color: notice.ok ? "var(--accent-teal)" : "var(--accent-red)",
            }}
          >
            {notice.ok ? <CheckCircle2 size={16} /> : <AlertTriangle size={16} />}
            <span>{notice.text}</span>
          </div>
        )}

        {/* Last update error & log tail */}
        {update?.last_error && (
          <div
            role="alert"
            style={{
              padding: "12px 14px",
              borderRadius: 12,
              background: "var(--accent-red-soft)",
              border: "1px solid var(--accent-red)",
              marginBottom: 14,
              display: "flex",
              flexDirection: "column",
              gap: 10,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
              <span style={{ color: "var(--accent-red)", fontWeight: 620, fontSize: "0.84rem" }}>
                <AlertTriangle size={15} style={{ verticalAlign: "text-bottom", marginRight: 6 }} />
                {update.last_error}
              </span>
              <button
                type="button"
                className="btn-secondary"
                disabled={busy}
                onClick={() => void handleDismissError()}
              >
                Skjul fejl
              </button>
            </div>
            {update.log_tail && <pre className="code-box">{update.log_tail}</pre>}
          </div>
        )}

        {!update?.last_error && update?.log_tail && (
          <details style={{ marginBottom: 14 }}>
            <summary style={{ cursor: "pointer", fontSize: "0.82rem", color: "var(--text-secondary)" }}>
              Vis seneste opdateringslog (log_tail)
            </summary>
            <pre className="code-box" style={{ marginTop: 8 }}>
              {update.log_tail}
            </pre>
          </details>
        )}

        {/* Optional force override checkbox when frost/deferral blocks or user opts in */}
        {(frostBlocked || forceInstall) && (
          <label className="switch-row" style={{ marginBottom: 14 }}>
            <span>
              <strong style={{ display: "block", fontSize: "0.84rem" }}>
                Tving opdatering trods frostlås / udsættelse
              </strong>
              <small style={{ color: "var(--text-muted)", fontSize: "0.76rem" }}>
                Brug kun hvis opdateringen skal køres nu under frostvejr
              </small>
            </span>
            <input
              type="checkbox"
              checked={forceInstall}
              onChange={e => setForceInstall(e.target.checked)}
            />
          </label>
        )}

        <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "center" }}>
          <button
            type="button"
            className="btn-secondary"
            disabled={checking || busy || isRunning}
            onClick={() => void handleCheckUpdate()}
          >
            <RefreshCw size={14} /> {checking ? "Tjekker…" : "Tjek for opdatering"}
          </button>

          <button
            type="button"
            className="btn-primary"
            disabled={busy || isRunning || (!info?.update_available && !forceInstall)}
            onClick={() => void handleInstall()}
          >
            <ArrowUpCircle size={14} />{" "}
            {isRunning ? "Installerer…" : "Installér opdatering"}
          </button>

          {!frostBlocked && !forceInstall && (
            <button
              type="button"
              className="btn-ghost"
              onClick={() => setFrostBlocked(true)}
              style={{ fontSize: "0.78rem" }}
            >
              <ShieldCheck size={14} /> Vis tvangsvalg
            </button>
          )}
        </div>
      </article>

      {/* Before / After update comparison */}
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
                background: "var(--accent-teal-soft)",
                color: "var(--accent-teal)",
                flexShrink: 0,
              }}
              aria-hidden="true"
            >
              <GitCompare size={18} />
            </div>
            <div>
              <h2>Før / efter opdatering</h2>
              <p>Sammenligning af reguleringskvalitet og drift før og efter seneste opdatering</p>
            </div>
          </div>

          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
            {updatesList.length > 0 && (
              <div className="field">
                <select
                  aria-label="Vælg opdatering"
                  value={selectedUpdateId || comp?.update.id || ""}
                  onChange={e => setSelectedUpdateId(e.target.value)}
                >
                  {updatesList.map(u => (
                    <option key={u.id} value={u.id}>
                      {u.previous_version ?? "?"} → {u.version} · {fmtWhen(u.at)}
                    </option>
                  ))}
                </select>
              </div>
            )}

            <div className="subtab-bar" role="group" aria-label="Sammenligningsperiode" style={{ marginBottom: 0 }}>
              {COMPARE_WINDOWS.map(win => (
                <button
                  key={win.id}
                  type="button"
                  className={`subtab-btn${compareWindow === win.id ? " active" : ""}`}
                  onClick={() => setCompareWindow(win.id)}
                >
                  {win.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        {compareError && (
          <div className="badge-pill err" role="alert" style={{ marginBottom: 12 }}>
            <AlertTriangle size={14} /> {compareError}
          </div>
        )}

        {compareLoading && !comparison ? (
          <div style={{ fontSize: "0.84rem", color: "var(--text-secondary)" }}>Henter sammenligning…</div>
        ) : !comp ? (
          <div style={{ fontSize: "0.84rem", color: "var(--text-muted)" }}>
            Ingen registreret opdatering med kendt tidligere version at sammenligne endnu.
          </div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <div
              role="status"
              style={{
                padding: "10px 14px",
                borderRadius: 12,
                background: "var(--bg-inset)",
                border: "1px solid var(--border-subtle)",
                fontSize: "0.84rem",
                fontWeight: 580,
              }}
            >
              {comp.summary}
            </div>

            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))",
                gap: 12,
              }}
            >
              {(["before", "after"] as const).map(sideKey => {
                const side = comp[sideKey];
                const ver = sideKey === "before" ? comp.update.previous_version : comp.update.version;
                return (
                  <div
                    key={sideKey}
                    style={{
                      padding: "12px 14px",
                      borderRadius: 14,
                      background: "var(--bg-inset)",
                      border: "1px solid var(--border-subtle)",
                    }}
                  >
                    <div style={{ fontSize: "0.84rem", fontWeight: 650, marginBottom: 8 }}>
                      {sideKey === "before" ? "Før opdatering" : "Efter opdatering"} · {ver ?? "—"}
                    </div>
                    <div className="kv-list">
                      <div className="kv-row" style={{ padding: "4px 0", fontSize: "0.8rem" }}>
                        <span>Periode</span>
                        <strong>
                          {fmtWhen(side.start)} – {fmtWhen(side.end)}
                        </strong>
                      </div>
                      <div className="kv-row" style={{ padding: "4px 0", fontSize: "0.8rem" }}>
                        <span>Målt drift / dækning</span>
                        <strong>
                          {fmtInt(side.supply_minutes, "min")} ({fmtMetric(side.coverage_percent, "%")})
                        </strong>
                      </div>
                      <div className="kv-row" style={{ padding: "4px 0", fontSize: "0.8rem" }}>
                        <span>Ude (min / snit / maks)</span>
                        <strong>
                          {fmtMetric(side.outdoor_min)} / {fmtMetric(side.outdoor_mean)} / {fmtMetric(side.outdoor_max, "°C")}
                        </strong>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>

            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Måling</th>
                    <th>Før</th>
                    <th>Efter</th>
                    <th>Ændring</th>
                    <th>Vurdering</th>
                  </tr>
                </thead>
                <tbody>
                  {comp.metrics.map(m => (
                    <tr key={m.key}>
                      <td>{m.label}</td>
                      <td>{fmtMetric(m.before, m.unit)}</td>
                      <td>{fmtMetric(m.after, m.unit)}</td>
                      <td>{fmtMetric(m.delta, m.unit)}</td>
                      <td>
                        <span
                          className={`badge-pill ${
                            m.verdict === "better"
                              ? "ok"
                              : m.verdict === "worse"
                                ? "warn"
                                : "info"
                          }`}
                        >
                          {m.verdict_text}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>{comp.note}</div>
          </div>
        )}
      </article>
    </div>
  );
}
