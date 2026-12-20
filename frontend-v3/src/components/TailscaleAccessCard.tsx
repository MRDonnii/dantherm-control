import { useCallback, useEffect, useState } from "react";
import { ExternalLink, Lock, LogOut, RefreshCw, Shield } from "lucide-react";
import { fetchJson, postJson } from "../api";
import type { RemoteAccessStatus } from "../channels";
import { CardHeader, StatusChip, type ChipTone } from "./FeatureCard";

const STATE_BADGES: Record<string, { label: string; tone: ChipTone }> = {
  off: { label: "Fra", tone: "off" },
  installing: { label: "Henter…", tone: "warn" },
  starting: { label: "Starter…", tone: "warn" },
  needs_login: { label: "Afventer login", tone: "warn" },
  needs_approval: { label: "Afventer godkendelse", tone: "warn" },
  running: { label: "Klar (HTTPS)", tone: "ok" },
  missing: { label: "Ikke tilgængelig", tone: "off" },
  error: { label: "Fejl", tone: "bad" },
};

export function TailscaleAccessCard({
  csrf,
  isAdmin,
  onStatus,
}: {
  csrf?: string | null;
  isAdmin: boolean;
  /** Kaldes med den seneste status (til tjeklisten "Fjernadgang trin for trin"). */
  onStatus?: (status: RemoteAccessStatus) => void;
}) {
  const [st, setSt] = useState<RemoteAccessStatus | null>(null);
  const [hostname, setHostname] = useState("dantherm");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    if (!isAdmin) return;
    try {
      const data = await fetchJson<RemoteAccessStatus>("/api/remote-access/status");
      setSt(data);
      if (data.hostname) setHostname(prev => (prev === "dantherm" ? data.hostname : prev));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kunne ikke hente Tailscale-status");
    }
  }, [isAdmin]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (st) onStatus?.(st);
  }, [st, onStatus]);

  const shouldPoll =
    !!st?.enabled &&
    (["installing", "starting", "needs_login", "needs_approval"].includes(st.state) ||
      (st.state === "running" && st.https_ok !== true));

  useEffect(() => {
    if (!shouldPoll) return;
    const id = window.setInterval(() => void load(), 3000);
    return () => window.clearInterval(id);
  }, [shouldPoll, load]);

  if (!isAdmin) return null;

  const runAction = async (path: string, body: Record<string, unknown> = {}) => {
    setBusy(true);
    setError("");
    try {
      const data = await postJson<RemoteAccessStatus>(path, body, csrf ?? null);
      setSt(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Handlingen mislykkedes");
    } finally {
      setBusy(false);
    }
  };

  const badge =
    st?.state === "running" && st.https_ok === false
      ? { label: "Mangler HTTPS", tone: "warn" as ChipTone }
      : STATE_BADGES[st?.state ?? "off"] ?? { label: st?.state ?? "Fra", tone: "off" as ChipTone };

  return (
    <article className="s-card" id="tailscale-card">
      <CardHeader
        icon={<Lock size={18} />}
        title="Sikker HTTPS via Tailscale"
        description="Sikker adgang hjemmefra uden at åbne porte i routeren. Det åbner også for to-trins-login udefra og push til telefonen."
        side={<StatusChip tone={badge.tone}>{badge.label}</StatusChip>}
      />

      {st?.request_via_tailscale && (
        <div className="panel-alert is-ok" role="status">
          <Shield size={14} /> Du er forbundet krypteret via Tailscale HTTPS
          {st.request_tailscale_user ? ` (${st.request_tailscale_user})` : ""}.
        </div>
      )}

      {st?.message && <p className="muted small">{st.message}</p>}
      {error && (
        <div className="panel-alert is-error" role="alert">
          {error}
        </div>
      )}

      {st?.login_url && (
        <div className="panel-actions">
          <a
            className="btn-primary"
            href={st.login_url}
            target="_blank"
            rel="noopener noreferrer"
          >
            <ExternalLink size={14} /> Log ind i Tailscale
          </a>
        </div>
      )}

      {st?.https_hint && (
        <div className="panel-alert is-warn" role="alert">
          <div>{st.https_hint}</div>
          {st.https_url && (
            <div style={{ marginTop: 8 }}>
              <a
                className="btn-primary"
                href={st.https_url}
                target="_blank"
                rel="noopener noreferrer"
              >
                <ExternalLink size={14} /> Slå HTTPS til i Tailscale
              </a>
            </div>
          )}
        </div>
      )}

      {st?.url && (
        <div className="panel-actions">
          <a className="btn-primary" href={st.url} target="_blank" rel="noopener noreferrer">
            <Lock size={14} /> Åbn over sikker HTTPS ({st.url})
          </a>
        </div>
      )}

      {!st?.enabled ? (
        <div className="panel-form">
          <label className="field-row">
            <span>Tailscale-værtsnavn</span>
            <input
              type="text"
              value={hostname}
              maxLength={63}
              placeholder="dantherm"
              onChange={e => setHostname(e.target.value)}
            />
          </label>
          <div className="panel-actions">
            <button
              type="button"
              className="btn-primary"
              disabled={busy}
              onClick={() => void runAction("/api/remote-access/enable", { hostname })}
            >
              <Lock size={14} /> {busy ? "Starter…" : "Slå Tailscale HTTPS til"}
            </button>
          </div>
        </div>
      ) : (
        <div className="panel-actions">
          <button
            type="button"
            className="btn-secondary"
            disabled={busy}
            onClick={() => void load()}
          >
            <RefreshCw size={14} /> Opdatér status
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={busy}
            onClick={() => void runAction("/api/remote-access/disable")}
          >
            Slå fra
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={busy}
            style={{ borderColor: "var(--accent-red)", color: "var(--accent-red)" }}
            onClick={() => {
              if (window.confirm("Log Dantherm Control helt ud af Tailscale og slet enhedsdata?")) {
                void runAction("/api/remote-access/logout");
              }
            }}
          >
            <LogOut size={14} /> Log ud og glem
          </button>
        </div>
      )}
    </article>
  );
}
