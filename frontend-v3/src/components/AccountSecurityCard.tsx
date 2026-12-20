import { useEffect, useState } from "react";
import { KeyRound, Save, Shield } from "lucide-react";
import { postJson } from "../api";
import type { AuthState } from "../types";
import { MIN_PASSWORD_LEN, ROLE_LABELS } from "./accountShared";
import { CardHeader } from "./FeatureCard";

/** Min konto & sikkerhed: brugernavn, e-mail, adgangskode og (administrator) kravet om login. */
export function AccountSecurityCard({ auth, csrf }: { auth: AuthState; csrf?: string | null }) {
  const effectiveCsrf = csrf ?? auth.csrf ?? null;
  const isAdmin = auth.role === "admin" || auth.enabled === false;

  // 1. Account & security state
  const [accUsername, setAccUsername] = useState(auth.username ?? "");
  const [accEmail, setAccEmail] = useState(auth.email ?? "");
  const [accCurrentPw, setAccCurrentPw] = useState("");
  const [accNewPw, setAccNewPw] = useState("");
  const [accConfirmPw, setAccConfirmPw] = useState("");
  const [authEnabled, setAuthEnabled] = useState(auth.enabled !== false);
  const [accBusy, setAccBusy] = useState(false);
  const [accNotice, setAccNotice] = useState("");
  const [accError, setAccError] = useState("");

  useEffect(() => {
    setAccUsername(auth.username ?? "");
    setAccEmail(auth.email ?? "");
    setAuthEnabled(auth.enabled !== false);
  }, [auth.username, auth.email, auth.enabled]);

  const handleSaveAccount = async () => {
    setAccError("");
    setAccNotice("");
    if (!accCurrentPw) {
      setAccError("Skriv din nuværende adgangskode for at gemme ændringer.");
      return;
    }
    if (accNewPw && accNewPw.length < MIN_PASSWORD_LEN) {
      setAccError(`Ny adgangskode skal være mindst ${MIN_PASSWORD_LEN} tegn.`);
      return;
    }
    if (accNewPw && accNewPw !== accConfirmPw) {
      setAccError("De nye adgangskoder er ikke ens.");
      return;
    }
    setAccBusy(true);
    const renamed = accUsername.trim() !== (auth.username ?? "");
    try {
      await postJson(
        "/api/auth/settings",
        {
          current_password: accCurrentPw,
          username: accUsername.trim(),
          password: accNewPw,
          email: accEmail.trim(),
          ...(isAdmin ? { enabled: authEnabled } : {}),
        },
        effectiveCsrf,
      );
      setAccCurrentPw("");
      setAccNewPw("");
      setAccConfirmPw("");
      if ((accNewPw || renamed) && auth.enabled !== false) {
        setAccNotice("Gemt. Du sendes til login-siden om et øjeblik…");
        window.setTimeout(() => {
          window.location.assign("/login");
        }, 1400);
        return;
      }
      setAccNotice("Kontoindstillinger er gemt.");
    } catch (err) {
      setAccError(err instanceof Error ? err.message : "Kunne ikke gemme kontoindstillinger.");
    } finally {
      setAccBusy(false);
    }
  };

  return (
  <article className="s-card">
    <CardHeader
      icon={<KeyRound size={18} />}
      title="Min konto & sikkerhed"
      description="Opdatér dit brugernavn, e-mail til gendannelse, adgangskode og login-beskyttelse."
    />

    <div className="summary-grid">
      <div className="summary-tile">
        <span>Logget ind som</span>
        <strong>{auth.username || "—"}</strong>
      </div>
      <div className="summary-tile">
        <span>Rolle</span>
        <strong>{auth.role ? ROLE_LABELS[auth.role] ?? auth.role : "—"}</strong>
      </div>
      <div className="summary-tile">
        <span>Login-beskyttelse</span>
        <strong>{auth.enabled === false ? "Deaktiveret" : "Aktiveret"}</strong>
      </div>
      <div className="summary-tile">
        <span>Glemt adgangskode</span>
        <strong>{auth.password_reset_available ? "Klar via mail" : "Ikke sat op"}</strong>
      </div>
    </div>

    <div className="form-grid">
      <div className="field">
        <label htmlFor="acc-username">Brugernavn</label>
        <input
          id="acc-username"
          type="text"
          autoComplete="username"
          value={accUsername}
          onChange={e => setAccUsername(e.target.value)}
        />
      </div>
      <div className="field">
        <label htmlFor="acc-email">E-mail</label>
        <input
          id="acc-email"
          type="email"
          autoComplete="email"
          placeholder="navn@eksempel.dk"
          value={accEmail}
          onChange={e => setAccEmail(e.target.value)}
        />
      </div>
      <div className="field">
        <label htmlFor="acc-new-pw">Ny adgangskode (min. 10 tegn)</label>
        <input
          id="acc-new-pw"
          type="password"
          autoComplete="new-password"
          placeholder="Uændret"
          value={accNewPw}
          onChange={e => setAccNewPw(e.target.value)}
        />
      </div>
      <div className="field">
        <label htmlFor="acc-confirm-pw">Gentag ny adgangskode</label>
        <input
          id="acc-confirm-pw"
          type="password"
          autoComplete="new-password"
          value={accConfirmPw}
          onChange={e => setAccConfirmPw(e.target.value)}
        />
      </div>
      <div className="field">
        <label htmlFor="acc-current-pw">Nuværende adgangskode</label>
        <input
          id="acc-current-pw"
          type="password"
          autoComplete="current-password"
          value={accCurrentPw}
          onChange={e => setAccCurrentPw(e.target.value)}
        />
      </div>
    </div>

    {isAdmin && (
      <div className="panel-actions">
        <label className="switch-row">
          <span>
            <Shield size={14} /> Kræv login for at bruge WebUI
          </span>
          <input
            type="checkbox"
            checked={authEnabled}
            onChange={e => setAuthEnabled(e.target.checked)}
          />
        </label>
      </div>
    )}

    {isAdmin && !authEnabled && (
      <div className="panel-alert is-warn" role="status">
        Uden login har alle på netværket fuld administratoradgang til WebUI og indstillinger.
      </div>
    )}
    {accError && (
      <div className="panel-alert is-error" role="alert">
        {accError}
      </div>
    )}
    {accNotice && !accError && (
      <div className="panel-alert is-ok" role="status">
        {accNotice}
      </div>
    )}

    <div className="panel-actions">
      <button type="button" className="btn-primary" disabled={accBusy} onClick={() => void handleSaveAccount()}>
        <Save size={14} /> {accBusy ? "Gemmer…" : "Gem konto"}
      </button>
    </div>
  </article>
  );
}
