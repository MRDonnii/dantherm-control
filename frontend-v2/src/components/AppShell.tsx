import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { flushSync } from "react-dom";
import { NavLink, useLocation, useNavigate } from "react-router-dom";
import { ChevronLeft, ChevronRight, RefreshCw } from "lucide-react";
import { postJson, requestJson } from "../lib/api";
import { usePollHealth } from "../lib/connection";
import { TopbarNoticeContext } from "../lib/topbar-notice";
import { haLinkText, readHaLink } from "../lib/haLink";
import { ROLE_NAMES, SessionContext, sessionCan, type AuthStatus, type Permission } from "../lib/session";
import { applyAppearance, chooseSkin, onAppearance, readLook, readNav, readSkin, readTheme, saveAppearance, usesGlass, writeTheme, type Look, type NavPosition, type Skin, type ThemeMode } from "../lib/appearance";
import { TopbarWeather, type WeatherSummary } from "./TopbarWeather";
import { TablerIcon, type TablerName } from "./TablerIcon";
import { GlassSidebar } from "./GlassSidebar";
import { PullToRefresh } from "./PullToRefresh";

export type NavItem = readonly [to: string, label: string, icon: TablerName, permission: Permission | null, group: string | null, short?: string];

// Fleetdeck-menuen: tre faste punkter til daglig brug, derefter grupperne
// "Opsætning" (alt der styrer anlægget), "Teknik og drift" (se hvad det gør)
// og "System og adgang" (Pi'en, opdateringer og hvem der må tale med den).
export const navigation = [
  ["/overview", "Overblik", "home", null, null],
  ["/history", "Historik", "history", null, null],
  ["/schedule", "Ugeplan", "calendar-time", null, null],
  ["/settings", "Indstillinger", "settings", null, "Opsætning"],
  ["/rooms", "Rum", "door", "configure", "Opsætning"],
  ["/balancing", "Indregulering", "ruler", "configure", "Opsætning"],
  ["/technique", "Teknik", "gauge", "diagnostics", "Teknik og drift"],
  ["/diagnostics", "Diagnostik", "tool", "diagnostics", "Teknik og drift"],
  ["/health", "Ugerapport", "clock", "diagnostics", "Teknik og drift"],
  ["/afterheat-control", "Eftervarmens styring", "gauge", "diagnostics", "Teknik og drift"],
  ["/home-assistant", "Home Assistant", "bolt", "configure", "System og adgang", "HA"],
  ["/access", "Adgang for programmer", "key", "users", "System og adgang"],
  ["/system", "System", "box", "system", "System og adgang"],
  ["/updates", "Opdateringer", "refresh", "system", "System og adgang"],
] as const satisfies readonly NavItem[];

/** Pages that need a role above a plain user. */
export const ROUTE_PERMISSIONS: Record<string, Permission> = Object.fromEntries(
  navigation.filter(item => item[3] !== null).map(item => [item[0], item[3] as Permission]),
);

const routeTitles: Record<string, [string, string]> = {
  "/overview": ["Overblik", "Aktuel drift og status for dit HCH5 ventilationsanlæg"],
  "/history": ["Historik", "Udvikling i temperaturer, luftkvalitet og drift"],
  "/schedule": ["Ugeplan", "Ugens rytme, perioder og ferie"],
  "/technique": ["Teknik", "Controller, bus og hardwarestatus"],
  "/system": ["System", "Raspberry Pi, services og gateway"],
  "/home-assistant": ["Home Assistant", "Forbindelse, integration og data fra Home Assistant"],
  "/diagnostics": ["Diagnostik", "Fejlsøgning og rå systemdata"],
  "/health": ["Ugerapport", "Sundhed de seneste 7 dage: udsving, trinskift, fejl og genstarter"],
  "/afterheat-control": ["Eftervarmens styring", "Hvad styringen vælger, hvor godt det går og hvad den har lært"],
  "/balancing": ["Indregulering", "Luftmængder pr. rum, måling og rapport"],
  "/updates": ["Opdateringer", "Software, kanal og failsafe-opdatering"],
  "/settings": ["Indstillinger", "Ventilation, luftkvalitet, varme og køl, følere, konto og brugere"],
  "/rooms": ["Rum", "Rum og følere fra Home Assistant i styringen"],
  "/access": ["Adgang for programmer", "Hvem og hvad der må tale med Dantherm Control uden at logge ind med kodeord"],
};

/** Ekstra søgeord, så søgefeltet også finder sider ud fra sensorer og indstillinger. */
const searchWords: Record<string, string> = {
  "/overview": "drift status boost bypass pejs bål køl frikøling eftervarme co2 fugt filter temperatur trin",
  "/history": "graf temperatur co2 omdrejninger genvinding vand fremløb retur",
  "/schedule": "ugeplan perioder nat ferie tid",
  "/technique": "controller bus rs485 hardware modbus sensorer",
  "/system": "raspberry pi wifi netværk strøm services gateway genstart",
  "/home-assistant": "ha integration token mqtt smart auto",
  "/diagnostics": "fejl log hændelser alarmer rapport",
  "/health": "ugerapport sundhed uge udsving trinskift kommandofejl vagthund genstart gamle målinger",
  "/afterheat-control": "eftervarme styring algoritme mpc pid tpi forudseende regulator model sikkerhed",
  "/balancing": "luftmængde rum måling rapport indregulering",
  "/updates": "version opdatering beta stable kanal",
  "/rooms": "rum områder følere sensorer temperatur fugt co2 pm2.5 garage badeværelse soveværelse køkken brændeovn udeluft",
  "/settings": "udseende tema sprog brugere mail adgangskode konto eftervarme ventilatortrin",
};

/** Sider uden eget menupunkt, som søgningen også skal finde (fx Min konto i avatar-menuen). */
const searchExtras: readonly NavItem[] = [
  ["/settings?section=security", "Min konto", "user", null, null],
];
const extraTitles: Record<string, string> = { "/settings?section=security": "Adgangskode, passkeys og log ud" };
const extraWords: Record<string, string> = { "/settings?section=security": "konto bruger adgangskode passkey sikkerhed log ud" };

/** Siderne i brugerens egen menu, der passer på søgeteksten (alle ord skal findes). */
export function searchPages(items: readonly NavItem[], query: string): NavItem[] {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return [];
  return items.filter(item => {
    const hay = `${item[1]} ${item[4] ?? ""} ${routeTitles[item[0]]?.[1] ?? extraTitles[item[0]] ?? ""} ${searchWords[item[0]] ?? extraWords[item[0]] ?? ""}`.toLowerCase();
    return words.every(word => hay.includes(word));
  });
}

const TABBAR = ["/overview", "/history", "/schedule", "/technique"];

type UnitState = Record<string, unknown>;
type UpdateInfo = { update_available?: boolean; available_version?: string; update?: { running?: boolean } };

function readStored(key: string, fallback: string): string {
  try { return localStorage.getItem(key) ?? fallback; } catch { return fallback; }
}

function initials(name: string | null | undefined) {
  const parts = String(name ?? "").trim().split(/[\s._@-]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts[1]?.[0] ?? parts[0]?.[1] ?? "")).toUpperCase() || "?";
}

function Logo({ size }: { size: number }) {
  return <span className="fd-logo" style={{ width: size, height: size }} aria-hidden="true"><TablerIcon name="propeller" size={Math.round(size * .62)} stroke={2.2}/></span>;
}

/** Menuen "Udseende": Klassisk eller Glas, temaet, og i Klassisk også stil og menuens placering. */
function AppearanceChoices({ look, skin, theme, nav, onDone }: { look: Look; skin: Skin; theme: ThemeMode; nav: NavPosition; onDone?: () => void }) {
  const item = (active: boolean, label: ReactNode, onClick: () => void, icon?: TablerName) => (
    <button type="button" role="menuitemradio" aria-checked={active} className="fd-menu-item" onClick={() => { onClick(); onDone?.(); }}>
      {icon ? <TablerIcon name={icon} size={14}/> : <span className="fd-menu-check">{active && <TablerIcon name="check" size={14}/>}</span>}
      <span>{label}</span>
      {icon && <span className="fd-menu-check right">{active && <TablerIcon name="check" size={14}/>}</span>}
    </button>
  );
  return <>
    <div className="lbl">Udseende</div>
    {item(look === "classic", <>Klassisk <small>– som du kender det</small></>, () => saveAppearance({ look: "classic" }), "layout-sidebar")}
    {item(look === "glass", <>Glas <small>– svævende menu og glasflader</small></>, () => saveAppearance({ look: "glass" }), "sparkles")}
    {item(look === "pearl", <>Perle <small>– lys og luftig med ikonmenu</small></>, () => saveAppearance({ look: "pearl" }), "sun")}
    <div className="fd-menu-divider"/>
    {look === "classic" && <><div className="lbl">Stil</div>
    {item(skin === "command", <>Command <small>– mørk med sidemenu</small></>, () => chooseSkin("command"))}
    {item(skin === "aurora", <>Aurora <small>– lys med topmenu</small></>, () => chooseSkin("aurora"))}
    <div className="fd-menu-divider"/></>}
    <div className="lbl">Tema</div>
    {item(theme === "light", "Lyst", () => saveAppearance({ theme: "light" }), "sun")}
    {item(theme === "dark", "Mørkt", () => saveAppearance({ theme: "dark" }), "moon")}
    {item(theme === "system", "Som systemet", () => saveAppearance({ theme: "system" }), "palette")}
    {look === "classic" && <><div className="fd-menu-divider"/>
    <div className="lbl">Menu</div>
    {item(nav === "side", "I siden", () => saveAppearance({ nav: "side" }), "layout-sidebar")}
    {item(nav === "top", "I toppen", () => saveAppearance({ nav: "top" }), "layout-navbar")}</>}
  </>;
}

/** Statuslinjen (iPhone/Android) får sidens baggrundsfarve fra det valgte tema, så der ikke står en hvid bjælke over appen. */
export function syncThemeColor() {
  const color = getComputedStyle(document.documentElement).getPropertyValue("--body").trim();
  if (!color) return;
  const metas = document.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]');
  if (metas.length) metas.forEach(meta => { meta.content = color; });
  else {
    const meta = document.createElement("meta");
    meta.name = "theme-color"; meta.content = color;
    document.head.appendChild(meta);
  }
}

/** Sidste ord i overskriften får sin egen form i Perle (samme tekst i de andre udseender). */
function titleParts(title: string) {
  const cut = title.lastIndexOf(" ");
  return cut < 0 ? title : <>{title.slice(0, cut + 1)}<em>{title.slice(cut + 1)}</em></>;
}

export function AppShell({ children }: { children: ReactNode }) {
  const location = useLocation();
  const navigate = useNavigate();
  const [collapsed, setCollapsed] = useState(() => readStored("hch5-v2-sidebar", "0") === "1");
  const [look, setLook] = useState<Look>(readLook);
  const [theme, setTheme] = useState<ThemeMode>(() => readTheme());
  const [skin, setSkin] = useState<Skin>(readSkin);
  const [classicNav, setNav] = useState<NavPosition>(readNav);
  const nav = usesGlass(look) ? "glass" : classicNav;
  const rail = collapsed || look === "pearl";
  const [menu, setMenu] = useState<string | null>(null);
  const [sheet, setSheet] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const searchRef = useRef<HTMLInputElement>(null);
  const [now, setNow] = useState(new Date());
  const [unit, setUnit] = useState<UnitState>({});
  const unitLabel = unit.unit_generation === "mk2" ? String(unit.unit_model ?? "HCH5 MKII") : "HCH5 MK1";
  const [online, reportPoll] = usePollHealth(2);
  const [version, setVersion] = useState("—");
  const [notice, setNotice] = useState("");
  const [availableUpdate, setAvailableUpdate] = useState<string | null>(null);
  const [auth, setAuth] = useState<AuthStatus>({});
  const [authLoading, setAuthLoading] = useState(true);

  const refreshAuth = useCallback(async () => {
    try { setAuth(await requestJson<AuthStatus>("/api/auth/status", { timeoutMs: 3500 })); }
    catch { /* keep the last known session; the server still enforces every request */ }
    finally { setAuthLoading(false); }
  }, []);
  useEffect(() => { void refreshAuth(); }, [refreshAuth]);
  const session = useMemo(() => ({
    auth, loading: authLoading, refresh: refreshAuth,
    can: (permission: Permission) => sessionCan(auth, permission),
  }), [auth, authLoading, refreshAuth]);
  const haLink = readHaLink(unit);
  const haInfo = haLinkText(haLink);
  const outdoorValue = unit.outdoor_temp ?? unit.outdoor_temperature;
  const outdoorTemp = unit.available === true && typeof outdoorValue === "number" && Number.isFinite(outdoorValue) ? outdoorValue : null;
  const weather = unit.weather && typeof unit.weather === "object" ? unit.weather as WeatherSummary : null;
  // Only shown once Home Assistant is part of the setup (has been seen, or Smart Auto needs it).
  const haVisible = haLink.state !== null && (haLink.state !== "never" || haLink.required);
  const haChipContent = <><span className="live-dot" />HA{haLink.state !== "online" && <small>{haInfo.label}</small>}</>;
  const haChip = !haVisible ? null : sessionCan(auth, "configure")
    ? <NavLink to="/home-assistant" className={`status-chip ha-chip tone-${haInfo.tone}`} title={`Home Assistant: ${haInfo.label}. ${haInfo.detail}`}>{haChipContent}</NavLink>
    : <span className={`status-chip ha-chip tone-${haInfo.tone}`} title={`Home Assistant: ${haInfo.label}. ${haInfo.detail}`}>{haChipContent}</span>;
  const visibleNavigation = navigation.filter(item => item[3] === null || session.can(item[3]));
  const topItems = visibleNavigation.filter(item => item[4] === null);
  const groups = [...new Set(visibleNavigation.map(item => item[4]).filter((group): group is NonNullable<typeof group> => group !== null))]
    .map(group => ({ label: group, items: visibleNavigation.filter(item => item[4] === group) }));
  // Fanebjælken på mobil: fire faste faner (spring dem over, man ikke har adgang til) + "Mere".
  const tabItems = [...TABBAR.map(to => visibleNavigation.find(item => item[0] === to)).filter(Boolean) as NavItem[],
    ...visibleNavigation.filter(item => !TABBAR.includes(item[0]))].slice(0, 4);
  const sheetItems = visibleNavigation.filter(item => !tabItems.includes(item));
  const logout = async () => {
    try { await postJson("/api/auth/logout", {}, auth.csrf ?? undefined); } catch { /* go to login regardless */ }
    window.location.href = "/login";
  };

  const [systemDark, setSystemDark] = useState(() => typeof matchMedia === "function" && matchMedia("(prefers-color-scheme: dark)").matches);
  useEffect(() => {
    if (typeof matchMedia !== "function") return;
    const query = matchMedia("(prefers-color-scheme: dark)");
    const update = () => setSystemDark(query.matches);
    query.addEventListener?.("change", update);
    return () => query.removeEventListener?.("change", update);
  }, []);
  const effectiveTheme = theme !== "system" ? theme : systemDark ? "dark" : "light";
  const noticeContext = useMemo(() => ({ notice, setNotice }), [notice]);
  const [title, subtitle] = routeTitles[location.pathname] ?? ["HCH5 Control", "Local ventilation controller"];

  useEffect(() => {
    applyAppearance(document.documentElement, look, skin, classicNav, effectiveTheme);
    if (look === "classic") writeTheme(theme, look);
    syncThemeColor();
  }, [look, theme, effectiveTheme, skin, classicNav]);

  useEffect(() => {
    const syncPreferences = () => {
      setLook(readLook());
      setTheme(readTheme());
      setSkin(readSkin());
      setNav(readNav());
      setCollapsed(readStored("hch5-v2-sidebar", "0") === "1");
      document.documentElement.dataset.motion = readStored("hch5-v2-motion", "normal");
    };
    syncPreferences();
    return onAppearance(syncPreferences);
  }, []);

  useEffect(() => {
    document.body.dataset.sidebar = collapsed ? "collapsed" : "expanded";
    try { localStorage.setItem("hch5-v2-sidebar", collapsed ? "1" : "0"); } catch {}
  }, [collapsed]);

  useEffect(() => {
    const tick = window.setInterval(() => setNow(new Date()), 30000);
    return () => window.clearInterval(tick);
  }, []);

  useEffect(() => { setNotice(""); setMenu(null); setSheet(false); setQuery(""); }, [location.pathname]);

  // Menuer lukkes med Escape eller et klik udenfor; Ctrl/Cmd+K åbner søgningen.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") { setMenu(null); setSheet(false); }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") { event.preventDefault(); flushSync(() => setMenu("search")); searchRef.current?.focus(); }
    };
    const onDown = (event: MouseEvent) => { if (!(event.target as Element | null)?.closest?.("[data-menu-root]")) setMenu(null); };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onDown);
    return () => { window.removeEventListener("keydown", onKey); window.removeEventListener("mousedown", onDown); };
  }, []);

  useEffect(() => {
    let cancelled = false;
    // The answer is shared between all open tabs through localStorage, and the Pi
    // answers from its own cache (cached: true), so many tabs do not mean many
    // GitHub fetches. The saved channel decides beta or stable (no target sent).
    const KEY = "hch5-update-check";
    const FRESH_MS = 10 * 60 * 1000;
    const readShared = (): { at: number; text: string | null } | null => {
      try {
        const parsed = JSON.parse(localStorage.getItem(KEY) ?? "null");
        return parsed && typeof parsed.at === "number" ? { at: parsed.at, text: typeof parsed.text === "string" ? parsed.text : null } : null;
      } catch { return null; }
    };
    const check = async () => {
      const shared = readShared();
      if (shared && Date.now() - shared.at < FRESH_MS) { setAvailableUpdate(shared.text); return; }
      try {
        const auth = await requestJson<{ csrf?: string | null }>("/api/auth/status", { timeoutMs: 3500 });
        if (!auth.csrf) return;
        const result = await postJson<UpdateInfo>("/api/admin/action", { action: "check_update", cached: true }, auth.csrf);
        const label = result.update?.running ? "Installerer opdatering" : result.update_available ? result.available_version ?? "Opdatering klar" : null;
        try { localStorage.setItem(KEY, JSON.stringify({ at: result.update?.running ? Date.now() - FRESH_MS + 60000 : Date.now(), text: label })); } catch { /* private window: just check again later */ }
        if (!cancelled) setAvailableUpdate(label);
      } catch {
        // A temporarily unavailable update service must not affect control.
      }
    };
    const onVisible = () => { if (document.visibilityState === "visible") void check(); };
    void check();
    const timer = window.setInterval(() => void check(), 15 * 60 * 1000);
    document.addEventListener("visibilitychange", onVisible);
    return () => { cancelled = true; window.clearInterval(timer); document.removeEventListener("visibilitychange", onVisible); };
  }, []);

  useEffect(() => {
    let cancelled = false;
    const poll = async () => {
      try {
        const next = await requestJson<UnitState>("/state.json", { timeoutMs: 2500 });
        if (cancelled) return;
        setUnit(next);
        reportPoll(next.available === true || next.bus_traffic === true);
        const versionValue = next.version ?? next.app_version ?? next.gateway_version;
        if (versionValue) setVersion(String(versionValue));
      } catch {
        if (!cancelled) reportPoll(false);
      }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 5000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [reportPoll]);

  const needle = query.trim().toLowerCase();
  const results = searchPages([...visibleNavigation, ...searchExtras], query);
  const current = Math.min(active, Math.max(results.length - 1, 0));
  const go = (to: string) => { navigate(to); setMenu(null); setQuery(""); searchRef.current?.blur(); };
  // Søgefeltet findes i begge menuplaceringer (som Fleetdeck); på telefonen åbnes det med søgeknappen.
  const searchBox = (
    <div className="fd-search" data-menu-root data-open={menu === "search" ? "" : undefined}>
      <TablerIcon name="search"/>
      <input ref={searchRef} type="search" value={query} placeholder="Søg efter sider, sensorer, indstillinger…" aria-label="Søg"
        role="combobox" aria-expanded={menu === "search" && !!needle} aria-controls="fd-search-results" aria-autocomplete="list" enterKeyHint="search"
        onFocus={() => setMenu("search")} onChange={event => { setQuery(event.target.value); setActive(0); setMenu("search"); }}
        onKeyDown={event => {
          if (event.key === "ArrowDown" && results.length) { event.preventDefault(); setActive((current + 1) % results.length); }
          else if (event.key === "ArrowUp" && results.length) { event.preventDefault(); setActive((current - 1 + results.length) % results.length); }
          else if (event.key === "Enter" && results[current]) go(results[current][0]);
          else if (event.key === "Escape") { setMenu(null); searchRef.current?.blur(); }
        }}/>
      <kbd>Ctrl K</kbd>
      {menu === "search" && needle && <div className="fd-drop fd-search-results" id="fd-search-results" role="listbox">
        {results.length ? results.map(([to, label, icon, , group], index) => <NavLink key={to} to={to} role="option" aria-selected={index === current} data-current={index === current ? "" : undefined}
          onMouseEnter={() => setActive(index)} onClick={() => { setMenu(null); setQuery(""); }}>
          <TablerIcon name={icon}/>{label}<small>{group ?? routeTitles[to]?.[1] ?? extraTitles[to]}</small></NavLink>) : <div className="lbl">Ingen sider passer</div>}
      </div>}
    </div>
  );
  const openSearch = () => {
    if (menu === "search") { setMenu(null); return; }
    // flushSync: feltet skal være synligt, før det får fokus (ellers kommer tastaturet ikke frem på iPhone).
    flushSync(() => setMenu("search"));
    searchRef.current?.focus();
  };
  const updateCount = availableUpdate && session.can("system") ? 1 : 0;
  const count = (to: string) => to === "/updates" && updateCount ? <span className="fd-count" data-red>{updateCount}</span> : null;
  const navLink = ([to, label, icon]: NavItem, onClick?: () => void) => (
    <NavLink key={to} to={to} onClick={onClick} className="fd-nav" data-active={location.pathname === to ? "" : undefined} title={collapsed && nav === "side" ? label : undefined}>
      <TablerIcon name={icon} size={18} stroke={1.6}/>
      <span className="fd-nav-label">{label}</span>{count(to)}
    </NavLink>
  );
  const footer = `Dantherm Control ${version !== "—" ? version : ""} · ${unitLabel}`.replace("  ", " ");
  const appearanceIcon = effectiveTheme === "dark" ? "moon" : "sun";

  const appearanceChoices = <AppearanceChoices look={look} skin={skin} theme={theme} nav={classicNav} onDone={() => setMenu(null)}/>;
  const userMenu = <>
    <div className="fd-user-head"><strong>{auth.username}</strong>{auth.role && <small>{ROLE_NAMES[auth.role].da}</small>}</div>
    <div className="fd-menu-divider"/>
    <NavLink to="/settings?section=security" role="menuitem" onClick={() => setMenu(null)}><TablerIcon name="user"/>Min konto</NavLink>
    {auth.enabled !== false && <button type="button" role="menuitem" className="fd-menu-item danger" onClick={() => void logout()}><TablerIcon name="logout" size={14}/><span>Log ud</span></button>}
  </>;

  return (
    <div className="app-shell fd-app" data-collapsed={collapsed && nav === "side" ? "" : undefined} data-glass-rail={rail && nav === "glass" ? "" : undefined}>
      <header className="fd-header topbar-v2 pro-topbar" data-update={updateCount ? "" : undefined}>
        <span className="only-mobile"><span className="fd-mobile-brand"><Logo size={26}/><strong>{title}</strong></span></span>
        {nav === "top"
          ? <>
              <NavLink to="/overview" className="fd-brand only-desktop"><Logo size={26}/><span>Dantherm Control</span></NavLink>
              <nav className="fd-topnav only-desktop sidebar-nav" aria-label="Primær navigation">
                {topItems.map(([to, label]) => <NavLink key={to} to={to} className="fd-top" data-active={location.pathname === to ? "" : undefined}>{label}{count(to)}</NavLink>)}
                {groups.map(group => {
                  const on = group.items.some(item => item[0] === location.pathname);
                  const open = menu === `group:${group.label}`;
                  return <span key={group.label} className="fd-top-group" data-menu-root>
                    <button type="button" className="fd-top" aria-haspopup="menu" aria-expanded={open} data-active={on || open ? "" : undefined} onClick={() => setMenu(open ? null : `group:${group.label}`)}>
                      {group.label}{group.items.some(item => item[0] === "/updates") && updateCount ? <span className="fd-count" data-red>{updateCount}</span> : null}<TablerIcon name="chevron-down" size={14}/>
                    </button>
                    {/* Linkene ligger altid i DOM'en (skjult, når menuen er lukket), så de kan findes med tastatur og test. */}
                    <div className="fd-drop" role="menu" hidden={!open}>
                      {group.items.map(([to, label, icon]) => <NavLink key={to} to={to} role="menuitem" data-active={location.pathname === to ? "" : undefined} onClick={() => setMenu(null)}><TablerIcon name={icon}/>{label}{to === "/updates" && updateCount ? <span className="badge b-blue fd-drop-badge">1</span> : null}</NavLink>)}
                    </div>
                  </span>;
                })}
              </nav>
              {searchBox}
            </>
          : searchBox}
        {nav === "glass" && <div className="gl-title only-desktop" aria-hidden="true"><strong>{titleParts(title)}</strong><span>{subtitle}</span></div>}
        <div className="spacer"/>
        <div className="topbar-actions">
          <span className="fd-menu-root only-mobile" data-menu-root>
            <button className="fd-icon-btn icon-button topbar-search-btn" type="button" aria-label="Søg" aria-expanded={menu === "search"} data-active={menu === "search" ? "" : undefined} onClick={openSearch}>
              <TablerIcon name="search" size={18}/>
            </button>
          </span>
          <TopbarWeather outdoorTemp={outdoorTemp} weather={weather} />
          {availableUpdate && session.can("system") && <NavLink className="topbar-update-tab" to="/updates" title={availableUpdate} aria-label={availableUpdate === "Installerer opdatering" ? availableUpdate : `Opdatering klar: ${availableUpdate}`}><RefreshCw size={15}/><span className="topbar-update-label">{availableUpdate === "Installerer opdatering" ? availableUpdate : "Opdatering klar"}</span><span className="topbar-update-mobile-label">{availableUpdate === "Installerer opdatering" ? "Installerer" : "Opdatering"}</span>{availableUpdate !== "Installerer opdatering" && <small>{availableUpdate}</small>}</NavLink>}
          <div className="topbar-clock only-desktop"><strong>{now.toLocaleTimeString("da-DK", { hour: "2-digit", minute: "2-digit" })}</strong><span>{now.toLocaleDateString("da-DK", { day: "2-digit", month: "short", year: "numeric" })}</span></div>
          {notice && <div className={`topbar-control-notice${notice.startsWith("Kunne") ? " error" : ""}`} role="status" title={notice}><strong>Seneste ændring</strong><span>{notice}</span></div>}
          <span className={`status-chip fd-activity${online ? " ok" : " muted"}`} title={online ? "Forbindelse til anlægget" : "Venter på data fra anlægget"}><span className="live-dot" /> {online ? "Forbundet" : "Afventer"}</span>
          {haChip}
          <span className="fd-menu-root only-desktop" data-menu-root>
            <button className="fd-icon-btn icon-button" type="button" aria-label="Udseende" aria-haspopup="menu" aria-expanded={menu === "appearance"} onClick={() => setMenu(menu === "appearance" ? null : "appearance")}>
              <TablerIcon name={appearanceIcon} size={17}/>
            </button>
            {menu === "appearance" && <div className="fd-drop fd-drop-right" role="menu">{appearanceChoices}</div>}
          </span>
          {auth.username && <span className="fd-menu-root topbar-user" data-menu-root title={auth.role ? ROLE_NAMES[auth.role].da : undefined}>
            <button type="button" className="fd-avatar" aria-label={`Konto: ${auth.username}`} aria-haspopup="menu" aria-expanded={menu === "user"} onClick={() => setMenu(menu === "user" ? null : "user")}>{initials(auth.username)}</button>
            {menu === "user" && <div className="fd-drop fd-drop-right" role="menu">
              {userMenu}
            </div>}
          </span>}
        </div>
      </header>

      {nav === "side" && <aside className="fd-navbar sidebar" aria-label="Primær navigation">
        <div className="fd-navbar-brand">
          <NavLink to="/overview" className="fd-brand"><Logo size={30}/>{!collapsed && <span>Dantherm Control</span>}</NavLink>
          <button className="fd-collapse icon-button collapse-button" type="button" onClick={() => setCollapsed(value => !value)} aria-label={collapsed ? "Fold menu ud" : "Fold menu sammen"}>
            {collapsed ? <ChevronRight size={16} /> : <ChevronLeft size={16} />}
          </button>
        </div>
        <nav className="grow sidebar-nav">
          {topItems.map(item => navLink(item))}
          {groups.map(group => <div key={group.label} className="fd-nav-group">
            {!collapsed && <div className="fd-group">{group.label}</div>}
            {group.items.map(item => navLink(item))}
          </div>)}
        </nav>
        <div className="fd-foot sidebar-health">
          <span className={`live-dot${online ? "" : " offline"}`} />
          {!collapsed && <span><strong>{online ? "Anlæg online" : "Forbindelse afventer"}</strong><br/>{footer}</span>}
        </div>
      </aside>}
      {nav === "glass" && <GlassSidebar topItems={topItems} groups={groups} path={location.pathname} title={title} updates={updateCount}
        collapsed={rail} setCollapsed={setCollapsed} online={online} unitLabel={unitLabel} version={version} logo={<Logo size={40}/>}
        canDiagnose={session.can("diagnostics")} menu={menu} setMenu={setMenu} openSearch={openSearch}
        user={auth.username ? { name: auth.username, role: auth.role ? ROLE_NAMES[auth.role].da : "", initials: initials(auth.username) } : null}
        userMenu={userMenu} appearance={appearanceChoices} appearanceIcon={appearanceIcon}/>}

      <SessionContext.Provider value={session}>
        <TopbarNoticeContext.Provider value={noticeContext}>
          <main className="fd-main content-stage">
            <div className="fd-head fd-page-head only-desktop"><div><h1 className="fd-title">{title}</h1><div className="fd-sub">{subtitle}</div></div></div>
            {children}
          </main>
        </TopbarNoticeContext.Provider>
      </SessionContext.Provider>

      <div className="fd-sheet" data-open={sheet ? "" : undefined} aria-hidden={!sheet}>
        {sheetItems.filter(item => item[4] === null).map(item => navLink(item, () => setSheet(false)))}
        {groups.map(group => {
          const items = group.items.filter(item => sheetItems.includes(item));
          return items.length ? <div key={group.label}><div className="fd-group">{group.label}</div>{items.map(item => navLink(item, () => setSheet(false)))}</div> : null;
        })}
        <div className="fd-group">Udseende</div>
        <div className="fd-sheet-appearance" role="menu"><AppearanceChoices look={look} skin={skin} theme={theme} nav={classicNav}/></div>
        {auth.username && <>
          <div className="fd-group">Konto</div>
          <NavLink to="/settings?section=security" className="fd-nav" onClick={() => setSheet(false)}><TablerIcon name="user" size={18} stroke={1.6}/><span>Min konto · {auth.username}</span></NavLink>
          {auth.enabled !== false && <button type="button" className="fd-nav fd-nav-danger" onClick={() => void logout()}><TablerIcon name="logout" size={18} stroke={1.6}/><span>Log ud</span></button>}
        </>}
        <div className="fd-foot">{footer}</div>
      </div>
      <PullToRefresh/>
      <nav className="fd-tabbar" aria-label="Faner">
        {tabItems.map(([to, label, icon, , , short]) => <NavLink key={to} to={to} data-active={location.pathname === to && !sheet ? "" : undefined} onClick={() => setSheet(false)}><span><TablerIcon name={icon}/></span>{short ?? label}</NavLink>)}
        <button type="button" data-active={sheet ? "" : undefined} aria-expanded={sheet} onClick={() => setSheet(value => !value)}><span><TablerIcon name="dots"/>{updateCount && sheetItems.some(item => item[0] === "/updates") ? <b data-red>1</b> : null}</span>Mere</button>
      </nav>
    </div>
  );
}
