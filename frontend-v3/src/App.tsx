import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Ellipsis,
  LayoutDashboard,
  Layers,
  LogOut,
  Monitor,
  Moon,
  RefreshCw,
  Snowflake,
  Sun,
  X,
} from "lucide-react";
import { applyTheme, fetchLive, postJson, readDiagramStyle, readThemeChoice, saveDiagramStyle } from "./api";
import { fmtInt, fmtTemp, num, str, valveInfo, type AlarmItem, type AuthState, type DiagramStyle, type Dict, type ThemeChoice } from "./types";
import { afterheatDriverMode, hardwareProfile, studioSubtitle } from "./hardware";
import {
  NAV_GROUP_LABELS,
  resolveRoute,
  routeRoleGated,
  routeToHash,
  viewTabs,
  viewVisible,
  visibleViews,
  type NavContext,
  type NavView,
  type ViewId,
} from "./nav";
import { NAV_ICONS } from "./navIcons";
import { installMotionPause } from "./motion";
import { OverviewView } from "./views/OverviewView";
import { HistoryView } from "./views/HistoryView";
import { ScheduleView } from "./views/ScheduleView";
import { ComfortView } from "./views/ComfortView";
import { MessagesView } from "./views/MessagesView";
import { AccessView } from "./views/AccessView";
import { SetupView } from "./views/SetupView";
import { SystemView } from "./views/SystemView";
import { PullToRefresh } from "./components/PullToRefresh";
import { FanCommissioningGuide } from "./components/FanCommissioningGuide";
import { OPEN_EVENT, canCommission, shouldAutoOpen, snooze } from "./fanCommissioning";

function sessionStore(): Storage | null {
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

/** Et menupunkt i venstre side eller i mobilmenuens "Mere". */
function NavButton({
  item,
  active,
  badge,
  onSelect,
  className,
}: {
  item: NavView;
  active: boolean;
  badge?: number;
  onSelect: (id: ViewId) => void;
  className: string;
}) {
  const Icon = NAV_ICONS[item.icon];
  return (
    <button
      type="button"
      className={`${className}${active ? " active" : ""}`}
      aria-current={active ? "page" : undefined}
      onClick={() => onSelect(item.id)}
    >
      <Icon size={18} />
      <span>{item.label}</span>
      {badge ? <span className="rail-badge">{badge}</span> : null}
    </button>
  );
}

export function App() {
  const [hash, setHash] = useState(() => window.location.hash);
  // Animationer står stille, mens fanen er skjult (1.14.0-beta.33).
  useEffect(() => installMotionPause(), []);
  const [moreOpen, setMoreOpen] = useState(false);
  const [theme, setTheme] = useState<ThemeChoice>(readThemeChoice);
  const [diagramStyle, setDiagramStyle] = useState<DiagramStyle>(readDiagramStyle);
  const [unit, setUnit] = useState<Dict>({});
  const [controller, setController] = useState<Dict>({});
  const [auth, setAuth] = useState<AuthState>({});
  const [online, setOnline] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [guideOpen, setGuideOpen] = useState(false);
  const guideShown = useRef(false);

  useEffect(() => {
    applyTheme(theme);
    if (theme !== "system") return;
    const mq = window.matchMedia?.("(prefers-color-scheme: light)");
    const listener = () => applyTheme("system");
    mq?.addEventListener?.("change", listener);
    return () => mq?.removeEventListener?.("change", listener);
  }, [theme]);

  useEffect(() => {
    saveDiagramStyle(diagramStyle);
  }, [diagramStyle]);

  // "Mere" på mobilen lukkes med Escape.
  useEffect(() => {
    if (!moreOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMoreOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [moreOpen]);

  useEffect(() => {
    const onHash = () => setHash(window.location.hash);
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const navigate = useCallback((next: ViewId, nextTab?: string) => {
    const nextHash = routeToHash({ view: next, tab: nextTab });
    window.location.hash = nextHash;
    setHash(nextHash);
    setMoreOpen(false);
    if (!nextTab) {
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  }, []);

  const syncInFlight = useRef(false);
  const sync = useCallback(async (manual = false) => {
    if (syncInFlight.current && !manual) return;
    syncInFlight.current = true;
    if (manual) setRefreshing(true);
    try {
      const data = await fetchLive();
      setUnit(data.unit ?? {});
      setController(data.controller ?? {});
      setAuth(data.auth ?? {});
      setOnline(true);
      setLoaded(true);
    } catch {
      setOnline(false);
    } finally {
      syncInFlight.current = false;
      if (manual) setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void sync();
    const timer = window.setInterval(() => {
      if (document.visibilityState !== "hidden") void sync();
    }, 2500);
    const onVisible = () => {
      if (document.visibilityState === "visible") void sync();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [sync]);

  const handleUpdated = useCallback(
    (nextController?: Dict) => {
      if (nextController && typeof nextController === "object") {
        setController(prev => ({ ...prev, ...nextController }));
      }
      void sync();
    },
    [sync],
  );

  // The commissioning guide opens by itself on every page load until it is done
  // (not after "Jeg skriver tallene ind senere" in this browser session).
  const allowedToCommission = canCommission(auth);
  useEffect(() => {
    if (!loaded || !shouldAutoOpen(controller, sessionStore(), guideShown.current, allowedToCommission)) return;
    guideShown.current = true;
    setGuideOpen(true);
  }, [loaded, controller, allowedToCommission]);

  useEffect(() => {
    const open = () => {
      guideShown.current = true;
      setGuideOpen(true);
    };
    window.addEventListener(OPEN_EVENT, open);
    return () => window.removeEventListener(OPEN_EVENT, open);
  }, []);

  const handleLogout = async () => {
    try {
      await postJson("/api/auth/logout", {}, auth.csrf);
    } catch {
      // ignore
    }
    window.location.assign("/login");
  };

  const alarms = (Array.isArray(controller.diagnostics_alarms) ? controller.diagnostics_alarms : []) as AlarmItem[];
  const rs485Ok = controller.rs485_healthy !== false;
  const outdoor = num(controller.outdoor_temperature) ?? num(unit.outdoor_temp);
  const supply = num(controller.actual_supply_air_temperature) ?? num(unit.heating_coil_after_temperature) ?? num(unit.supply_temp);
  const level = num(controller.effective_level);
  const hw = hardwareProfile(controller);
  const valve = valveInfo(controller);
  const driverMode = afterheatDriverMode(valve);
  const frostLocked =
    hw.afterheat && (controller.afterheat_frost_lock === true || controller.frost_lock_active === true);
  const dryActive = controller.dry_protection_active === true || controller.dry_release_active === true;
  const decisionText = str(
    controller.effective_reason,
    loaded ? "Overvåger luftkvalitet og temperaturer" : "Forbinder til ventilationsanlægget…",
  );

  // Menuen: hvilke sider og faner der findes for anlægget og rollen (nav.ts).
  const navCtx: NavContext = useMemo(
    () => ({ afterheat: hw.afterheat, role: auth.role, authEnabled: auth.enabled }),
    [hw.afterheat, auth.role, auth.enabled],
  );
  const { route, replaceWith } = useMemo(() => resolveRoute(hash, navCtx), [hash, navCtx]);
  const view = route.view;
  const tab = route.tab;
  const tabs = useMemo(() => viewTabs(view, navCtx), [view, navCtx]);
  const selectTab = useCallback((nextTab: string) => navigate(view, nextTab), [navigate, view]);
  const canOpen = useCallback((id: ViewId) => viewVisible(id, navCtx), [navCtx]);
  // Indtil rollen kendes (første svar fra /api/live), vises sider og faner med
  // rollekrav ikke, så en almindelig bruger aldrig ser dem blinke.
  const awaitingRole = !loaded && routeRoleGated(route);
  const shownView: ViewId | null = awaitingRole ? null : view;

  // Gamle bogmærker (#/settings, #/technique …), ukendte faner og sider, rollen
  // ikke må se: skift adressen uden at lægge et ekstra trin i historikken.
  useEffect(() => {
    if (replaceWith === null) return;
    const url = replaceWith || `${window.location.pathname}${window.location.search}`;
    window.history.replaceState(window.history.state, "", url);
    setHash(replaceWith);
  }, [replaceWith]);

  const navViews = visibleViews(navCtx);
  const dailyViews = navViews.filter(v => v.group === "daily");
  const adminViews = navViews.filter(v => v.group === "admin");
  const badgeFor = (id: ViewId) => (id === "messages" && alarms.length > 0 ? alarms.length : undefined);
  const moreActive = adminViews.some(v => v.id === view);

  return (
    <div className="studio-shell">
      <PullToRefresh onRefresh={() => sync(true)} />
      <aside className="studio-rail" aria-label="Hovedmenu">
        <div className="brand-block">
          <div className="brand-logo" aria-hidden="true">
            <img src="/assets/brand-mark.svg?v=2" alt="" width={36} height={36} />
          </div>
          <div className="brand-title">
            <strong>Dantherm Control</strong>
            <span>{studioSubtitle(hw, driverMode)}</span>
          </div>
        </div>

        <nav className="rail-nav">
          {dailyViews.map(item => (
            <NavButton key={item.id} item={item} active={view === item.id} badge={badgeFor(item.id)} onSelect={navigate} className="rail-btn" />
          ))}
          {adminViews.length > 0 && (
            <div className="rail-group" role="group" aria-label={NAV_GROUP_LABELS.admin}>
              <span className="rail-group-label">{NAV_GROUP_LABELS.admin}</span>
              {adminViews.map(item => (
                <NavButton key={item.id} item={item} active={view === item.id} onSelect={navigate} className="rail-btn" />
              ))}
            </div>
          )}
        </nav>

        <div className="rail-footer">
          <div className="theme-seg" style={{ gridTemplateColumns: "repeat(2, 1fr)" }} role="group" aria-label="Vælg anlægstegning">
            <button
              type="button"
              className={diagramStyle === "hch5" ? "active" : ""}
              onClick={() => setDiagramStyle("hch5")}
              title="Samlet animeret 3D HCH5-kort (samme som i Home Assistant)"
            >
              <Layers size={13} /> HCH5 3D
            </button>
            <button
              type="button"
              className={diagramStyle === "classic" ? "active" : ""}
              onClick={() => setDiagramStyle("classic")}
              title="Klassisk Studio v3 anlægstegning"
            >
              <LayoutDashboard size={13} /> Klassisk
            </button>
          </div>

          <div className="theme-seg" role="group" aria-label="Vælg tema">
            <button type="button" className={theme === "light" ? "active" : ""} onClick={() => setTheme("light")} title="Lyst tema">
              <Sun size={13} /> Lys
            </button>
            <button type="button" className={theme === "dark" ? "active" : ""} onClick={() => setTheme("dark")} title="Mørkt tema">
              <Moon size={13} /> Mørk
            </button>
            <button type="button" className={theme === "system" ? "active" : ""} onClick={() => setTheme("system")} title="Følg enhed">
              <Monitor size={13} /> Auto
            </button>
          </div>

          {auth.enabled && auth.username && (
            <button type="button" className="rail-btn" onClick={() => void handleLogout()}>
              <LogOut size={16} />
              <span>Log ud ({auth.username})</span>
            </button>
          )}
        </div>
      </aside>

      <main className="studio-main">
        <header className="studio-topbar">
          <div className="status-hero">
            <span className={`live-pill${!online || !rs485Ok ? " warn" : ""}`}>
              <span className="live-dot" />
              {!online ? (loaded ? "Ingen kontakt · seneste tal" : "Forbinder…") : rs485Ok ? "Live · RS485" : "Tjek RS485"}
            </span>
            <span style={{ fontSize: "0.9rem", fontWeight: 540 }}>
              {level !== null && <strong className="tabular">Trin {fmtInt(level)} · </strong>}
              <span style={{ color: "var(--text-secondary)" }}>{decisionText}</span>
            </span>
          </div>

          <div className="topbar-chips">
            {outdoor !== null && (
              <span className="chip">
                Ude <strong>{fmtTemp(outdoor)}</strong>
              </span>
            )}
            {supply !== null && (
              <span className="chip">
                Indblæsning <strong>{fmtTemp(supply)}</strong>
              </span>
            )}
            {hw.afterheat && hw.valve && (valve.known || valve.shellyConfigured) && (
              <span
                className={`chip${valve.takeover ? " amber" : ""}`}
                style={
                  valve.controller === "shelly" || valve.controller === "starting"
                    ? { borderColor: "var(--accent-teal)", color: "var(--accent-teal)" }
                    : undefined
                }
                title={
                  valve.takeover
                    ? valve.takeover.headline
                    : valve.controller === "shelly"
                      ? "Eftervarmefladen styres af din 0–10 V Shelly-styring"
                      : valve.controller === "starting"
                        ? "Din 0–10 V Shelly-styring er ved at overtage ventilen"
                        : "Eftervarmefladen styres af HAC 1"
                }
              >
                {valve.controller === "shelly"
                  ? "0–10 V Shelly"
                  : valve.controller === "starting"
                    ? "0–10 V starter…"
                    : valve.takeover
                      ? "HAC 1 har overtaget"
                      : "HAC 1 styrer"}
              </span>
            )}
            {frostLocked && (
              <span
                className="chip frost"
                title={str(
                  controller.afterheat_frost_lock_reason ?? controller.frost_lock_reason,
                  "Vandfladen beskyttes mod frost",
                )}
              >
                <Snowflake size={14} /> Frostlås aktiv
              </span>
            )}
            {dryActive && (
              <span className="chip amber" title={str(controller.dry_reason)}>
                <Activity size={14} /> Fugtbeskyttelse
              </span>
            )}
            {alarms.length > 0 && (
              <button type="button" className="chip amber" style={{ cursor: "pointer" }} onClick={() => navigate("messages", "alarms")}>
                <AlertTriangle size={14} /> {alarms.length} {alarms.length === 1 ? "advarsel" : "advarsler"}
              </button>
            )}
            <button
              type="button"
              className="btn-secondary"
              style={{ padding: "6px 10px", borderRadius: "999px" }}
              onClick={() => void sync(true)}
              title="Opdatér nu"
              aria-label="Opdatér nu"
            >
              <RefreshCw size={14} className={refreshing ? "spin" : ""} />
            </button>
          </div>
        </header>

        {awaitingRole && (
          <section className="s-card role-pending" aria-busy={online} aria-live="polite">
            <RefreshCw size={16} className={online ? "spin" : ""} aria-hidden="true" />
            <span>{online ? "Henter siden…" : "Ingen kontakt til anlægget endnu."}</span>
            {!online && (
              <button type="button" className="btn-secondary" onClick={() => void sync(true)}>
                Prøv igen
              </button>
            )}
          </section>
        )}
        {shownView === "overview" && (
          <OverviewView
            unit={unit}
            controller={controller}
            csrf={auth.csrf}
            diagramStyle={diagramStyle}
            onChangeDiagramStyle={setDiagramStyle}
            onUpdated={handleUpdated}
            onNavigate={navigate}
            canOpen={canOpen}
          />
        )}
        {shownView === "history" && <HistoryView controller={controller} />}
        {shownView === "schedule" && <ScheduleView controller={controller} csrf={auth.csrf} onUpdated={handleUpdated} />}
        {shownView === "comfort" && <ComfortView controller={controller} csrf={auth.csrf} onUpdated={handleUpdated} />}
        {shownView === "messages" && (
          <MessagesView
            auth={auth}
            csrf={auth.csrf}
            tabs={tabs}
            tab={tab}
            onSelectTab={selectTab}
            onNavigate={navigate}
            canOpenRemote={viewTabs("access", navCtx).some(t => t.id === "remote")}
          />
        )}
        {shownView === "access" && (
          <AccessView
            controller={controller}
            auth={auth}
            csrf={auth.csrf}
            tabs={tabs}
            tab={tab}
            onSelectTab={selectTab}
            onNavigate={navigate}
          />
        )}
        {shownView === "setup" && (
          <SetupView
            controller={controller}
            auth={auth}
            csrf={auth.csrf}
            onUpdated={handleUpdated}
            tabs={tabs}
            tab={tab}
            onSelectTab={selectTab}
          />
        )}
        {shownView === "system" && (
          <SystemView unit={unit} controller={controller} csrf={auth.csrf} tabs={tabs} tab={tab} onSelectTab={selectTab} />
        )}
      </main>

      {guideOpen && (
        <FanCommissioningGuide
          controller={controller}
          csrf={auth.csrf}
          onUpdated={handleUpdated}
          onClose={() => setGuideOpen(false)}
          onLater={() => {
            snooze(sessionStore());
            setGuideOpen(false);
          }}
        />
      )}

      <nav className="mobile-dock" aria-label="Mobilmenu">
        {dailyViews
          .filter(item => item.dock)
          .map(item => {
            const Icon = NAV_ICONS[item.icon];
            const badge = badgeFor(item.id);
            return (
              <button
                key={item.id}
                type="button"
                className={view === item.id ? "active" : ""}
                aria-current={view === item.id ? "page" : undefined}
                onClick={() => navigate(item.id)}
              >
                <span className="dock-icon">
                  <Icon size={19} />
                  {badge ? <span className="dock-badge">{badge}</span> : null}
                </span>
                <span>{item.short}</span>
              </button>
            );
          })}
        {adminViews.length > 0 && (
          <button
            type="button"
            className={moreActive || moreOpen ? "active" : ""}
            aria-expanded={moreOpen}
            aria-haspopup="menu"
            onClick={() => setMoreOpen(open => !open)}
          >
            <span className="dock-icon">
              <Ellipsis size={19} />
            </span>
            <span>Mere</span>
          </button>
        )}
      </nav>

      {moreOpen && (
        <div className="more-sheet-backdrop" onClick={() => setMoreOpen(false)}>
          <div
            className="more-sheet"
            role="menu"
            aria-label={NAV_GROUP_LABELS.admin}
            onClick={e => e.stopPropagation()}
          >
            <div className="more-sheet-head">
              <strong>{NAV_GROUP_LABELS.admin}</strong>
              <button type="button" className="btn-ghost" aria-label="Luk" onClick={() => setMoreOpen(false)}>
                <X size={16} />
              </button>
            </div>
            {adminViews.map(item => (
              <NavButton key={item.id} item={item} active={view === item.id} onSelect={navigate} className="rail-btn" />
            ))}
            {auth.enabled && auth.username && (
              <button type="button" className="rail-btn" onClick={() => void handleLogout()}>
                <LogOut size={18} />
                <span>Log ud ({auth.username})</span>
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
