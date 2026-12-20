// Menuen i Studio v3: sider, faner, gamle adresser og hvem der ser hvad.
//
// Ren logik uden React, så den kan testes med `node --test` (tests/nav.test.mjs).
// Ikonerne er navne her; App og fanebjælken slår dem op i navIcons.ts.

export type ViewId =
  | "overview"
  | "history"
  | "schedule"
  | "comfort"
  | "messages"
  | "access"
  | "setup"
  | "system";

export type NavGroup = "daily" | "admin";
export type Role = "admin" | "technician" | "user";

export type NavIconName =
  | "overview"
  | "history"
  | "schedule"
  | "comfort"
  | "messages"
  | "access"
  | "setup"
  | "system"
  | "alarms"
  | "push"
  | "mail"
  | "remote"
  | "login"
  | "users"
  | "keys"
  | "equipment"
  | "afterheat"
  | "balance"
  | "rooms"
  | "health"
  | "updates"
  | "tools";

export interface NavContext {
  /** Anlægget har eftervarme (hardwareProfile(controller).afterheat). */
  afterheat: boolean;
  /** Rollen fra /api/live (admin, technician, user). */
  role?: string | null;
  /** Om login er slået til. */
  authEnabled?: boolean | null;
}

export interface NavTab {
  id: string;
  label: string;
  icon: NavIconName;
  /** Kun når anlægget har eftervarme. */
  needsAfterheat?: boolean;
  /** Kun for disse roller (mangler = alle). */
  roles?: readonly Role[];
}

export interface NavView {
  id: ViewId;
  label: string;
  /** Kort navn til mobilmenuen. */
  short: string;
  icon: NavIconName;
  group: NavGroup;
  /** Kun for disse roller (mangler = alle). */
  roles?: readonly Role[];
  /** Står direkte i mobilmenuen; ellers under "Mere". */
  dock: boolean;
  tabs: readonly NavTab[];
  /** Fanen der vises, når ingen er valgt (ellers den første). */
  defaultTab?: string;
}

export interface NavRoute {
  view: ViewId;
  tab?: string;
}

const STAFF: readonly Role[] = ["admin", "technician"];
const ADMIN: readonly Role[] = ["admin"];
const KNOWN_ROLES: readonly string[] = ["admin", "technician", "user"];

export const NAV_VIEWS: readonly NavView[] = [
  { id: "overview", label: "Overblik", short: "Overblik", icon: "overview", group: "daily", dock: true, tabs: [] },
  { id: "history", label: "Historik", short: "Historik", icon: "history", group: "daily", dock: true, tabs: [] },
  { id: "schedule", label: "Ugeplan & ferie", short: "Ugeplan", icon: "schedule", group: "daily", dock: true, tabs: [] },
  { id: "comfort", label: "Komfort", short: "Komfort", icon: "comfort", group: "daily", dock: true, tabs: [] },
  {
    id: "messages",
    label: "Beskeder",
    short: "Beskeder",
    icon: "messages",
    group: "daily",
    dock: true,
    defaultTab: "alarms",
    tabs: [
      { id: "alarms", label: "Alarmer", icon: "alarms" },
      { id: "push", label: "Push til telefon", icon: "push" },
      { id: "mail", label: "E-mail", icon: "mail", roles: STAFF },
    ],
  },
  {
    id: "access",
    label: "Adgang",
    short: "Adgang",
    icon: "access",
    group: "admin",
    dock: false,
    defaultTab: "remote",
    tabs: [
      { id: "remote", label: "Fjernadgang", icon: "remote", roles: ADMIN },
      { id: "login", label: "Login & to-trin", icon: "login" },
      { id: "users", label: "Brugere", icon: "users", roles: ADMIN },
      { id: "keys", label: "Nøgler & Home Assistant", icon: "keys", roles: STAFF },
    ],
  },
  {
    id: "setup",
    label: "Opsætning",
    short: "Opsætning",
    icon: "setup",
    group: "admin",
    roles: STAFF,
    dock: false,
    defaultTab: "equipment",
    tabs: [
      { id: "equipment", label: "Anlæg & udstyr", icon: "equipment" },
      { id: "afterheat", label: "Eftervarme & ventil", icon: "afterheat", needsAfterheat: true },
      { id: "balance", label: "Luftbalance & indregulering", icon: "balance" },
      { id: "rooms", label: "Rum & følere", icon: "rooms" },
    ],
  },
  {
    id: "system",
    label: "System",
    short: "System",
    icon: "system",
    group: "admin",
    roles: STAFF,
    dock: false,
    defaultTab: "health",
    tabs: [
      { id: "health", label: "Sundhed", icon: "health" },
      { id: "updates", label: "Opdateringer", icon: "updates" },
      { id: "tools", label: "Værktøjer", icon: "tools" },
    ],
  },
];

export const NAV_GROUP_LABELS: Record<NavGroup, string> = {
  daily: "Daglig brug",
  admin: "Administration",
};

/**
 * Gamle adresser fra før menuen blev bygget om. `tabs` gælder ?tab=…;
 * `fallback` gælder siden uden fane eller med en fane, der ikke står her.
 */
const LEGACY: Record<string, { fallback?: NavRoute; tabs: Record<string, NavRoute> }> = {
  settings: {
    fallback: { view: "comfort" },
    tabs: {
      comfort: { view: "comfort" },
      rooms: { view: "setup", tab: "rooms" },
      balancing: { view: "setup", tab: "balance" },
      account: { view: "access", tab: "login" },
    },
  },
  technique: {
    fallback: { view: "setup" },
    tabs: {
      afterheat: { view: "setup", tab: "afterheat" },
      hardware: { view: "setup", tab: "equipment" },
      diagnostics: { view: "messages", tab: "alarms" },
    },
  },
  system: {
    tabs: {
      access: { view: "access", tab: "keys" },
      pi: { view: "system", tab: "health" },
    },
  },
};

export function isViewId(value: string): value is ViewId {
  return NAV_VIEWS.some(v => v.id === value);
}

export function navView(id: ViewId): NavView {
  return NAV_VIEWS.find(v => v.id === id) ?? NAV_VIEWS[0];
}

/** Rollen, hvis den kendes. Uden login eller med ukendt rolle vises alt (null). */
function knownRole(ctx: NavContext): Role | null {
  if (ctx.authEnabled === false) return null;
  const role = typeof ctx.role === "string" ? ctx.role : "";
  return KNOWN_ROLES.includes(role) ? (role as Role) : null;
}

/** Må rollen se et menupunkt med disse roller? */
export function roleAllows(roles: readonly Role[] | undefined, ctx: NavContext): boolean {
  if (!roles) return true;
  const role = knownRole(ctx);
  return role === null || roles.includes(role);
}

export function viewVisible(id: ViewId, ctx: NavContext): boolean {
  return roleAllows(navView(id).roles, ctx);
}

export function visibleViews(ctx: NavContext): NavView[] {
  return NAV_VIEWS.filter(v => roleAllows(v.roles, ctx));
}

/**
 * Kræver siden eller fanen en bestemt rolle? Så venter appen på rollen fra
 * /api/live, før indholdet vises, så en almindelig bruger aldrig ser en
 * administratorside blinke, inden der skiftes til Overblik.
 */
export function routeRoleGated(route: NavRoute): boolean {
  const view = navView(route.view);
  if (view.roles) return true;
  return Boolean(view.tabs.find(t => t.id === route.tab)?.roles);
}

/** Fanerne på en side, som anlægget og rollen giver mening for. */
export function viewTabs(id: ViewId, ctx: NavContext): NavTab[] {
  return navView(id).tabs.filter(t => (!t.needsAfterheat || ctx.afterheat) && roleAllows(t.roles, ctx));
}

/** Fanen der vises: den ønskede, hvis den findes, ellers sidens standard, ellers den første. */
export function normalizeTab(id: ViewId, tab: string | undefined, ctx: NavContext): string | undefined {
  const tabs = viewTabs(id, ctx);
  if (tabs.length === 0) return undefined;
  const wanted = tabs.find(t => t.id === tab);
  if (wanted) return wanted.id;
  const fallback = tabs.find(t => t.id === navView(id).defaultTab);
  return (fallback ?? tabs[0]).id;
}

/** Den nye adresse for en gammel side/fane, eller null hvis den stadig gælder. */
export function legacyRoute(view: string, tab?: string): NavRoute | null {
  const entry = LEGACY[view];
  if (!entry) return null;
  if (tab && entry.tabs[tab]) return entry.tabs[tab];
  return entry.fallback ?? null;
}

export function parseHash(hash: string): { view: string; tab?: string } {
  const raw = hash.replace(/^#\/?/, "");
  const [path, query = ""] = raw.split("?");
  const tab = new URLSearchParams(query).get("tab") || undefined;
  return { view: path, tab };
}

export function routeToHash(route: NavRoute): string {
  const query = route.tab ? `?tab=${encodeURIComponent(route.tab)}` : "";
  if (route.view === "overview" && !query) return "";
  return `#/${route.view}${query}`;
}

/**
 * Hvilken side og fane en adresse viser. `replaceWith` er den adresse, der skal
 * stå i stedet (gammelt bogmærke, ukendt fane, side rollen ikke må se), ellers null.
 */
export function resolveRoute(hash: string, ctx: NavContext): { route: NavRoute; replaceWith: string | null } {
  const parsed = parseHash(hash);
  let wanted: NavRoute;
  let changed = false;

  const legacy = legacyRoute(parsed.view, parsed.tab);
  if (legacy) {
    wanted = { ...legacy };
    changed = true;
  } else if (isViewId(parsed.view)) {
    wanted = { view: parsed.view, tab: parsed.tab };
  } else {
    wanted = { view: "overview" };
    changed = parsed.view !== "";
  }

  if (!viewVisible(wanted.view, ctx)) {
    wanted = { view: "overview" };
    changed = true;
  }

  const tab = normalizeTab(wanted.view, wanted.tab, ctx);
  if (wanted.tab !== undefined && tab !== wanted.tab) changed = true;

  const route: NavRoute = { view: wanted.view, tab };
  const replaceWith = changed ? routeToHash({ view: wanted.view, tab: wanted.tab !== undefined ? tab : undefined }) : null;
  return { route, replaceWith };
}
