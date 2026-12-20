import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertTriangle, BellRing, CheckCircle2, KeyRound, RefreshCw, ShieldAlert, UserCog } from "lucide-react";
import { fetchJson } from "../api";
import { str } from "../types";
import { CardHeader, StatusChip } from "./FeatureCard";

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

/** Aktive alarmer og hændelsesloggen (alarmer, login og brugere). */
export function AlarmsCard() {
  const [events, setEvents] = useState<EventRow[]>([]);
  const [activeAlarms, setActiveAlarms] = useState<EventRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState<LogFilter>("all");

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

  const filteredEvents = useMemo(() => {
    if (filter === "all") return events;
    if (filter === "alarms") return events.filter(e => e.kind.startsWith("alarm"));
    return events.filter(e => !e.kind.startsWith("alarm"));
  }, [events, filter]);

  const nowSec = Date.now() / 1000;

  return (
      <article className="s-card">
        <CardHeader
          icon={<BellRing size={18} />}
          tone={activeAlarms.length > 0 ? "red" : "teal"}
          title="Aktive alarmer & hændelseslog"
          description="Seneste 300 alarmer, driftsadvarsler og brugerhandlinger"
          side={
            <>
              <StatusChip tone={activeAlarms.length > 0 ? "bad" : "ok"}>
                {activeAlarms.length > 0 ? `${activeAlarms.length} aktive` : "Ingen aktive"}
              </StatusChip>
              <button type="button" className="btn-secondary" disabled={loading} onClick={() => void loadEvents()}>
                <RefreshCw size={14} /> {loading ? "Henter…" : "Opdatér"}
              </button>
            </>
          }
        />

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
  );
}
