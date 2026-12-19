import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  Check,
  Copy,
  KeyRound,
  LogIn,
  Plus,
  Radio,
  RefreshCw,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { fetchJson, postJson } from "../api";
import { fmtInt, num, str, type AuthState, type Dict } from "../types";
import { TailscaleAccessCard } from "./TailscaleAccessCard";

type ApiScope = "read" | "control" | "admin";

interface ApiKeyRow {
  id: string;
  name: string;
  scope: ApiScope;
  prefix: string;
  hint: string;
  created: number | null;
  created_by: string;
  lan_only: boolean;
  expires: number | null;
  last_used: number | null;
  last_ip: string;
  uses: number;
  legacy?: boolean;
}

interface KeyListingResponse {
  keys?: ApiKeyRow[];
  rejected?: { at: number; ip: string; hint: string; reason: string; name?: string } | null;
  store?: "ok" | "legacy" | string;
  store_problem?: string;
}

interface SsoStatus {
  enabled?: boolean;
  readable?: boolean;
  fingerprint?: string;
  created_at?: number | null;
  created_by?: string;
  peers?: string[];
  users?: string[];
  last_used?: { at: number; ip: string; user: string } | null;
  rejected_at?: number | null;
  rejected_ip?: string;
  rejected_text?: string;
}

interface UserRow {
  username: string;
  role: string;
}

const HA_LINK_META: Record<string, { label: string; tone: string }> = {
  online: { label: "Forbundet", tone: "ok" },
  bad_token: { label: "Forkert API-nøgle", tone: "err" },
  offline: { label: "Ingen kontakt", tone: "warn" },
  waiting: { label: "Afventer", tone: "info" },
  never: { label: "Ikke forbundet", tone: "info" },
};

const SCOPE_LABELS: Record<ApiScope, string> = {
  read: "Kun læse",
  control: "Læse og styre",
  admin: "Administrator",
};

const EXPIRY_OPTIONS = [
  { days: 0, label: "Aldrig" },
  { days: 30, label: "30 dage" },
  { days: 90, label: "90 dage" },
  { days: 365, label: "1 år" },
];

function fmtDate(epochSec: number | null | undefined): string {
  if (!epochSec || !Number.isFinite(epochSec)) return "—";
  return new Date(epochSec * 1000).toLocaleDateString("da-DK", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

function fmtAge(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return "—";
  if (seconds < 90) return `${Math.max(1, Math.round(seconds))} sek siden`;
  const mins = Math.round(seconds / 60);
  if (mins < 90) return `${mins} min siden`;
  const hours = Math.round(mins / 60);
  return hours < 48 ? `${hours} timer siden` : `${Math.round(hours / 24)} dage siden`;
}

function haRoomsHealthSummary(controller: Dict): { label: string; tone: string } {
  const dataHealth = controller.data_health as Dict | undefined;
  const sensors = dataHealth?.sensors as Dict | undefined;
  const ha = sensors?.ha_rooms as Dict | undefined;
  if (!ha) {
    return controller.smart_inputs_online === true
      ? { label: "Friske rumdata", tone: "ok" }
      : { label: "Mangler eller for gammel", tone: "warn" };
  }
  const state = str(ha.state);
  if (state === "offline") return { label: "Ingen forbindelse", tone: "warn" };
  if (state === "no_rooms") return { label: "Ingen HA-rum", tone: "info" };
  if (state === "no_measurements") return { label: "Ingen målinger", tone: "info" };
  const fresh = num(ha.fresh_count) ?? 0;
  const stale = num(ha.stale_count) ?? 0;
  const missing = num(ha.missing_count) ?? 0;
  const parts = [
    fresh > 0 ? `${fresh} friske` : "",
    stale > 0 ? `${stale} gamle` : "",
    missing > 0 ? `${missing} mangler` : "",
  ].filter(Boolean);
  const label = parts.join(" · ") || (ha.fresh === true ? "Frisk" : "Afventer");
  return {
    label,
    tone: state === "fresh" ? "ok" : stale > 0 || missing > 0 ? "warn" : "info",
  };
}

async function copySecret(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // fallback below
  }
  try {
    const el = document.createElement("textarea");
    el.value = text;
    el.setAttribute("readonly", "");
    el.style.position = "fixed";
    el.style.opacity = "0";
    document.body.appendChild(el);
    el.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(el);
    return ok;
  } catch {
    return false;
  }
}

export function AccessHaPanel({
  controller,
  auth,
  csrf,
}: {
  controller: Dict;
  auth: AuthState;
  csrf?: string | null;
}) {
  const [unitState, setUnitState] = useState<Dict>({});

  // API keys state
  const [listing, setListing] = useState<KeyListingResponse | null>(null);
  const [keysLoading, setKeysLoading] = useState(true);
  const [keysError, setKeysError] = useState("");
  const [keyBusy, setKeyBusy] = useState(false);

  const [newName, setNewName] = useState("");
  const [newScope, setNewScope] = useState<ApiScope>("control");
  const [newLanOnly, setNewLanOnly] = useState(true);
  const [newExpiresDays, setNewExpiresDays] = useState(0);
  const [createdKey, setCreatedKey] = useState<{ name: string; key: string } | null>(null);
  const [keyCopied, setKeyCopied] = useState("");

  // Kontrolrum SSO state
  const [sso, setSso] = useState<SsoStatus | null>(null);
  const [users, setUsers] = useState<UserRow[]>([]);
  const [peersInput, setPeersInput] = useState("");
  const [ssoLoading, setSsoLoading] = useState(true);
  const [ssoError, setSsoError] = useState("");
  const [ssoBusy, setSsoBusy] = useState(false);
  const [createdSsoKey, setCreatedSsoKey] = useState<string | null>(null);
  const [ssoCopied, setSsoCopied] = useState("");

  const isAdmin = !auth.enabled || auth.role === "admin";

  const loadAll = useCallback(async () => {
    setKeysLoading(isAdmin);
    setSsoLoading(isAdmin);
    setKeysError("");
    setSsoError("");

    const [stateRes, keysRes, ssoRes, usersRes] = await Promise.allSettled([
      fetchJson<Dict>("/state.json", 5000),
      isAdmin ? fetchJson<KeyListingResponse>("/api/access/keys", 6000) : Promise.resolve(null),
      isAdmin ? fetchJson<SsoStatus>("/api/auth/kontrolrum/status", 6000) : Promise.resolve(null),
      isAdmin ? fetchJson<{ users?: UserRow[] }>("/api/users", 6000) : Promise.resolve(null),
    ]);

    if (stateRes.status === "fulfilled") setUnitState(stateRes.value);
    if (isAdmin) {
      if (keysRes.status === "fulfilled" && keysRes.value) {
        setListing(keysRes.value);
      } else if (keysRes.status === "rejected") {
        setKeysError(keysRes.reason instanceof Error ? keysRes.reason.message : "Kunne ikke hente API-nøgler.");
      }
      if (ssoRes.status === "fulfilled" && ssoRes.value) {
        setSso(ssoRes.value);
        setPeersInput((ssoRes.value.peers ?? []).join(", "));
      } else if (ssoRes.status === "rejected") {
        setSsoError(ssoRes.reason instanceof Error ? ssoRes.reason.message : "Kunne ikke hente Kontrolrum-SSO.");
      }
      if (usersRes.status === "fulfilled" && usersRes.value) {
        setUsers(usersRes.value.users ?? []);
      }
    }

    setKeysLoading(false);
    setSsoLoading(false);
  }, [isAdmin]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleCreateKey = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = newName.trim();
    if (!trimmed || keyBusy) return;
    setKeyBusy(true);
    setKeysError("");
    setKeyCopied("");
    try {
      const res = await postJson<KeyListingResponse & { key: string }>(
        "/api/access/keys/create",
        {
          name: trimmed,
          scope: newScope,
          lan_only: newLanOnly,
          expires_days: newExpiresDays,
        },
        csrf,
      );
      setListing(res);
      setCreatedKey({ name: trimmed, key: res.key });
      setNewName("");
    } catch (err) {
      setKeysError(err instanceof Error ? err.message : "Kunne ikke oprette API-nøgle.");
    } finally {
      setKeyBusy(false);
    }
  };

  const handleDeleteKey = async (row: ApiKeyRow) => {
    if (keyBusy) return;
    if (!window.confirm(`Slet API-nøglen "${row.name}"? Programmer der bruger den mister straks adgang.`)) {
      return;
    }
    setKeyBusy(true);
    setKeysError("");
    try {
      const res = await postJson<KeyListingResponse>("/api/access/keys/delete", { id: row.id }, csrf);
      setListing(res);
    } catch (err) {
      setKeysError(err instanceof Error ? err.message : "Kunne ikke slette API-nøgle.");
    } finally {
      setKeyBusy(false);
    }
  };

  const runSsoAction = async (endpoint: string, body: Record<string, unknown>) => {
    setSsoBusy(true);
    setSsoError("");
    setSsoCopied("");
    try {
      const res = await postJson<{ status: SsoStatus; key?: string }>(
        `/api/auth/kontrolrum/${endpoint}`,
        body,
        csrf,
      );
      setSso(res.status);
      if (res.status?.peers) setPeersInput(res.status.peers.join(", "));
      if (res.key) setCreatedSsoKey(res.key);
      if (endpoint === "off") setCreatedSsoKey(null);
    } catch (err) {
      setSsoError(err instanceof Error ? err.message : "Kontrolrum-SSO handling fejlede.");
    } finally {
      setSsoBusy(false);
    }
  };

  // Home Assistant status derived from live controller + /state.json
  const haState = str(controller.ha_link_state ?? unitState.ha_link_state, "unknown");
  const haMeta = HA_LINK_META[haState] ?? { label: haState, tone: "info" };
  const haAge = num(controller.ha_link_age_seconds ?? unitState.ha_link_age_seconds);
  const haRoomsObj = (controller.smart_ha_rooms ?? controller.smart_rooms) as Record<string, Dict> | undefined;
  const activeRoomsCount = haRoomsObj && typeof haRoomsObj === "object" ? Object.keys(haRoomsObj).length : 0;
  const roomsHealth = haRoomsHealthSummary(controller);
  const smartOnline = controller.smart_inputs_online === true;
  const activeMaster = str(controller.active_master, "ukendt");
  const rs485Ok = controller.rs485_healthy === true;
  const writesAllowed = controller.hardware_writes_allowed === true;
  const busTraffic = unitState.bus_traffic === true;

  const keys = listing?.keys ?? [];

  // Combine /api/users, current auth.username and sso.users for user toggle list
  const knownUsernames = Array.from(
    new Set([
      ...users.map(u => u.username),
      ...(auth.username ? [auth.username] : []),
      ...(sso?.users ?? []),
    ]),
  ).filter(Boolean);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      {/* 1. Home Assistant Integration */}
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
                background: "var(--accent-teal-soft)",
                color: "var(--accent-teal)",
                flexShrink: 0,
              }}
              aria-hidden="true"
            >
              <Radio size={18} />
            </div>
            <div>
              <h2>Home Assistant-integration</h2>
              <p>Live forbindelsesstatus, rumfølere og lokal failover-sikkerhed</p>
            </div>
          </div>

          <button
            type="button"
            className="btn-secondary"
            onClick={() => void loadAll()}
          >
            <RefreshCw size={14} /> Opdatér
          </button>
        </div>

        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(185px, 1fr))",
            gap: 10,
            marginBottom: 14,
          }}
        >
          <div className="chart-stat-box">
            <span>HA-forbindelse</span>
            <div style={{ marginTop: 4 }}>
              <span className={`badge-pill ${haMeta.tone}`}>
                <span className={`status-dot ${haMeta.tone === "ok" ? "ok" : haMeta.tone === "err" ? "err" : "warn"}`} />
                {haMeta.label}
              </span>
            </div>
            <span style={{ marginTop: 4 }}>
              {haAge !== null ? `Kontakt ${fmtAge(haAge)}` : "Ingen kontakt registreret"}
            </span>
          </div>

          <div className="chart-stat-box">
            <span>Aktive HA-rum</span>
            <strong className="tabular">{fmtInt(activeRoomsCount)}</strong>
            <span style={{ marginTop: 2 }}>
              Rumdata: {smartOnline ? "modtages" : "offline / failover"}
            </span>
          </div>

          <div className="chart-stat-box">
            <span>Følersundhed</span>
            <div style={{ marginTop: 4 }}>
              <span className={`badge-pill ${roomsHealth.tone}`}>{roomsHealth.label}</span>
            </div>
            <span style={{ marginTop: 4 }}>
              Sidst input: {fmtAge(num(controller.smart_inputs_age_seconds))}
            </span>
          </div>

          <div className="chart-stat-box">
            <span>Busmaster & Failover</span>
            <strong style={{ fontSize: "0.95rem" }}>
              {activeMaster === "pi" ? "Raspberry Pi" : activeMaster === "hcp4" ? "HCP4-panel" : activeMaster}
            </strong>
            <span style={{ marginTop: 2 }}>
              RS485: {rs485Ok ? "sund" : "afventer"} · {busTraffic ? "aktiv trafik" : "stille"}
            </span>
          </div>
        </div>

        <div className="kv-list">
          <div className="kv-row">
            <span>Hardware-skrivning</span>
            <strong style={{ color: writesAllowed ? "var(--accent-teal)" : "var(--text-secondary)" }}>
              {writesAllowed ? "Tilladt (Pi styrer)" : "Blokeret (lytter passivt)"}
            </strong>
          </div>
          <div className="kv-row">
            <span>Failover-adfærd</span>
            <strong>
              {smartOnline
                ? "HA-rumdata styrer aktivt behov"
                : "Lokal automatik i anlægget kører selvstændigt"}
            </strong>
          </div>
        </div>
      </article>

      {/* 2. API-nøgler */}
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
              <KeyRound size={18} />
            </div>
            <div>
              <h2>API-nøgler</h2>
              <p>Opret og administrér adgangsnøgler til Home Assistant, Kontrolrum og scripts</p>
            </div>
          </div>
          <span className="badge-pill info">{keys.length} nøgler</span>
        </div>

        {keysError && (
          <div className="badge-pill err" role="alert" style={{ marginBottom: 12 }}>
            <AlertTriangle size={14} /> {keysError}
          </div>
        )}

        {createdKey && (
          <div
            role="status"
            style={{
              padding: "14px 16px",
              borderRadius: 14,
              background: "var(--accent-teal-soft)",
              border: "1px solid var(--accent-teal)",
              marginBottom: 16,
              display: "flex",
              flexDirection: "column",
              gap: 10,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
              <strong style={{ fontSize: "0.86rem", color: "var(--accent-teal)" }}>
                Ny nøgle oprettet til "{createdKey.name}" — kopiér den nu (vises kun én gang)
              </strong>
              <button
                type="button"
                className="btn-ghost"
                onClick={() => setCreatedKey(null)}
              >
                Luk
              </button>
            </div>
            <pre className="code-box">{createdKey.key}</pre>
            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
              <button
                type="button"
                className="btn-primary"
                onClick={() =>
                  void copySecret(createdKey.key).then(ok =>
                    setKeyCopied(ok ? "Kopieret til udklipsholder" : "Markér teksten og kopiér manuelt"),
                  )
                }
              >
                <Copy size={14} /> Kopiér nøgle
              </button>
              {keyCopied && (
                <span style={{ fontSize: "0.8rem", color: "var(--accent-teal)", fontWeight: 600 }}>
                  <Check size={14} style={{ verticalAlign: "text-bottom", marginRight: 4 }} />
                  {keyCopied}
                </span>
              )}
            </div>
          </div>
        )}

        <form onSubmit={e => void handleCreateKey(e)} style={{ marginBottom: 18 }}>
          <div className="form-grid" style={{ alignItems: "end" }}>
            <div className="field">
              <label htmlFor="ak-name">Navn på nøgle</label>
              <input
                id="ak-name"
                type="text"
                maxLength={48}
                placeholder="Fx Home Assistant"
                value={newName}
                onChange={e => setNewName(e.target.value)}
              />
            </div>

            <div className="field">
              <label htmlFor="ak-scope">Rettighed (scope)</label>
              <select
                id="ak-scope"
                value={newScope}
                onChange={e => setNewScope(e.target.value as ApiScope)}
              >
                <option value="read">Kun læse (read)</option>
                <option value="control">Læse og styre (control)</option>
                <option value="admin">Administrator (admin)</option>
              </select>
            </div>

            <div className="field">
              <label htmlFor="ak-expiry">Udløber</label>
              <select
                id="ak-expiry"
                value={newExpiresDays}
                onChange={e => setNewExpiresDays(Number(e.target.value))}
              >
                {EXPIRY_OPTIONS.map(opt => (
                  <option key={opt.days} value={opt.days}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>

            <label className="switch-row">
              <span style={{ fontSize: "0.82rem", fontWeight: 580 }}>Kun lokalnetværk (LAN)</span>
              <input
                type="checkbox"
                checked={newLanOnly}
                onChange={e => setNewLanOnly(e.target.checked)}
              />
            </label>
          </div>

          <div style={{ marginTop: 12 }}>
            <button
              type="submit"
              className="btn-primary"
              disabled={keyBusy || !newName.trim() || listing?.store === "legacy"}
            >
              <Plus size={14} /> {keyBusy ? "Opretter…" : "Opret API-nøgle"}
            </button>
          </div>
        </form>

        {keysLoading && !listing ? (
          <div style={{ fontSize: "0.84rem", color: "var(--text-secondary)" }}>Henter API-nøgler…</div>
        ) : keys.length === 0 ? (
          <div style={{ fontSize: "0.84rem", color: "var(--text-muted)" }}>
            Ingen API-nøgler oprettet endnu.
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Navn</th>
                  <th>Rettighed</th>
                  <th>Oprettet / Udløb</th>
                  <th>Sidst brugt</th>
                  <th>Handling</th>
                </tr>
              </thead>
              <tbody>
                {keys.map(row => (
                  <tr key={row.id}>
                    <td>
                      <strong>{row.name}</strong>
                      <div style={{ fontFamily: "var(--font-mono)", fontSize: "0.73rem", color: "var(--text-muted)" }}>
                        {row.prefix}…{row.hint} · {row.lan_only ? "Kun LAN" : "Også udefra"}
                      </div>
                    </td>
                    <td>
                      <span className={`badge-pill ${row.scope === "admin" ? "warn" : row.scope === "control" ? "blue" : "info"}`}>
                        {SCOPE_LABELS[row.scope] ?? row.scope}
                      </span>
                    </td>
                    <td style={{ fontSize: "0.8rem" }}>
                      <div>{fmtDate(row.created)}</div>
                      <div style={{ color: "var(--text-muted)", fontSize: "0.74rem" }}>
                        {row.expires ? `Udløber ${fmtDate(row.expires)}` : "Udløber aldrig"}
                      </div>
                    </td>
                    <td style={{ fontSize: "0.8rem" }}>
                      <div>{row.last_used ? fmtDate(row.last_used) : "Aldrig"}</div>
                      {row.last_ip && (
                        <div style={{ fontFamily: "var(--font-mono)", fontSize: "0.73rem", color: "var(--text-muted)" }}>
                          {row.last_ip}
                        </div>
                      )}
                    </td>
                    <td>
                      {!row.legacy && (
                        <button
                          type="button"
                          className="btn-ghost"
                          disabled={keyBusy}
                          onClick={() => void handleDeleteKey(row)}
                          style={{ color: "var(--accent-red)" }}
                          aria-label={`Slet ${row.name}`}
                        >
                          <Trash2 size={14} /> Slet
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </article>

      {/* 3. Kontrolrum-SSO */}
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
                background: "var(--accent-purple-soft)",
                color: "var(--accent-purple)",
                flexShrink: 0,
              }}
              aria-hidden="true"
            >
              <LogIn size={18} />
            </div>
            <div>
              <h2>Kontrolrum-SSO</h2>
              <p>Parret Single Sign-On for brugere fra Kontrolrum-serveren</p>
            </div>
          </div>

          {sso && (
            <span className={`badge-pill ${sso.enabled ? "ok" : "info"}`}>
              <ShieldCheck size={13} /> {sso.enabled ? "Slået til" : "Slået fra"}
            </span>
          )}
        </div>

        {ssoError && (
          <div className="badge-pill err" role="alert" style={{ marginBottom: 12 }}>
            <AlertTriangle size={14} /> {ssoError}
          </div>
        )}

        {createdSsoKey && (
          <div
            role="status"
            style={{
              padding: "14px 16px",
              borderRadius: 14,
              background: "var(--accent-purple-soft)",
              border: "1px solid var(--accent-purple)",
              marginBottom: 14,
              display: "flex",
              flexDirection: "column",
              gap: 10,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
              <strong style={{ fontSize: "0.85rem", color: "var(--accent-purple)" }}>
                Ny SSO-nøgle — indsæt i Kontrolrum (vises kun én gang)
              </strong>
              <button type="button" className="btn-ghost" onClick={() => setCreatedSsoKey(null)}>
                Luk
              </button>
            </div>
            <pre className="code-box">{createdSsoKey}</pre>
            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
              <button
                type="button"
                className="btn-primary"
                onClick={() =>
                  void copySecret(createdSsoKey).then(ok =>
                    setSsoCopied(ok ? "Kopieret" : "Markér og kopiér selv"),
                  )
                }
              >
                <Copy size={14} /> Kopiér SSO-nøgle
              </button>
              {ssoCopied && <span style={{ fontSize: "0.8rem", fontWeight: 600 }}>{ssoCopied}</span>}
            </div>
          </div>
        )}

        {ssoLoading && !sso ? (
          <div style={{ fontSize: "0.84rem", color: "var(--text-secondary)" }}>Henter SSO-status…</div>
        ) : sso ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            <div className="kv-list">
              <div className="kv-row">
                <span>Parret fingeraftryk</span>
                <strong style={{ fontFamily: "var(--font-mono)", fontSize: "0.8rem" }}>
                  {sso.enabled && sso.fingerprint ? sso.fingerprint : "Ingen aktiv nøgle"}
                </strong>
              </div>
              <div className="kv-row">
                <span>Senest brugt</span>
                <strong>
                  {sso.last_used
                    ? `${fmtDate(sso.last_used.at)} · ${sso.last_used.user} (${sso.last_used.ip})`
                    : "Aldrig brugt"}
                </strong>
              </div>
              {sso.rejected_ip && (
                <div className="kv-row">
                  <span>Seneste afviste forsøg</span>
                  <strong style={{ color: "var(--accent-amber)" }}>
                    {sso.rejected_ip} ({sso.rejected_text})
                  </strong>
                </div>
              )}
            </div>

            {/* Peers IP form */}
            <form
              onSubmit={e => {
                e.preventDefault();
                void runSsoAction("peers", { ips: peersInput });
              }}
              style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "end" }}
            >
              <div className="field" style={{ flex: "1 1 260px" }}>
                <label htmlFor="sso-peers">Tilladte Kontrolrum-IP’er (komma-separeret)</label>
                <input
                  id="sso-peers"
                  type="text"
                  placeholder="Fx kontrolrum-ip"
                  value={peersInput}
                  onChange={e => setPeersInput(e.target.value)}
                />
              </div>
              <button type="submit" className="btn-secondary" disabled={ssoBusy}>
                Gem adresser
              </button>
            </form>

            {/* User toggles */}
            <div>
              <div style={{ fontSize: "0.8rem", fontWeight: 600, color: "var(--text-secondary)", marginBottom: 8 }}>
                Brugere med adgang via Kontrolrum-SSO
              </div>
              {knownUsernames.length === 0 ? (
                <div style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>
                  Ingen brugere fundet.
                </div>
              ) : (
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "repeat(auto-fill, minmax(210px, 1fr))",
                    gap: 8,
                  }}
                >
                  {knownUsernames.map(username => {
                    const allowed = (sso.users ?? []).some(
                      u => u.toLowerCase() === username.toLowerCase(),
                    );
                    const userObj = users.find(u => u.username.toLowerCase() === username.toLowerCase());
                    return (
                      <label key={username} className="switch-row">
                        <span>
                          <strong style={{ fontSize: "0.83rem" }}>{username}</strong>
                          {userObj?.role && (
                            <small style={{ display: "block", fontSize: "0.72rem", color: "var(--text-muted)" }}>
                              {userObj.role}
                            </small>
                          )}
                        </span>
                        <input
                          type="checkbox"
                          disabled={ssoBusy}
                          checked={allowed}
                          onChange={e =>
                            void runSsoAction("user", { username, allowed: e.target.checked })
                          }
                        />
                      </label>
                    );
                  })}
                </div>
              )}
            </div>

            <div style={{ display: "flex", flexWrap: "wrap", gap: 10 }}>
              <button
                type="button"
                className="btn-secondary"
                disabled={ssoBusy}
                onClick={() => void runSsoAction("key", {})}
              >
                <RefreshCw size={14} /> {sso.enabled ? "Dan ny SSO-nøgle" : "Aktivér & dan SSO-nøgle"}
              </button>

              {sso.enabled && (
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={ssoBusy}
                  style={{ borderColor: "var(--accent-red)", color: "var(--accent-red)" }}
                  onClick={() => {
                    if (window.confirm("Slå Kontrolrum-SSO fra? Den nuværende SSO-nøgle slettes.")) {
                      void runSsoAction("off", {});
                    }
                  }}
                >
                  Slå SSO fra
                </button>
              )}
            </div>
          </div>
        ) : null}
      </article>
      <TailscaleAccessCard csrf={csrf} isAdmin={isAdmin} />
    </div>
  );
}
