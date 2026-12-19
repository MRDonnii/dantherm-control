import { useCallback, useEffect, useState } from "react";
import { KeyRound, Mail, Pencil, Save, Send, Shield, Trash2, UserPlus, Users } from "lucide-react";
import { fetchJson, postJson } from "../api";
import type { AuthState } from "../types";
import { TwoFactorCard } from "./TwoFactorCard";
import { PushNotificationsCard } from "./PushNotificationsCard";

type UserRole = "user" | "technician" | "admin";

interface UserRow {
  username: string;
  role: UserRole;
  email: string;
  disabled: boolean;
  expires_at: number | null;
  expired: boolean;
  created_at?: number | null;
  last_login?: number | null;
}

interface MailLogEntry {
  time: number;
  kind: string;
  subject: string;
  recipients: number;
  ok: boolean;
  error?: string | null;
}

interface MailSettings {
  enabled: boolean;
  host: string;
  port: number;
  security: "starttls" | "ssl" | "none";
  username: string;
  password_set: boolean;
  from_address: string;
  from_name: string;
  recipients: string[];
  alerts_enabled: boolean;
  alert_min_severity: "info" | "warning" | "critical";
  alert_resolved: boolean;
  alert_repeat_hours: number;
  password_reset_enabled: boolean;
  base_url: string;
  configured: boolean;
  log: MailLogEntry[];
}

export interface AccountUsersMailPanelProps {
  auth: AuthState;
  csrf?: string | null;
}

const ROLE_LABELS: Record<string, string> = {
  admin: "Administrator",
  technician: "Tekniker",
  user: "Bruger",
};

const ROLE_HELP: Record<UserRole, string> = {
  admin: "Fuld adgang – inkl. brugere, mail og om login er slået til.",
  technician: "Alt teknisk: avanceret regulering, følere, diagnostik, opdateringer og mail.",
  user: "Daglig brug: driftstilstand, trin, boost, bypass, frikøling og historik.",
};

const SMTP_PRESETS: Record<string, { label: string; host: string; port: number; security: MailSettings["security"] }> = {
  gmail: { label: "Gmail", host: "smtp.gmail.com", port: 587, security: "starttls" },
  outlook: { label: "Outlook.com / Hotmail", host: "smtp-mail.outlook.com", port: 587, security: "starttls" },
  office365: { label: "Microsoft 365", host: "smtp.office365.com", port: 587, security: "starttls" },
  icloud: { label: "iCloud", host: "smtp.mail.me.com", port: 587, security: "starttls" },
  one: { label: "one.com", host: "send.one.com", port: 465, security: "ssl" },
};

const MIN_PASSWORD_LEN = 10;

function formatDateTime(epoch: number | null | undefined): string {
  if (!epoch) return "—";
  return new Date(epoch * 1000).toLocaleString("da-DK", {
    dateStyle: "short",
    timeStyle: "short",
  });
}

function dateToEpoch(value: string): number | null {
  if (!value) return null;
  const ts = new Date(`${value}T23:59:59`).getTime();
  return Number.isFinite(ts) ? Math.floor(ts / 1000) : null;
}

function epochToDate(value: number | null | undefined): string {
  if (!value) return "";
  const d = new Date(value * 1000);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export function AccountUsersMailPanel({ auth, csrf }: AccountUsersMailPanelProps) {
  const effectiveCsrf = csrf ?? auth.csrf ?? null;
  const isAdmin = auth.role === "admin" || auth.enabled === false;
  const canMail = isAdmin || auth.role === "technician";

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

  // 2. Users & roles (admin)
  const [users, setUsers] = useState<UserRow[]>([]);
  const [usersLoading, setUsersLoading] = useState(false);
  const [usersBusy, setUsersBusy] = useState(false);
  const [usersNotice, setUsersNotice] = useState("");
  const [usersError, setUsersError] = useState("");
  const [editingUser, setEditingUser] = useState<string | null>(null);
  const [editForm, setEditForm] = useState<{
    username: string;
    role: UserRole;
    email: string;
    disabled: boolean;
    expires: string;
    password: string;
    confirm: string;
  }>({
    username: "",
    role: "user",
    email: "",
    disabled: false,
    expires: "",
    password: "",
    confirm: "",
  });

  const [newUser, setNewUser] = useState<{
    username: string;
    role: UserRole;
    email: string;
    expires: string;
    password: string;
    confirm: string;
  }>({
    username: "",
    role: "user",
    email: "",
    expires: "",
    password: "",
    confirm: "",
  });

  const loadUsers = useCallback(async () => {
    if (!isAdmin) return;
    setUsersLoading(true);
    setUsersError("");
    try {
      const res = await fetchJson<{ users?: UserRow[] }>("/api/users");
      setUsers(Array.isArray(res.users) ? res.users : []);
    } catch (err) {
      setUsersError(err instanceof Error ? err.message : "Kunne ikke hente brugere.");
    } finally {
      setUsersLoading(false);
    }
  }, [isAdmin]);

  useEffect(() => {
    void loadUsers();
  }, [loadUsers]);

  const isSelf = (username: string) => username.toLowerCase() === (auth.username ?? "").toLowerCase();

  const handleInlineRoleChange = async (user: UserRow, role: UserRole) => {
    setUsersBusy(true);
    setUsersError("");
    setUsersNotice("");
    try {
      const res = await postJson<{ users?: UserRow[] }>(
        "/api/users/update",
        { username: user.username, role },
        effectiveCsrf,
      );
      if (Array.isArray(res.users)) setUsers(res.users);
      setUsersNotice(`Rolle opdateret for ${user.username}.`);
    } catch (err) {
      setUsersError(err instanceof Error ? err.message : "Kunne ikke opdatere bruger.");
    } finally {
      setUsersBusy(false);
    }
  };

  const handleToggleDisable = async (user: UserRow) => {
    setUsersBusy(true);
    setUsersError("");
    setUsersNotice("");
    try {
      const res = await postJson<{ users?: UserRow[] }>(
        "/api/users/update",
        { username: user.username, disabled: !user.disabled },
        effectiveCsrf,
      );
      if (Array.isArray(res.users)) setUsers(res.users);
      setUsersNotice(user.disabled ? `${user.username} er aktiveret.` : `${user.username} er deaktiveret.`);
    } catch (err) {
      setUsersError(err instanceof Error ? err.message : "Kunne ikke opdatere brugerstatus.");
    } finally {
      setUsersBusy(false);
    }
  };

  const startEditUser = (user: UserRow) => {
    setEditingUser(user.username);
    setEditForm({
      username: user.username,
      role: user.role,
      email: user.email ?? "",
      disabled: user.disabled,
      expires: epochToDate(user.expires_at),
      password: "",
      confirm: "",
    });
  };

  const handleSaveEditUser = async () => {
    setUsersError("");
    setUsersNotice("");
    if (editForm.password && editForm.password.length < MIN_PASSWORD_LEN) {
      setUsersError(`Adgangskode skal være mindst ${MIN_PASSWORD_LEN} tegn.`);
      return;
    }
    if (editForm.password !== editForm.confirm) {
      setUsersError("Adgangskoderne er ikke ens.");
      return;
    }
    setUsersBusy(true);
    try {
      const res = await postJson<{ users?: UserRow[] }>(
        "/api/users/update",
        {
          username: editForm.username,
          role: editForm.role,
          email: editForm.email.trim(),
          disabled: editForm.disabled,
          expires_at: dateToEpoch(editForm.expires),
          ...(editForm.password ? { password: editForm.password } : {}),
        },
        effectiveCsrf,
      );
      if (Array.isArray(res.users)) setUsers(res.users);
      setEditingUser(null);
      setUsersNotice(`Brugeren ${editForm.username} er opdateret.`);
    } catch (err) {
      setUsersError(err instanceof Error ? err.message : "Kunne ikke gemme bruger.");
    } finally {
      setUsersBusy(false);
    }
  };

  const handleDeleteUser = async (user: UserRow) => {
    if (!window.confirm(`Slet brugeren ${user.username}? Brugeren logges ud med det samme.`)) return;
    setUsersBusy(true);
    setUsersError("");
    setUsersNotice("");
    try {
      const res = await postJson<{ users?: UserRow[] }>(
        "/api/users/delete",
        { username: user.username },
        effectiveCsrf,
      );
      if (Array.isArray(res.users)) setUsers(res.users);
      setUsersNotice(`Brugeren ${user.username} er slettet.`);
    } catch (err) {
      setUsersError(err instanceof Error ? err.message : "Kunne ikke slette bruger.");
    } finally {
      setUsersBusy(false);
    }
  };

  const handleSendReset = async (user: UserRow) => {
    setUsersBusy(true);
    setUsersError("");
    setUsersNotice("");
    try {
      await postJson("/api/users/send-reset", { username: user.username }, effectiveCsrf);
      setUsersNotice(`Link til nulstilling af adgangskode er sendt til ${user.email}.`);
    } catch (err) {
      setUsersError(err instanceof Error ? err.message : "Kunne ikke sende nulstillingslink.");
    } finally {
      setUsersBusy(false);
    }
  };

  const handleCreateUser = async () => {
    setUsersError("");
    setUsersNotice("");
    if (!newUser.username.trim()) {
      setUsersError("Angiv et brugernavn.");
      return;
    }
    if (newUser.password.length < MIN_PASSWORD_LEN) {
      setUsersError(`Adgangskode skal være mindst ${MIN_PASSWORD_LEN} tegn.`);
      return;
    }
    if (newUser.password !== newUser.confirm) {
      setUsersError("Adgangskoderne er ikke ens.");
      return;
    }
    setUsersBusy(true);
    try {
      const res = await postJson<{ users?: UserRow[] }>(
        "/api/users/create",
        {
          username: newUser.username.trim(),
          role: newUser.role,
          email: newUser.email.trim(),
          password: newUser.password,
          expires_at: dateToEpoch(newUser.expires),
        },
        effectiveCsrf,
      );
      if (Array.isArray(res.users)) setUsers(res.users);
      setUsersNotice(`Brugeren ${newUser.username.trim()} er oprettet.`);
      setNewUser({ username: "", role: "user", email: "", expires: "", password: "", confirm: "" });
    } catch (err) {
      setUsersError(err instanceof Error ? err.message : "Kunne ikke oprette bruger.");
    } finally {
      setUsersBusy(false);
    }
  };

  // 3. Mail & alarms
  const [mail, setMail] = useState<MailSettings | null>(null);
  const [mailForm, setMailForm] = useState<Partial<MailSettings>>({});
  const [recipientsText, setRecipientsText] = useState("");
  const [smtpPassword, setSmtpPassword] = useState("");
  const [mailLoading, setMailLoading] = useState(false);
  const [mailBusy, setMailBusy] = useState(false);
  const [mailNotice, setMailNotice] = useState("");
  const [mailError, setMailError] = useState("");

  const applyMail = (next: MailSettings) => {
    setMail(next);
    setMailForm(next);
    setRecipientsText((next.recipients ?? []).join(", "));
  };

  const loadMail = useCallback(async () => {
    if (!canMail) return;
    setMailLoading(true);
    setMailError("");
    try {
      const next = await fetchJson<MailSettings>("/api/mail");
      applyMail(next);
    } catch (err) {
      setMailError(err instanceof Error ? err.message : "Kunne ikke hente mailindstillinger.");
    } finally {
      setMailLoading(false);
    }
  }, [canMail]);

  useEffect(() => {
    void loadMail();
  }, [loadMail]);

  const setMailField = <K extends keyof MailSettings>(key: K, value: MailSettings[K]) => {
    setMailForm(prev => ({ ...prev, [key]: value }));
  };

  const handleSaveMail = async () => {
    setMailBusy(true);
    setMailError("");
    setMailNotice("");
    try {
      const next = await postJson<MailSettings>(
        "/api/mail/settings",
        {
          enabled: mailForm.enabled === true,
          host: mailForm.host ?? "",
          port: Number(mailForm.port) || 587,
          security: mailForm.security ?? "starttls",
          username: mailForm.username ?? "",
          ...(smtpPassword ? { password: smtpPassword } : {}),
          from_address: mailForm.from_address ?? "",
          from_name: mailForm.from_name ?? "",
          recipients: recipientsText,
          alerts_enabled: mailForm.alerts_enabled === true,
          alert_min_severity: mailForm.alert_min_severity ?? "warning",
          alert_resolved: mailForm.alert_resolved === true,
          alert_repeat_hours: Number(mailForm.alert_repeat_hours) || 0,
          password_reset_enabled: mailForm.password_reset_enabled === true,
          base_url: mailForm.base_url ?? "",
        },
        effectiveCsrf,
      );
      applyMail(next);
      setSmtpPassword("");
      setMailNotice("Mailindstillinger er gemt.");
    } catch (err) {
      setMailError(err instanceof Error ? err.message : "Kunne ikke gemme mailindstillinger.");
    } finally {
      setMailBusy(false);
    }
  };

  const handleTestMail = async () => {
    setMailBusy(true);
    setMailError("");
    setMailNotice("");
    try {
      const res = await postJson<{ mail?: MailSettings }>("/api/mail/test", {}, effectiveCsrf);
      if (res.mail) applyMail(res.mail);
      setMailNotice("Testmail sendt. Tjek indbakke og eventuelt spamfilter.");
    } catch (err) {
      setMailError(err instanceof Error ? err.message : "Kunne ikke sende testmail.");
      void loadMail();
    } finally {
      setMailBusy(false);
    }
  };

  const userStatusBadge = (u: UserRow) => {
    if (u.disabled) return <span className="status-badge is-bad">Deaktiv</span>;
    if (u.expired) return <span className="status-badge is-warn">Udløbet</span>;
    if (u.expires_at) {
      return (
        <span className="status-badge is-info">
          Aktiv til {new Date(u.expires_at * 1000).toLocaleDateString("da-DK")}
        </span>
      );
    }
    return <span className="status-badge is-ok">Aktiv</span>;
  };

  return (
    <div className="panel-stack">
      {/* Card 1: Min konto & sikkerhed */}
      <article className="s-card">
        <div className="s-card-head">
          <div>
            <h3>Min konto &amp; sikkerhed</h3>
            <p>Opdatér dit brugernavn, e-mail til gendannelse, adgangskode og login-beskyttelse.</p>
          </div>
          <KeyRound size={18} />
        </div>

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

      {/* Card 2: Brugere & roller (admin) */}
      <article className="s-card">
        <div className="s-card-head">
          <div>
            <h3>Brugere &amp; roller</h3>
            <p>Administrér brugere, roller, adgangsstatus og nulstilling af adgangskode.</p>
          </div>
          <Users size={18} />
        </div>

        {!isAdmin ? (
          <div className="panel-alert">
            Kun administratorer kan oprette og administrere andre brugere.
          </div>
        ) : (
          <>
            <div className="role-cards-grid">
              {(["admin", "technician", "user"] as UserRole[]).map(role => (
                <div key={role} className="role-info-tile">
                  <strong>{ROLE_LABELS[role]}</strong>
                  <span>{ROLE_HELP[role]}</span>
                </div>
              ))}
            </div>

            {usersError && (
              <div className="panel-alert is-error" role="alert">
                {usersError}
              </div>
            )}
            {usersNotice && !usersError && (
              <div className="panel-alert is-ok" role="status">
                {usersNotice}
              </div>
            )}

            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Brugernavn</th>
                    <th>Rolle</th>
                    <th>E-mail</th>
                    <th>Status</th>
                    <th>Sidste login</th>
                    <th className="cell-actions">Handlinger</th>
                  </tr>
                </thead>
                <tbody>
                  {usersLoading ? (
                    <tr>
                      <td colSpan={6}>Henter brugere…</td>
                    </tr>
                  ) : users.length === 0 ? (
                    <tr>
                      <td colSpan={6}>Ingen brugere fundet.</td>
                    </tr>
                  ) : (
                    users.map(u => {
                      const self = isSelf(u.username);
                      if (editingUser === u.username) {
                        return (
                          <tr key={u.username}>
                            <td colSpan={6}>
                              <div className="user-edit-box">
                                <strong>Redigér {u.username}</strong>
                                <div className="form-grid">
                                  <div className="field">
                                    <label htmlFor={`edit-role-${u.username}`}>Rolle</label>
                                    <select
                                      id={`edit-role-${u.username}`}
                                      value={editForm.role}
                                      disabled={self}
                                      onChange={e => setEditForm(prev => ({ ...prev, role: e.target.value as UserRole }))}
                                    >
                                      <option value="user">Bruger</option>
                                      <option value="technician">Tekniker</option>
                                      <option value="admin">Administrator</option>
                                    </select>
                                  </div>
                                  <div className="field">
                                    <label htmlFor={`edit-email-${u.username}`}>E-mail</label>
                                    <input
                                      id={`edit-email-${u.username}`}
                                      type="email"
                                      value={editForm.email}
                                      onChange={e => setEditForm(prev => ({ ...prev, email: e.target.value }))}
                                    />
                                  </div>
                                  <div className="field">
                                    <label htmlFor={`edit-exp-${u.username}`}>Udløbsdato</label>
                                    <input
                                      id={`edit-exp-${u.username}`}
                                      type="date"
                                      value={editForm.expires}
                                      onChange={e => setEditForm(prev => ({ ...prev, expires: e.target.value }))}
                                    />
                                  </div>
                                  <div className="field">
                                    <label htmlFor={`edit-pw-${u.username}`}>Ny adgangskode (min. 10 tegn)</label>
                                    <input
                                      id={`edit-pw-${u.username}`}
                                      type="password"
                                      autoComplete="new-password"
                                      placeholder="Uændret"
                                      value={editForm.password}
                                      onChange={e => setEditForm(prev => ({ ...prev, password: e.target.value }))}
                                    />
                                  </div>
                                  <div className="field">
                                    <label htmlFor={`edit-pw2-${u.username}`}>Gentag adgangskode</label>
                                    <input
                                      id={`edit-pw2-${u.username}`}
                                      type="password"
                                      autoComplete="new-password"
                                      value={editForm.confirm}
                                      onChange={e => setEditForm(prev => ({ ...prev, confirm: e.target.value }))}
                                    />
                                  </div>
                                </div>
                                <div className="panel-actions">
                                  <button type="button" className="btn-primary btn-sm" disabled={usersBusy} onClick={() => void handleSaveEditUser()}>
                                    Gem ændringer
                                  </button>
                                  <button type="button" className="btn-secondary btn-sm" onClick={() => setEditingUser(null)}>
                                    Annullér
                                  </button>
                                </div>
                              </div>
                            </td>
                          </tr>
                        );
                      }

                      return (
                        <tr key={u.username} className={u.disabled || u.expired ? "is-muted" : undefined}>
                          <td>
                            <strong>{u.username}</strong>
                            {self && " (dig)"}
                          </td>
                          <td>
                            <select
                              className="table-select"
                              aria-label={`Rolle for ${u.username}`}
                              value={u.role}
                              disabled={self || usersBusy}
                              onChange={e => void handleInlineRoleChange(u, e.target.value as UserRole)}
                            >
                              <option value="user">Bruger</option>
                              <option value="technician">Tekniker</option>
                              <option value="admin">Administrator</option>
                            </select>
                          </td>
                          <td>{u.email || "—"}</td>
                          <td>{userStatusBadge(u)}</td>
                          <td>{formatDateTime(u.last_login)}</td>
                          <td className="cell-actions">
                            <span className="action-icon-row">
                              <button
                                type="button"
                                className="btn-secondary btn-sm"
                                title="Redigér"
                                onClick={() => startEditUser(u)}
                              >
                                <Pencil size={13} />
                              </button>
                              {!self && (
                                <button
                                  type="button"
                                  className="btn-secondary btn-sm"
                                  disabled={usersBusy}
                                  onClick={() => void handleToggleDisable(u)}
                                >
                                  {u.disabled ? "Aktivér" : "Deaktivér"}
                                </button>
                              )}
                              {u.email && (
                                <button
                                  type="button"
                                  className="btn-secondary btn-sm"
                                  disabled={usersBusy}
                                  title="Send nulstillingslink"
                                  onClick={() => void handleSendReset(u)}
                                >
                                  <Mail size={13} />
                                </button>
                              )}
                              {!self && (
                                <button
                                  type="button"
                                  className="btn-danger-outline"
                                  disabled={usersBusy}
                                  aria-label={`Slet ${u.username}`}
                                  onClick={() => void handleDeleteUser(u)}
                                >
                                  <Trash2 size={13} />
                                </button>
                              )}
                            </span>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>

            <h4 className="panel-subhead">
              <UserPlus size={15} /> Opret bruger
            </h4>
            <div className="form-grid">
              <div className="field">
                <label htmlFor="new-user-name">Brugernavn</label>
                <input
                  id="new-user-name"
                  type="text"
                  autoComplete="off"
                  value={newUser.username}
                  onChange={e => setNewUser(prev => ({ ...prev, username: e.target.value }))}
                />
              </div>
              <div className="field">
                <label htmlFor="new-user-role">Rolle</label>
                <select
                  id="new-user-role"
                  value={newUser.role}
                  onChange={e => setNewUser(prev => ({ ...prev, role: e.target.value as UserRole }))}
                >
                  <option value="user">Bruger</option>
                  <option value="technician">Tekniker</option>
                  <option value="admin">Administrator</option>
                </select>
              </div>
              <div className="field">
                <label htmlFor="new-user-email">E-mail (valgfri)</label>
                <input
                  id="new-user-email"
                  type="email"
                  value={newUser.email}
                  onChange={e => setNewUser(prev => ({ ...prev, email: e.target.value }))}
                />
              </div>
              <div className="field">
                <label htmlFor="new-user-exp">Udløbsdato (valgfri)</label>
                <input
                  id="new-user-exp"
                  type="date"
                  value={newUser.expires}
                  onChange={e => setNewUser(prev => ({ ...prev, expires: e.target.value }))}
                />
              </div>
              <div className="field">
                <label htmlFor="new-user-pw">Adgangskode (min. 10 tegn)</label>
                <input
                  id="new-user-pw"
                  type="password"
                  autoComplete="new-password"
                  value={newUser.password}
                  onChange={e => setNewUser(prev => ({ ...prev, password: e.target.value }))}
                />
              </div>
              <div className="field">
                <label htmlFor="new-user-pw2">Gentag adgangskode</label>
                <input
                  id="new-user-pw2"
                  type="password"
                  autoComplete="new-password"
                  value={newUser.confirm}
                  onChange={e => setNewUser(prev => ({ ...prev, confirm: e.target.value }))}
                />
              </div>
            </div>
            <div className="panel-actions">
              <button type="button" className="btn-primary" disabled={usersBusy} onClick={() => void handleCreateUser()}>
                <UserPlus size={14} /> Opret bruger
              </button>
            </div>
          </>
        )}
      </article>

      {/* Card 3: E-mail & Alarmer */}
      <article className="s-card">
        <div className="s-card-head">
          <div>
            <h3>E-mail &amp; Alarmer</h3>
            <p>SMTP-opsætning til alarmmails ved fejl samt link til nulstilling af adgangskode.</p>
          </div>
          <Mail size={18} />
        </div>

        {!canMail ? (
          <div className="panel-alert">
            Kun administratorer og teknikere kan ændre mail- og alarmindstillinger.
          </div>
        ) : mailLoading && !mail ? (
          <span className="inline-notice">Henter mailindstillinger…</span>
        ) : (
          <>
            {mail && (
              <div className="summary-grid">
                <div className="summary-tile">
                  <span>Mailservice</span>
                  <strong>{mail.configured ? "Aktiv" : "Ikke sat op"}</strong>
                </div>
                <div className="summary-tile">
                  <span>Alarmmails</span>
                  <strong>
                    {mail.configured && mail.alerts_enabled && mail.recipients.length > 0
                      ? `${mail.recipients.length} modtager(e)`
                      : "Fra"}
                  </strong>
                </div>
                <div className="summary-tile">
                  <span>Adgangskode-nulstilling</span>
                  <strong>{mail.configured && mail.password_reset_enabled ? "Via mail" : "Fra"}</strong>
                </div>
              </div>
            )}

            <div className="panel-actions">
              <label className="switch-row">
                <span>Slå mailservicen til</span>
                <input
                  type="checkbox"
                  checked={mailForm.enabled === true}
                  onChange={e => setMailField("enabled", e.target.checked)}
                />
              </label>
            </div>

            <h4 className="panel-subhead">SMTP-server</h4>
            <div className="form-grid">
              <div className="field">
                <label htmlFor="mail-preset">Udbyder (udfylder server/port)</label>
                <select
                  id="mail-preset"
                  value=""
                  onChange={e => {
                    const preset = SMTP_PRESETS[e.target.value];
                    if (preset) {
                      setMailForm(prev => ({
                        ...prev,
                        host: preset.host,
                        port: preset.port,
                        security: preset.security,
                      }));
                    }
                  }}
                >
                  <option value="">Vælg udbyder…</option>
                  {Object.entries(SMTP_PRESETS).map(([key, item]) => (
                    <option key={key} value={key}>
                      {item.label}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="mail-host">SMTP-server</label>
                <input
                  id="mail-host"
                  type="text"
                  placeholder="smtp.eksempel.dk"
                  value={mailForm.host ?? ""}
                  onChange={e => setMailField("host", e.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="mail-port">Port</label>
                <input
                  id="mail-port"
                  type="number"
                  min={1}
                  max={65535}
                  value={mailForm.port ?? 587}
                  onChange={e => setMailField("port", Number(e.target.value))}
                />
              </div>
              <div className="field">
                <label htmlFor="mail-security">Sikkerhed</label>
                <select
                  id="mail-security"
                  value={mailForm.security ?? "starttls"}
                  onChange={e => setMailField("security", e.target.value as MailSettings["security"])}
                >
                  <option value="starttls">STARTTLS (587)</option>
                  <option value="ssl">SSL/TLS (465)</option>
                  <option value="none">Ingen (kun lokalt relæ)</option>
                </select>
              </div>
              <div className="field">
                <label htmlFor="mail-user">SMTP-brugernavn</label>
                <input
                  id="mail-user"
                  type="text"
                  autoComplete="off"
                  value={mailForm.username ?? ""}
                  onChange={e => setMailField("username", e.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="mail-pw">SMTP-adgangskode</label>
                <input
                  id="mail-pw"
                  type="password"
                  autoComplete="new-password"
                  placeholder={mail?.password_set ? "Gemt – skriv for at ændre" : ""}
                  value={smtpPassword}
                  onChange={e => setSmtpPassword(e.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="mail-from">Afsenderadresse</label>
                <input
                  id="mail-from"
                  type="email"
                  placeholder="hch5@eksempel.dk"
                  value={mailForm.from_address ?? ""}
                  onChange={e => setMailField("from_address", e.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="mail-from-name">Afsendernavn</label>
                <input
                  id="mail-from-name"
                  type="text"
                  value={mailForm.from_name ?? ""}
                  onChange={e => setMailField("from_name", e.target.value)}
                />
              </div>
            </div>

            <h4 className="panel-subhead">Alarmer &amp; modtagere</h4>
            <div className="form-grid">
              <div className="field">
                <label htmlFor="mail-recipients">Modtagere (komma-adskilt)</label>
                <input
                  id="mail-recipients"
                  type="text"
                  placeholder="ejer@eksempel.dk, service@firma.dk"
                  value={recipientsText}
                  onChange={e => setRecipientsText(e.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="mail-sev">Minimum alvorlighed</label>
                <select
                  id="mail-sev"
                  value={mailForm.alert_min_severity ?? "warning"}
                  onChange={e => setMailField("alert_min_severity", e.target.value as MailSettings["alert_min_severity"])}
                >
                  <option value="info">Info (alt, inkl. filter)</option>
                  <option value="warning">Advarsel (advarsler &amp; kritiske)</option>
                  <option value="critical">Kritisk (kun kritiske fejl)</option>
                </select>
              </div>
              <div className="field">
                <label htmlFor="mail-repeat">Gentag efter (timer)</label>
                <input
                  id="mail-repeat"
                  type="number"
                  min={0}
                  max={336}
                  value={mailForm.alert_repeat_hours ?? 24}
                  onChange={e => setMailField("alert_repeat_hours", Number(e.target.value))}
                />
                <small>0 = send kun én mail pr. alarm.</small>
              </div>
              <div className="field">
                <label htmlFor="mail-baseurl">WebUI-adresse i links</label>
                <input
                  id="mail-baseurl"
                  type="text"
                  placeholder="http://dantherm.local:8080"
                  value={mailForm.base_url ?? ""}
                  onChange={e => setMailField("base_url", e.target.value)}
                />
              </div>
            </div>

            <div className="panel-actions">
              <label className="switch-row">
                <span>Send mail ved alarmer</span>
                <input
                  type="checkbox"
                  checked={mailForm.alerts_enabled === true}
                  onChange={e => setMailField("alerts_enabled", e.target.checked)}
                />
              </label>
              <label className="switch-row">
                <span>Send mail når alarm er løst</span>
                <input
                  type="checkbox"
                  checked={mailForm.alert_resolved === true}
                  onChange={e => setMailField("alert_resolved", e.target.checked)}
                />
              </label>
              <label className="switch-row">
                <span>Tillad nulstilling af adgangskode via mail</span>
                <input
                  type="checkbox"
                  checked={mailForm.password_reset_enabled === true}
                  onChange={e => setMailField("password_reset_enabled", e.target.checked)}
                />
              </label>
            </div>

            {mailError && (
              <div className="panel-alert is-error" role="alert">
                {mailError}
              </div>
            )}
            {mailNotice && !mailError && (
              <div className="panel-alert is-ok" role="status">
                {mailNotice}
              </div>
            )}

            <div className="panel-actions">
              <button type="button" className="btn-primary" disabled={mailBusy} onClick={() => void handleSaveMail()}>
                <Save size={14} /> {mailBusy ? "Gemmer…" : "Gem mailindstillinger"}
              </button>
              <button
                type="button"
                className="btn-secondary"
                disabled={mailBusy || !mail?.configured || !mail?.recipients.length}
                onClick={() => void handleTestMail()}
              >
                <Send size={14} /> Send testmail
              </button>
            </div>

            {mail && mail.log.length > 0 && (
              <>
                <h4 className="panel-subhead">Seneste maillog</h4>
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Tidspunkt</th>
                        <th>Type</th>
                        <th>Emne</th>
                        <th>Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {mail.log.map((entry, idx) => (
                        <tr key={`${entry.time}-${idx}`}>
                          <td>{formatDateTime(entry.time)}</td>
                          <td>{entry.kind === "alarm" ? "Alarm" : entry.kind === "reset" ? "Nulstilling" : "Test"}</td>
                          <td>{entry.subject}</td>
                          <td>
                            <span className={entry.ok ? "status-badge is-ok" : "status-badge is-bad"}>
                              {entry.ok ? "Sendt" : `Fejl: ${entry.error ?? "ukendt"}`}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </>
        )}
      </article>
      <TwoFactorCard csrf={effectiveCsrf} />
      <PushNotificationsCard csrf={effectiveCsrf} canConfigure={canMail} />
    </div>
  );
}
