// Fælles for kortene Min konto, Brugere & roller og E-mail.

export type UserRole = "user" | "technician" | "admin";

export interface UserRow {
  username: string;
  role: UserRole;
  email: string;
  disabled: boolean;
  expires_at: number | null;
  expired: boolean;
  created_at?: number | null;
  last_login?: number | null;
}

export const ROLE_LABELS: Record<string, string> = {
  admin: "Administrator",
  technician: "Tekniker",
  user: "Bruger",
};

export const ROLE_HELP: Record<UserRole, string> = {
  admin: "Fuld adgang – inkl. brugere, mail og om login er slået til.",
  technician: "Alt teknisk: avanceret regulering, følere, diagnostik, opdateringer og mail.",
  user: "Daglig brug: driftstilstand, trin, boost, bypass, frikøling og historik.",
};

export const MIN_PASSWORD_LEN = 10;

export function formatDateTime(epoch: number | null | undefined): string {
  if (!epoch) return "—";
  return new Date(epoch * 1000).toLocaleString("da-DK", {
    dateStyle: "short",
    timeStyle: "short",
  });
}

export function dateToEpoch(value: string): number | null {
  if (!value) return null;
  const ts = new Date(`${value}T23:59:59`).getTime();
  return Number.isFinite(ts) ? Math.floor(ts / 1000) : null;
}

export function epochToDate(value: number | null | undefined): string {
  if (!value) return "";
  const d = new Date(value * 1000);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
