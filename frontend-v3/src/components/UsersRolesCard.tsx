import { useCallback, useEffect, useState } from "react";
import { Mail, Pencil, Trash2, UserPlus, Users } from "lucide-react";
import { fetchJson, postJson } from "../api";
import type { AuthState } from "../types";
import {
  MIN_PASSWORD_LEN,
  ROLE_HELP,
  ROLE_LABELS,
  dateToEpoch,
  epochToDate,
  formatDateTime,
  type UserRole,
  type UserRow,
} from "./accountShared";
import { CardHeader, StatusChip } from "./FeatureCard";

/** Brugere & roller (kun administratorer kan ændre). */
export function UsersRolesCard({ auth, csrf }: { auth: AuthState; csrf?: string | null }) {
  const effectiveCsrf = csrf ?? auth.csrf ?? null;
  const isAdmin = auth.role === "admin" || auth.enabled === false;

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
  <article className="s-card">
    <CardHeader
      icon={<Users size={18} />}
      title="Brugere & roller"
      description="Administrér brugere, roller, adgangsstatus og nulstilling af adgangskode."
      side={isAdmin && users.length > 0 ? <StatusChip tone="info">{users.length} brugere</StatusChip> : undefined}
    />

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
  );
}
