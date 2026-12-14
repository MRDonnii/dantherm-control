import type { DiagramStyle, Dict, LivePayload, ThemeChoice } from "./types";

const THEME_KEY = "dantherm-studio-theme";
const DIAGRAM_KEY = "dantherm-studio-diagram";

export function readDiagramStyle(): DiagramStyle {
  try {
    const v = localStorage.getItem(DIAGRAM_KEY);
    return v === "classic" || v === "hch5" ? v : "hch5";
  } catch {
    return "hch5";
  }
}

export function saveDiagramStyle(style: DiagramStyle): void {
  try {
    localStorage.setItem(DIAGRAM_KEY, style);
  } catch {
    // ignore storage errors
  }
}

export function readThemeChoice(): ThemeChoice {
  const v = localStorage.getItem(THEME_KEY);
  return v === "light" || v === "dark" || v === "system" ? v : "dark";
}

export function resolveTheme(choice: ThemeChoice): "dark" | "light" {
  if (choice === "light" || choice === "dark") return choice;
  return window.matchMedia?.("(prefers-color-scheme: light)").matches ? "light" : "dark";
}

export function applyTheme(choice: ThemeChoice): "dark" | "light" {
  localStorage.setItem(THEME_KEY, choice);
  const resolved = resolveTheme(choice);
  document.documentElement.dataset.theme = resolved;
  document.documentElement.style.colorScheme = resolved;
  const metas = document.querySelectorAll('meta[name="theme-color"]');
  const color = resolved === "light" ? "#f3f5f8" : "#0b0f16";
  metas.forEach(m => m.setAttribute("content", color));
  return resolved;
}

let redirecting = false;
function handleAuthRedirect(status: number, payload: unknown) {
  if (
    status === 401 &&
    payload &&
    typeof payload === "object" &&
    (payload as { login_required?: unknown }).login_required === true &&
    !redirecting &&
    !window.location.pathname.endsWith("/login")
  ) {
    redirecting = true;
    window.location.assign("/login");
  }
}

export async function fetchJson<T = Dict>(url: string, timeoutMs = 6000): Promise<T> {
  const ctrl = new AbortController();
  const timer = window.setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(url, {
      cache: "no-store",
      credentials: "same-origin",
      signal: ctrl.signal,
      headers: { Accept: "application/json" },
    });
    const text = await res.text();
    const parsed = text ? JSON.parse(text) : null;
    if (!res.ok) {
      handleAuthRedirect(res.status, parsed);
      const msg = parsed && typeof parsed === "object" && "error" in parsed ? String((parsed as Dict).error) : `HTTP ${res.status}`;
      throw new Error(msg);
    }
    return parsed as T;
  } finally {
    window.clearTimeout(timer);
  }
}

export async function postJson<T = Dict>(url: string, body: unknown, csrf?: string | null, timeoutMs = 8000): Promise<T> {
  const ctrl = new AbortController();
  const timer = window.setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(url, {
      method: "POST",
      cache: "no-store",
      credentials: "same-origin",
      signal: ctrl.signal,
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        ...(csrf ? { "X-CSRF-Token": csrf } : {}),
      },
      body: JSON.stringify(body),
    });
    const text = await res.text();
    const parsed = text ? JSON.parse(text) : null;
    if (!res.ok) {
      handleAuthRedirect(res.status, parsed);
      const msg = parsed && typeof parsed === "object" && "error" in parsed ? String((parsed as Dict).error) : `HTTP ${res.status}`;
      throw new Error(msg);
    }
    return parsed as T;
  } finally {
    window.clearTimeout(timer);
  }
}

let lastEtag = "";
let cachedLive: LivePayload | null = null;

export async function fetchLive(): Promise<LivePayload> {
  const ctrl = new AbortController();
  const timer = window.setTimeout(() => ctrl.abort(), 4500);
  try {
    const res = await fetch("/api/live", {
      cache: "no-store",
      credentials: "same-origin",
      signal: ctrl.signal,
      headers: {
        Accept: "application/json",
        ...(lastEtag ? { "If-None-Match": lastEtag } : {}),
      },
    });
    if (res.status === 304 && cachedLive) {
      return cachedLive;
    }
    if (res.status === 404) {
      // Fallback if talking to an older gateway without /api/live
      const [unit, controller, auth] = await Promise.all([
        fetchJson<Dict>("/state.json"),
        fetchJson<Dict>("/api/controller/state?compact=1"),
        fetchJson<Dict>("/api/auth/status"),
      ]);
      cachedLive = { unit, controller, auth };
      return cachedLive;
    }
    const text = await res.text();
    const parsed = text ? JSON.parse(text) : null;
    if (!res.ok) {
      handleAuthRedirect(res.status, parsed);
      throw new Error(`HTTP ${res.status}`);
    }
    const etag = res.headers.get("ETag");
    if (etag) lastEtag = etag;
    cachedLive = parsed as LivePayload;
    return cachedLive;
  } finally {
    window.clearTimeout(timer);
  }
}
