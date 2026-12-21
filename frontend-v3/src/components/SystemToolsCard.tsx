import { useMemo, useState } from "react";
import { Download, Hammer, Play, RotateCcw } from "lucide-react";
import { fetchJson, postJson } from "../api";
import { str, type Dict } from "../types";
import { CardHeader } from "./FeatureCard";

interface TestLine {
  label: string;
  ok: boolean;
  latencyMs: number | null;
  detail: string;
}

type Timed = { ok: true; data: Dict; ms: number } | { ok: false; error: string; ms: number };

async function timedFetch(url: string): Promise<Timed> {
  const started = performance.now();
  try {
    const data = await fetchJson<Dict>(url, 5000);
    return { ok: true, data, ms: Math.round(performance.now() - started) };
  } catch (err) {
    return { ok: false, error: err instanceof Error ? err.message : "Fejl", ms: Math.round(performance.now() - started) };
  }
}

/**
 * Værktøjer: én systemtest (svartider og status for gateway, controller, login
 * og RS485), diagnosefil, genstart af gateway-servicen og rå data til fejlsøgning.
 */
export function SystemToolsCard({ unit, controller, csrf }: { unit: Dict; controller: Dict; csrf?: string | null }) {
  const [testing, setTesting] = useState(false);
  const [lines, setLines] = useState<TestLine[]>([]);
  const [restarting, setRestarting] = useState(false);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const runSystemTest = async () => {
    setTesting(true);
    const [state, ctrl, auth] = await Promise.all([
      timedFetch("/state.json"),
      timedFetch("/api/controller/state"),
      timedFetch("/api/auth/status"),
    ]);
    const health = ctrl.ok ? str((ctrl.data.controller_health as Dict | undefined)?.state) : "";
    const rs485Ok = ctrl.ok && ctrl.data.rs485_healthy === true;
    const busOk = state.ok && state.data.bus_traffic === true;
    const service = str(state.ok ? state.data.service_gateway_activestate : unit.service_gateway_activestate, "ukendt");
    setLines([
      {
        label: "WebUI og anlægsdata",
        ok: state.ok,
        latencyMs: state.ms,
        detail: state.ok ? (busOk ? "OK · RS485 aktiv" : "OK") : state.error,
      },
      {
        label: "Styringen (controller)",
        ok: ctrl.ok && health === "healthy",
        latencyMs: ctrl.ms,
        detail: !ctrl.ok ? ctrl.error : health === "healthy" ? "OK" : `Tjek (${health || "ukendt"})`,
      },
      {
        label: "Login og session",
        ok: auth.ok,
        latencyMs: auth.ms,
        detail: !auth.ok ? auth.error : auth.data.authenticated === true ? "OK · logget ind" : "OK",
      },
      {
        label: "RS485-bus",
        ok: rs485Ok && busOk,
        latencyMs: null,
        detail: rs485Ok ? (busOk ? "OK · aktiv trafik" : "Tjek · ingen trafik") : "Tjek",
      },
      {
        label: "Gateway-service",
        ok: service === "active",
        latencyMs: null,
        detail: service === "active" ? "OK · kører" : `Tjek (${service})`,
      },
    ]);
    setTesting(false);
  };

  const restartGateway = async () => {
    if (!csrf) {
      setNotice({ ok: false, text: "Manglende sikkerhedstoken (CSRF) — genindlæs siden." });
      return;
    }
    const confirmed = window.confirm(
      "Genstart gateway-service? Anlæggets lokale sikkerhedslogik bevares, men WebUI er kortvarigt utilgængeligt i nogle sekunder.",
    );
    if (!confirmed) return;
    setRestarting(true);
    setNotice(null);
    try {
      await postJson("/api/admin/action", { action: "restart_service", target: "gateway" }, csrf);
      setNotice({ ok: true, text: "Genstart af gateway-service er sat i gang." });
    } catch (err) {
      setNotice({ ok: false, text: err instanceof Error ? err.message : "Kunne ikke genstarte gateway-service." });
    } finally {
      setRestarting(false);
    }
  };

  const snapshot = useMemo(() => JSON.stringify({ controller, unit }, null, 2), [controller, unit]);

  return (
    <article className="s-card">
      <CardHeader
        icon={<Hammer size={18} />}
        tone="amber"
        title="Værktøjer"
        description="Systemtest, diagnosefil og genstart, når noget skal fejlsøges"
      />

      <div style={{ display: "flex", flexWrap: "wrap", gap: 10 }}>
        <button type="button" className="btn-primary" disabled={testing} onClick={() => void runSystemTest()}>
          <Play size={14} /> {testing ? "Tester…" : "Kør systemtest"}
        </button>
        <a className="btn-secondary" href="/api/diagnostics/report">
          <Download size={14} /> Hent diagnosefil
        </a>
        <button
          type="button"
          className="btn-secondary"
          disabled={restarting || !csrf}
          onClick={() => void restartGateway()}
          style={{ borderColor: "var(--accent-red)", color: "var(--accent-red)" }}
        >
          <RotateCcw size={14} /> {restarting ? "Genstarter…" : "Genstart gateway-service"}
        </button>
      </div>

      {notice && (
        <div className={`panel-alert ${notice.ok ? "is-ok" : "is-error"}`} role="status" style={{ marginTop: 12 }}>
          {notice.text}
        </div>
      )}

      {str(controller.house_pressure_note) !== "" && (
        <div role="note" style={{ fontSize: "0.8rem", color: "var(--text-secondary)", marginTop: 12 }}>
          {str(controller.house_pressure_note)}
        </div>
      )}

      {lines.length > 0 && (
        <div className="table-wrap" style={{ marginTop: 14 }}>
          <table className="data-table">
            <thead>
              <tr>
                <th>Kontrol</th>
                <th>Resultat</th>
                <th>Svartid</th>
                <th>Detaljer</th>
              </tr>
            </thead>
            <tbody>
              {lines.map(line => (
                <tr key={line.label}>
                  <td>
                    <strong>{line.label}</strong>
                  </td>
                  <td>
                    <span className={`badge-pill ${line.ok ? "ok" : "warn"}`}>{line.ok ? "OK" : "TJEK"}</span>
                  </td>
                  <td className="tabular">{line.latencyMs !== null ? `${line.latencyMs} ms` : "—"}</td>
                  <td style={{ color: "var(--text-secondary)" }}>{line.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <details style={{ marginTop: 14 }}>
        <summary style={{ cursor: "pointer", fontSize: "0.84rem", fontWeight: 600, color: "var(--text-secondary)", padding: "6px 0" }}>
          Vis rå data fra styringen og anlægget (fejlsøgning)
        </summary>
        <pre className="code-box" style={{ marginTop: 8 }}>
          {snapshot}
        </pre>
      </details>
    </article>
  );
}
