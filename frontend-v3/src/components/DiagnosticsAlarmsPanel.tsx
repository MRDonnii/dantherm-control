import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  BellRing,
  CheckCircle2,
  Download,
  KeyRound,
  Play,
  RefreshCw,
  ShieldAlert,
  Terminal,
  UserCog,
} from "lucide-react";
import { fetchJson } from "../api";
import { str, type Dict } from "../types";

interface EventRow {
  time: number;
  kind: string;
  text: string;
  code?: string;
  severity?: "critical" | "warning" | "info" | string;
  since?: number;
  duration?: number;
  user?: string;
  by?: string;
  ip?: string;
}

interface EventsResponse {
  events?: EventRow[];
  active?: EventRow[];
}

interface SystemTestResult {
  endpoint: string;
  label: string;
  ok: boolean;
  latencyMs: number;
  detail: string;
}

type LogFilter = "all" | "alarms" | "users";

const FILTER_OPTIONS: { id: LogFilter; label: string }[] = [
  { id: "all", label: "Alle" },
  { id: "alarms", label: "Alarmer" },
  { id: "users", label: "Login og brugere" },
];

const SEVERITY_BADGE: Record<string, { label: string; tone: string }> = {
  critical: { label: "Kritisk", tone: "err" },
  warning: { label: "Advarsel", tone: "warn" },
  info: { label: "Info", tone: "info" },
};

function fmtTime(epochSec: number): string {
  if (!Number.isFinite(epochSec)) return "—";
  return new Date(epochSec * 1000).toLocaleString("da-DK", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function fmtDuration(seconds?: number | null): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return "";
  if (seconds < 90) return `${Math.max(1, Math.round(seconds))} s`;
  const mins = Math.round(seconds / 60);
  if (mins < 90) return `${mins} min`;
  const hours = Math.round(mins / 6) / 10;
  if (hours < 48) return `${hours.toLocaleString("da-DK")} t`;
  return `${Math.round(hours / 24)} dage`;
}

function eventMeta(ev: EventRow): { label: string; tone: string } {
  if (ev.kind === "alarm_cleared") return { label: "Løst", tone: "ok" };
  if (ev.kind === "alarm_raised") {
    return SEVERITY_BADGE[ev.severity ?? "info"] ?? { label: "Alarm", tone: "warn" };
  }
  if (ev.kind === "login_failed") return { label: "Fejlet login", tone: "warn" };
  if (ev.kind === "login") return { label: "Login", tone: "info" };
  if (ev.kind === "token_generated" || ev.kind === "token_deleted") {
    return { label: "API-nøgle", tone: "warn" };
  }
  return { label: "Bruger", tone: "info" };
}

function eventIcon(ev: EventRow) {
  if (ev.kind === "alarm_cleared") return <CheckCircle2 size={13} />;
  if (ev.kind === "alarm_raised") return <AlertTriangle size={13} />;
  if (ev.kind === "login_failed") return <ShieldAlert size={13} />;
  if (ev.kind.startsWith("login") || ev.kind.startsWith("token") || ev.kind === "password_reset") {
    return <KeyRound size={13} />;
  }
  return <UserCog size={13} />;
}

export function DiagnosticsAlarmsPanel({
  unit,
  controller,
}: {
  unit: Dict;
  controller: Dict;
  csrf?: string | null;
}) {
  const [events, setEvents] = useState<EventRow[]>([]);
  const [activeAlarms, setActiveAlarms] = useState<EventRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState<LogFilter>("all");

  const [testing, setTesting] = useState(false);
  const [testResults, setTestResults] = useState<SystemTestResult[]>([]);

  const loadEvents = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await fetchJson<EventsResponse>("/api/events?limit=300", 8000);
      setEvents(Array.isArray(data.events) ? data.events : []);
      setActiveAlarms(Array.isArray(data.active) ? data.active : []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kunne ikke hente hændelseslog.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadEvents();
  }, [loadEvents]);

  const runLiveTest = async () => {
    setTesting(true);
    const endpoints: { endpoint: string; label: string }[] = [
      { endpoint: "/state.json", label: "Anlæg & gateway (/state.json)" },
      { endpoint: "/api/controller/state?compact=1", label: "Controller-status" },
      { endpoint: "/api/auth/status", label: "Auth & session" },
    ];

    const checks = await Promise.all(
      endpoints.map(async item => {
        const started = performance.now();
        try {
          const payload = await fetchJson<Dict>(item.endpoint, 5000);
          const latencyMs = Math.round(performance.now() - started);
          const extra =
            item.endpoint === "/api/controller/state?compact=1"
              ? str((payload.controller_health as Dict | undefined)?.state, "OK")
              : item.endpoint === "/state.json"
                ? payload.bus_traffic === true
                  ? "RS485 aktiv"
                  : "OK"
                : payload.authenticated === true
                  ? "Autentificeret"
                  : "OK";
          return {
            endpoint: item.endpoint,
            label: item.label,
            ok: true,
            latencyMs,
            detail: extra,
          };
        } catch (err) {
          const latencyMs = Math.round(performance.now() - started);
          return {
            endpoint: item.endpoint,
            label: item.label,
            ok: false,
            latencyMs,
            detail: err instanceof Error ? err.message : "Fejl",
          };
        }
      }),
    );

    setTestResults(checks);
    setTesting(false);
  };

  const filteredEvents = useMemo(() => {
    if (filter === "all") return events;
    if (filter === "alarms") return events.filter(e => e.kind.startsWith("alarm"));
    return events.filter(e => !e.kind.startsWith("alarm"));
  }, [events, filter]);

  const nowSec = Date.now() / 1000;

  const debugSnapshot = useMemo(
    () => JSON.stringify({ controller, unit }, null, 2),
    [controller, unit],
  );

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      {/* Active alarms banner */}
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
                background: activeAlarms.length > 0 ? "var(--accent-red-soft)" : "var(--accent-teal-soft)",
                color: activeAlarms.length > 0 ? "var(--accent-red)" : "var(--accent-teal)",
                flexShrink: 0,
              }}
              aria-hidden="true"
            >
              <BellRing size={18} />
            </div>
            <div>
              <h2>Aktive alarmer & hændelseslog</h2>
              <p>Seneste 300 alarmer, driftsadvarsler og brugerhandlinger</p>
            </div>
          </div>

          <button
            type="button"
            className="btn-secondary"
            disabled={loading}
            onClick={() => void loadEvents()}
          >
            <RefreshCw size={14} /> {loading ? "Henter…" : "Opdatér"}
          </button>
        </div>

        {activeAlarms.length === 0 ? (
          <div
            role="status"
            style={{
              display: "flex",
              alignItems: "center",
              gap: 9,
              padding: "11px 14px",
              borderRadius: 12,
              background: "var(--accent-teal-soft)",
              color: "var(--accent-teal)",
              fontSize: "0.85rem",
              fontWeight: 600,
              marginBottom: 14,
            }}
          >
            <CheckCircle2 size={17} />
            <span>Ingen aktive alarmer lige nu</span>
          </div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 8, marginBottom: 14 }} role="alert">
            {activeAlarms.map(alarm => {
              const sev = SEVERITY_BADGE[alarm.severity ?? "warning"] ?? { label: str(alarm.severity, "Alarm"), tone: "warn" };
              const isCrit = alarm.severity === "critical";
              return (
                <div
                  key={`${alarm.code ?? alarm.text}-${alarm.since ?? 0}`}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    flexWrap: "wrap",
                    gap: 10,
                    padding: "11px 14px",
                    borderRadius: 12,
                    background: isCrit ? "var(--accent-red-soft)" : "var(--accent-amber-soft)",
                    color: isCrit ? "var(--accent-red)" : "var(--accent-amber)",
                    fontSize: "0.84rem",
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", gap: 9 }}>
                    <AlertTriangle size={16} />
                    <span className={`badge-pill ${sev.tone}`}>{sev.label}</span>
                    <strong>{alarm.text}</strong>
                    {alarm.code && (
                      <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.75rem", opacity: 0.85 }}>
                        [{alarm.code}]
                      </span>
                    )}
                  </div>
                  {alarm.since !== undefined && (
                    <span className="tabular" style={{ fontSize: "0.78rem", fontWeight: 580 }}>
                      Aktiv i {fmtDuration(nowSec - alarm.since)} (siden {fmtTime(alarm.since)})
                    </span>
                  )}
                </div>
              );
            })}
          </div>
        )}

        {/* Filter bar */}
        <div className="subtab-bar" role="group" aria-label="Filtrér hændelseslog">
          {FILTER_OPTIONS.map(opt => (
            <button
              key={opt.id}
              type="button"
              className={`subtab-btn${filter === opt.id ? " active" : ""}`}
              onClick={() => setFilter(opt.id)}
            >
              {opt.label}
            </button>
          ))}
        </div>

        {error && (
          <div className="badge-pill err" role="alert" style={{ marginBottom: 12 }}>
            <AlertTriangle size={14} /> {error}
          </div>
        )}

        {filteredEvents.length === 0 ? (
          <div style={{ fontSize: "0.84rem", color: "var(--text-muted)", padding: "8px 0" }}>
            {loading ? "Henter hændelser…" : "Ingen hændelser matcher det valgte filter."}
          </div>
        ) : (
          <div className="table-wrap" style={{ maxHeight: 420, overflowY: "auto" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Tidspunkt</th>
                  <th>Status</th>
                  <th>Beskrivelse</th>
                  <th>Bruger / IP / Detaljer</th>
                </tr>
              </thead>
              <tbody>
                {filteredEvents.map((ev, idx) => {
                  const meta = eventMeta(ev);
                  const detail =
                    ev.kind === "alarm_cleared" && ev.duration !== undefined
                      ? `varede ${fmtDuration(ev.duration)}`
                      : ev.user
                        ? `${ev.user}${ev.by && ev.by !== ev.user ? ` (af ${ev.by})` : ""}${ev.ip ? ` · ${ev.ip}` : ""}`
                        : ev.ip
                          ? ev.ip
                          : ev.code ?? "—";
                  return (
                    <tr key={`${ev.time}-${ev.kind}-${idx}`}>
                      <td style={{ whiteSpace: "nowrap", color: "var(--text-secondary)" }}>{fmtTime(ev.time)}</td>
                      <td>
                        <span className={`badge-pill ${meta.tone}`}>
                          {eventIcon(ev)} {meta.label}
                        </span>
                      </td>
                      <td>{ev.text}</td>
                      <td style={{ color: "var(--text-secondary)", fontSize: "0.79rem" }}>{detail}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </article>

      {/* Trykmåleren (1.14.0-beta.42): én linje, når der ikke er nogen måler */}
      {str(controller.house_pressure_note) !== "" && (
        <div role="note" style={{ fontSize: "0.8rem", color: "var(--text-secondary)", padding: "0 4px" }}>
          {str(controller.house_pressure_note)}
        </div>
      )}

      {/* Actions & Debug JSON card */}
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
                background: "var(--accent-blue-soft)",
                color: "var(--accent-blue)",
                flexShrink: 0,
              }}
              aria-hidden="true"
            >
              <Terminal size={18} />
            </div>
            <div>
              <h2>Diagnostik & Fejlsøgning</h2>
              <p>Hent diagnoserapport, test live API-endpoints eller inspicér rå tilstandsdata</p>
            </div>
          </div>
        </div>

        <div style={{ display: "flex", flexWrap: "wrap", gap: 10, marginBottom: 14 }}>
          <a
            className="btn-secondary"
            href="/api/diagnostics/report"
            target="_blank"
            rel="noopener noreferrer"
          >
            <Download size={14} /> Download fuld diagnoserapport
          </a>

          <button
            type="button"
            className="btn-primary"
            disabled={testing}
            onClick={() => void runLiveTest()}
          >
            <Play size={14} /> {testing ? "Tester endpoints…" : "Kør live systemtest"}
          </button>
        </div>

        {testResults.length > 0 && (
          <div className="table-wrap" style={{ marginBottom: 14 }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Endpoint</th>
                  <th>Resultat</th>
                  <th>Svartid</th>
                  <th>Detaljer</th>
                </tr>
              </thead>
              <tbody>
                {testResults.map(res => (
                  <tr key={res.endpoint}>
                    <td>
                      <strong>{res.label}</strong>
                    </td>
                    <td>
                      <span className={`badge-pill ${res.ok ? "ok" : "err"}`}>
                        {res.ok ? "OK" : "FEJL"}
                      </span>
                    </td>
                    <td className="tabular">{res.latencyMs} ms</td>
                    <td style={{ color: "var(--text-secondary)" }}>{res.detail}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <details>
          <summary
            style={{
              cursor: "pointer",
              fontSize: "0.84rem",
              fontWeight: 600,
              color: "var(--text-secondary)",
              padding: "6px 0",
            }}
          >
            Vis rå JSON-snapshot af controller & unit (fejlfinding)
          </summary>
          <pre className="code-box" style={{ marginTop: 8 }}>
            {debugSnapshot}
          </pre>
        </details>
      </article>
    </div>
  );
}
