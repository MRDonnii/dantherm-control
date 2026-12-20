// Beskeder og fjernadgang: svarene fra gatewayen og korte danske statustekster.
//
// Ren logik uden React (testes i tests/channels.test.mjs). Kortene bruger
// typerne herfra, og oversigterne "Kanaler" og "Fjernadgang trin for trin"
// bruger funktionerne.

export type Severity = "info" | "warning" | "critical";

export interface PushDevice {
  id: string;
  label: string;
  host: string;
  created_at?: number | null;
  last_ok?: number | null;
}

export interface PushPreferences {
  enabled: boolean;
  min_severity: Severity;
  resolved: boolean;
}

/** GET /api/push/status (egne telefoner + antal i alt). */
export interface PushStatus {
  available: boolean;
  public_key: string;
  devices: PushDevice[];
  total_devices: number;
  preferences: PushPreferences;
}

export interface MailLogEntry {
  time: number;
  kind: string;
  subject: string;
  recipients: number;
  ok: boolean;
  error?: string | null;
}

/** GET /api/mail (kun administratorer og teknikere). */
export interface MailSettings {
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
  alert_min_severity: Severity;
  alert_resolved: boolean;
  alert_repeat_hours: number;
  password_reset_enabled: boolean;
  base_url: string;
  configured: boolean;
  log: MailLogEntry[];
}

/** GET /api/remote-access/status (kun administratorer). */
export interface RemoteAccessStatus {
  enabled: boolean;
  available: boolean;
  hostname: string;
  state: string;
  logged_in: boolean;
  login_url: string;
  dns_name: string;
  tailnet: string;
  url: string;
  https_ok: boolean | null;
  https_hint: string;
  https_url: string;
  served: boolean;
  message: string;
  request_via_tailscale?: boolean;
  request_tailscale_user?: string;
}

/** GET /api/auth/2fa/status (egen konto). */
export interface TwoFactorStatus {
  enabled: boolean;
  mode: "external" | "always";
  recovery_remaining: number;
}

/** Klar / Mangler / Slået fra. */
export type StepState = "ready" | "missing" | "off";

export const STEP_LABELS: Record<StepState, string> = {
  ready: "Klar",
  missing: "Mangler",
  off: "Slået fra",
};

/** Farven på statusmærket (samme navne som StatusChip). */
export const STEP_TONES: Record<StepState, "ok" | "warn" | "off"> = { ready: "ok", missing: "warn", off: "off" };

export const SEVERITY_LABELS: Record<Severity, string> = {
  info: "Info og opefter",
  warning: "Advarsel og kritisk",
  critical: "Kun kritiske",
};

export function severityLabel(value: unknown): string {
  return typeof value === "string" && value in SEVERITY_LABELS ? SEVERITY_LABELS[value as Severity] : "—";
}

export interface StepInfo {
  state: StepState;
  text: string;
}

/** Status kunne ikke hentes (netværk eller fejl fra Pi'en). */
export const FAILED_LABEL = "Kunne ikke hente";
const FAILED_STEP_TEXT = "Kunne ikke hente status. Prøv igen om lidt.";

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** ① Sikker HTTPS via Tailscale. */
export function httpsStep(st: RemoteAccessStatus | null | undefined, allowed = true): StepInfo {
  if (!st) return { state: "missing", text: allowed ? "Henter status…" : "Kun en administrator kan se og slå det til" };
  if (st.state === "running" && st.https_ok === true) {
    return { state: "ready", text: st.url ? `Åbnes sikkert på ${st.url}` : "Tailscale kører med HTTPS" };
  }
  if (!st.enabled) {
    return st.available || st.state !== "missing"
      ? { state: "off", text: "Slå det til nedenfor for sikker adgang hjemmefra" }
      : { state: "missing", text: "Tailscale kan ikke hentes på denne Pi lige nu" };
  }
  if (st.state === "running" && st.https_ok === false) {
    return { state: "missing", text: "Tailscale kører, men HTTPS er ikke slået til i Tailscale endnu" };
  }
  return { state: "missing", text: st.message || "Tailscale er ved at starte" };
}

/** ② To-trins-login udefra (egen konto). */
export function twoFactorStep(
  st: TwoFactorStatus | null | undefined,
  authEnabled: boolean | null | undefined,
  failed = false,
): StepInfo {
  if (authEnabled === false) return { state: "off", text: "Login er slået fra, så to-trins-login bruges ikke" };
  if (!st) return { state: "missing", text: failed ? FAILED_STEP_TEXT : "Henter status…" };
  if (!st.enabled) return { state: "missing", text: "Slå to-trins-login til for din konto" };
  return {
    state: "ready",
    text: st.mode === "always" ? "Kræves ved hvert login" : "Kræves, når du logger ind hjemmefra",
  };
}

/** ③ Push på telefonen (egne telefoner). */
export function pushStep(st: PushStatus | null | undefined, failed = false): StepInfo {
  if (!st) return { state: "missing", text: failed ? FAILED_STEP_TEXT : "Henter status…" };
  if (!st.available) return { state: "missing", text: "Pi'en mangler en del til push (kommer med næste opdatering)" };
  if (st.preferences?.enabled === false) return { state: "off", text: "Push er slået fra" };
  const mine = st.devices?.length ?? 0;
  if (mine > 0) return { state: "ready", text: `${plural(mine, "telefon", "telefoner")} på din konto` };
  return { state: "missing", text: "Tilmeld din telefon (kræver sikker HTTPS)" };
}

export interface ChannelInfo {
  state: StepState;
  label: string;
  rows: { label: string; value: string }[];
}

/** Kanalen "Push" i oversigten på Beskeder. */
export function pushChannel(st: PushStatus | null | undefined, failed = false): ChannelInfo {
  if (!st) return { state: "missing", label: failed ? FAILED_LABEL : "Henter…", rows: [] };
  const total = st.total_devices ?? st.devices?.length ?? 0;
  const mine = st.devices?.length ?? 0;
  const state: StepState = !st.available
    ? "missing"
    : st.preferences?.enabled === false
      ? "off"
      : total > 0
        ? "ready"
        : "missing";
  const label = state === "ready" ? "Til" : state === "off" ? "Slået fra" : !st.available ? "Ikke muligt endnu" : "Ingen telefoner";
  return {
    state,
    label,
    rows: [
      { label: "Telefoner", value: mine > 0 && mine !== total ? `${total} (${mine} er dine)` : String(total) },
      { label: "Sendes ved", value: severityLabel(st.preferences?.min_severity) },
      { label: "Besked når løst", value: st.preferences?.resolved ? "Ja" : "Nej" },
    ],
  };
}

/** Kanalen "E-mail" i oversigten på Beskeder. */
export function mailChannel(mail: MailSettings | null | undefined, failed = false): ChannelInfo {
  if (!mail) return { state: "missing", label: failed ? FAILED_LABEL : "Henter…", rows: [] };
  const recipients = mail.recipients?.length ?? 0;
  const state: StepState = !mail.enabled
    ? "off"
    : !mail.configured || (mail.alerts_enabled && recipients === 0)
      ? "missing"
      : mail.alerts_enabled
        ? "ready"
        : "off";
  const label =
    state === "ready"
      ? "Til"
      : !mail.enabled
        ? "Slået fra"
        : !mail.configured
          ? "Mangler opsætning"
          : state === "missing"
            ? "Ingen modtagere"
            : "Alarmmails fra";
  return {
    state,
    label,
    rows: [
      { label: "Modtagere", value: String(recipients) },
      { label: "Sendes ved", value: severityLabel(mail.alert_min_severity) },
      { label: "Besked når løst", value: mail.alert_resolved ? "Ja" : "Nej" },
    ],
  };
}
