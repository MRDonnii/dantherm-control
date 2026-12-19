import { useCallback, useEffect, useState } from "react";
import { Check, Copy, KeyRound, ShieldCheck } from "lucide-react";
import { fetchJson, postJson } from "../api";

interface TwoFactorStatus {
  enabled: boolean;
  mode: "external" | "always";
  recovery_remaining: number;
}

interface SetupData {
  secret: string;
  otpauth_uri: string;
}

export function TwoFactorCard({ csrf }: { csrf?: string | null }) {
  const [st, setSt] = useState<TwoFactorStatus | null>(null);
  const [setup, setSetup] = useState<SetupData | null>(null);
  const [code, setCode] = useState("");
  const [mode, setMode] = useState<"external" | "always">("external");
  const [recovery, setRecovery] = useState<string[]>([]);
  const [disablePw, setDisablePw] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);

  const load = useCallback(async () => {
    try {
      const data = await fetchJson<TwoFactorStatus>("/api/auth/2fa/status");
      setSt(data);
      setMode(data.mode === "always" ? "always" : "external");
    } catch {
      /* ignore when auth is off */
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const startSetup = async () => {
    setBusy(true);
    setError("");
    setNotice("");
    setRecovery([]);
    try {
      const res = await postJson<SetupData>("/api/auth/2fa/setup", {}, csrf ?? null);
      setSetup(res);
      setCode("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kunne ikke starte 2FA-opsætning");
    } finally {
      setBusy(false);
    }
  };

  const confirmEnable = async () => {
    setBusy(true);
    setError("");
    try {
      const res = await postJson<TwoFactorStatus & { recovery_codes: string[] }>(
        "/api/auth/2fa/enable",
        { code, mode },
        csrf ?? null
      );
      setSt({ enabled: res.enabled, mode: res.mode, recovery_remaining: res.recovery_remaining });
      setRecovery(res.recovery_codes || []);
      setSetup(null);
      setCode("");
      setNotice("To-faktor-login er slået til. Gem dine engangs-gendannelseskoder et sikkert sted.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kunne ikke aktivere 2FA");
    } finally {
      setBusy(false);
    }
  };

  const updateMode = async (nextMode: "external" | "always") => {
    setBusy(true);
    setError("");
    try {
      const res = await postJson<TwoFactorStatus>("/api/auth/2fa/mode", { mode: nextMode }, csrf ?? null);
      setSt(res);
      setMode(res.mode);
      setNotice("Indstilling for to-faktor-login er gemt.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kunne ikke gemme indstilling");
    } finally {
      setBusy(false);
    }
  };

  const disable = async () => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const res = await postJson<TwoFactorStatus>(
        "/api/auth/2fa/disable",
        { current_password: disablePw },
        csrf ?? null
      );
      setSt(res);
      setDisablePw("");
      setRecovery([]);
      setNotice("To-faktor-login er slået fra.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kunne ikke slå 2FA fra");
    } finally {
      setBusy(false);
    }
  };

  const copyText = async (txt: string) => {
    try {
      await navigator.clipboard.writeText(txt);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      /* ignore */
    }
  };

  return (
    <article className="panel-card">
      <div className="panel-head">
        <div>
          <h3>
            <ShieldCheck size={16} /> To-faktor-login (TOTP 2FA)
          </h3>
          <p className="muted small">
            Beskyt kontoen med 6-cifret engangskode (Apple Adgangskoder, Google Authenticator m.fl.) ved login via Tailscale HTTPS eller overalt.
          </p>
        </div>
        <span className={st?.enabled ? "status-badge is-ok" : "status-badge"}>
          {st?.enabled ? "Aktiv" : "Fra"}
        </span>
      </div>

      {error && (
        <div className="panel-alert is-error" role="alert">
          {error}
        </div>
      )}
      {notice && !error && (
        <div className="panel-alert is-ok" role="status">
          {notice}
        </div>
      )}

      {recovery.length > 0 && (
        <div className="panel-alert is-warn">
          <strong>Gendannelseskoder (vises kun én gang):</strong>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(120px, 1fr))", gap: 6, marginTop: 8, fontFamily: "monospace" }}>
            {recovery.map(c => (
              <span key={c}>{c}</span>
            ))}
          </div>
          <div style={{ marginTop: 8 }}>
            <button type="button" className="btn-secondary" onClick={() => void copyText(recovery.join("\n"))}>
              {copied ? <Check size={14} /> : <Copy size={14} />} {copied ? "Kopieret" : "Kopiér koder"}
            </button>
          </div>
        </div>
      )}

      {!st?.enabled && !setup && (
        <div className="panel-actions">
          <button type="button" className="btn-primary" disabled={busy} onClick={() => void startSetup()}>
            <KeyRound size={14} /> Opsæt to-faktor-login
          </button>
        </div>
      )}

      {setup && (
        <div className="panel-form">
          <p className="muted small">
            Tilføj nøglen i din autentificerings-app (fx Apple Adgangskoder, 1Password eller Google Authenticator), og bekræft med den 6-cifrede kode:
          </p>
          <div className="field-row">
            <span>Hemmelig nøgle (Base32)</span>
            <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
              <code style={{ fontSize: "0.95rem", letterSpacing: "0.06em" }}>{setup.secret}</code>
              <button type="button" className="btn-secondary" onClick={() => void copyText(setup.secret)}>
                {copied ? <Check size={14} /> : <Copy size={14} />} Kopiér
              </button>
              <a className="btn-secondary" href={setup.otpauth_uri}>
                Åbn i kode-app
              </a>
            </div>
          </div>
          <label className="field-row">
            <span>Hvornår kræves 2FA?</span>
            <select value={mode} onChange={e => setMode(e.target.value as "external" | "always")}>
              <option value="external">Kun udefra (Tailscale HTTPS / proxy) – anbefalet</option>
              <option value="always">Altid (også på hjemmenetværket)</option>
            </select>
          </label>
          <label className="field-row">
            <span>6-cifret kode fra appen</span>
            <input
              type="text"
              inputMode="numeric"
              maxLength={8}
              placeholder="123456"
              value={code}
              onChange={e => setCode(e.target.value)}
            />
          </label>
          <div className="panel-actions">
            <button type="button" className="btn-primary" disabled={busy || code.trim().length < 6} onClick={() => void confirmEnable()}>
              Bekræft og aktivér 2FA
            </button>
            <button type="button" className="btn-secondary" onClick={() => setSetup(null)}>
              Annuller
            </button>
          </div>
        </div>
      )}

      {st?.enabled && (
        <div className="panel-form">
          <p className="muted small">
            Ubrugte engangs-gendannelseskoder: <strong>{st.recovery_remaining}</strong>
          </p>
          <label className="field-row">
            <span>Hvornår kræves 2FA?</span>
            <select
              value={mode}
              disabled={busy}
              onChange={e => void updateMode(e.target.value as "external" | "always")}
            >
              <option value="external">Kun udefra (Tailscale HTTPS / proxy)</option>
              <option value="always">Altid (også på hjemmenetværket)</option>
            </select>
          </label>
          <label className="field-row">
            <span>Nuværende adgangskode (for at slå 2FA fra)</span>
            <input
              type="password"
              value={disablePw}
              placeholder="Adgangskode"
              onChange={e => setDisablePw(e.target.value)}
            />
          </label>
          <div className="panel-actions">
            <button
              type="button"
              className="btn-secondary"
              disabled={busy || !disablePw}
              style={{ borderColor: "var(--accent-red)", color: "var(--accent-red)" }}
              onClick={() => void disable()}
            >
              Slå to-faktor-login fra
            </button>
          </div>
        </div>
      )}
    </article>
  );
}
