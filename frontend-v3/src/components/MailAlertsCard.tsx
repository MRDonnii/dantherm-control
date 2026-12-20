import { useCallback, useEffect, useState } from "react";
import { Mail, Save, Send } from "lucide-react";
import { fetchJson, postJson } from "../api";
import type { AuthState } from "../types";
import type { MailSettings } from "../channels";
import { formatDateTime } from "./accountShared";
import { CardHeader, FeatureCard, StatusChip } from "./FeatureCard";

const SMTP_PRESETS: Record<string, { label: string; host: string; port: number; security: MailSettings["security"] }> = {
  gmail: { label: "Gmail", host: "smtp.gmail.com", port: 587, security: "starttls" },
  outlook: { label: "Outlook.com / Hotmail", host: "smtp-mail.outlook.com", port: 587, security: "starttls" },
  office365: { label: "Microsoft 365", host: "smtp.office365.com", port: 587, security: "starttls" },
  icloud: { label: "iCloud", host: "smtp.mail.me.com", port: 587, security: "starttls" },
  one: { label: "one.com", host: "send.one.com", port: 465, security: "ssl" },
};

/** E-mail: mailservice (SMTP), alarmmails og nulstilling af adgangskode. */
export function MailAlertsCard({
  auth,
  csrf,
  onMail,
}: {
  auth: AuthState;
  csrf?: string | null;
  /** Kaldes med de seneste mailindstillinger (til oversigten på Beskeder). */
  onMail?: (mail: MailSettings) => void;
}) {
  const effectiveCsrf = csrf ?? auth.csrf ?? null;
  const isAdmin = auth.role === "admin" || auth.enabled === false;
  const canMail = isAdmin || auth.role === "technician";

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

  useEffect(() => {
    if (mail) onMail?.(mail);
  }, [mail, onMail]);

  const title = "E-mail";
  const description = "Alarmmails ved fejl og link til nulstilling af adgangskode. Kræver en mailserver (SMTP).";

  if (!canMail || (mailLoading && !mail)) {
    return (
      <article className="s-card">
        <CardHeader icon={<Mail size={18} />} title={title} description={description} />
        {!canMail ? (
          <div className="panel-alert">Kun administratorer og teknikere kan ændre mail- og alarmindstillinger.</div>
        ) : (
          <span className="inline-notice">Henter mailindstillinger…</span>
        )}
      </article>
    );
  }

  const enabled = mailForm.enabled === true;
  return (
    <FeatureCard
      icon={<Mail size={18} />}
      title={title}
      description={description}
      enabled={enabled}
      onToggle={next => setMailField("enabled", next)}
      status={
        enabled && mail ? (
          <StatusChip tone={mail.configured ? "ok" : "warn"}>{mail.configured ? "Aktiv" : "Ikke sat op"}</StatusChip>
        ) : undefined
      }
      offHint={mail?.enabled ? "Tryk på Gem for at slå mailservicen fra." : "Der sendes ingen mails."}
      after={
        <>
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
        </>
      }
      actions={
        <>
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
        </>
      }
    >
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
    </FeatureCard>
  );
}
