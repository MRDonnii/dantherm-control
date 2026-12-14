import { useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  CalendarClock,
  Cpu,
  History,
  LayoutDashboard,
  Layers,
  LogOut,
  Monitor,
  Moon,
  RefreshCw,
  SlidersHorizontal,
  Snowflake,
  Sun,
  Wind,
  Wrench,
} from "lucide-react";
import { applyTheme, fetchLive, postJson, readDiagramStyle, readThemeChoice, saveDiagramStyle } from "./api";
import { fmtInt, fmtTemp, num, str, valveInfo, type AlarmItem, type AuthState, type DiagramStyle, type Dict, type ThemeChoice, type ViewId } from "./types";
import { afterheatDriverMode, hardwareProfile, studioSubtitle } from "./hardware";
import { installMotionPause } from "./motion";
import { OverviewView } from "./views/OverviewView";
import { HistoryView } from "./views/HistoryView";
import { ScheduleView } from "./views/ScheduleView";
import { SettingsView } from "./views/SettingsView";
import { TechniqueView } from "./views/TechniqueView";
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

function viewFromHash(): ViewId {
  const h = window.location.hash.replace(/^#\/?/, "").split("?")[0];
  if (h === "history" || h === "schedule" || h === "settings" || h === "technique" || h === "system") return h;
  return "overview";
}

function tabFromHash(): string | undefined {
  const query = window.location.hash.split("?")[1] ?? "";
  return new URLSearchParams(query).get("tab") || undefined;
}

export function App() {
  const [view, setView] = useState<ViewId>(viewFromHash);
  // Animationer står stille, mens fanen er skjult (1.14.0-beta.33).
  useEffect(() => installMotionPause(), []);
  const [tab, setTab] = useState<string | undefined>(tabFromHash);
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

  useEffect(() => {
    const onHash = () => {
      setView(viewFromHash());
      setTab(tabFromHash());
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const navigate = useCallback((next: ViewId, nextTab?: string) => {
    const query = nextTab ? `?tab=${encodeURIComponent(nextTab)}` : "";
    window.location.hash = next === "overview" && !query ? "" : `#/${next}${query}`;
    setView(next);
    setTab(nextTab);
    if (!nextTab) {
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  }, []);

  const sync = useCallback(async (manual = false) => {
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

  const navItems: { id: ViewId; label: string; icon: typeof LayoutDashboard; badge?: number }[] = [
    { id: "overview", label: "Overblik", icon: LayoutDashboard },
    { id: "history", label: "Historik", icon: History },
    { id: "schedule", label: "Ugeplan", icon: CalendarClock },
    { id: "settings", label: "Indstillinger", icon: SlidersHorizontal },
    { id: "technique", label: "Teknik & Styring", icon: Wrench },
    { id: "system", label: "System & Adgang", icon: Cpu, badge: alarms.length || undefined },
  ];

  return (
    <div className="studio-shell">
      <PullToRefresh onRefresh={() => sync(true)} />
      <aside className="studio-rail" aria-label="Hovedmenu">
        <div className="brand-block">
          <div className="brand-logo" aria-hidden="true">
            <Wind size={20} />
          </div>
          <div className="brand-title">
            <strong>Dantherm Control</strong>
            <span>{studioSubtitle(hw, driverMode)}</span>
          </div>
        </div>

        <nav className="rail-nav">
          {navItems.map(item => {
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                type="button"
                className={`rail-btn${view === item.id ? " active" : ""}`}
                onClick={() => navigate(item.id)}
              >
                <Icon size={18} />
                <span>{item.label}</span>
                {item.badge && <span className="rail-badge">{item.badge}</span>}
              </button>
            );
          })}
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
              {!online ? "Forbinder…" : rs485Ok ? "Live · RS485" : "Tjek RS485"}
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
              <button type="button" className="chip amber" style={{ cursor: "pointer" }} onClick={() => navigate("system")}>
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

        {view === "overview" && (
          <OverviewView
            unit={unit}
            controller={controller}
            csrf={auth.csrf}
            diagramStyle={diagramStyle}
            onChangeDiagramStyle={setDiagramStyle}
            onUpdated={handleUpdated}
            onNavigate={navigate}
          />
        )}
        {view === "history" && <HistoryView controller={controller} />}
        {view === "schedule" && <ScheduleView controller={controller} csrf={auth.csrf} onUpdated={handleUpdated} />}
        {view === "settings" && (
          <SettingsView
            controller={controller}
            auth={auth}
            csrf={auth.csrf}
            onUpdated={handleUpdated}
            tab={tab}
            onSelectTab={(nextTab: string) => navigate("settings", nextTab)}
          />
        )}
        {view === "technique" && (
          <TechniqueView
            unit={unit}
            controller={controller}
            csrf={auth.csrf}
            onUpdated={handleUpdated}
            tab={tab}
            onSelectTab={(nextTab: string) => navigate("technique", nextTab)}
          />
        )}
        {view === "system" && (
          <SystemView
            unit={unit}
            controller={controller}
            auth={auth}
            csrf={auth.csrf}
            tab={tab}
            onSelectTab={(nextTab: string) => navigate("system", nextTab)}
          />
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
        {navItems.map(item => {
          const Icon = item.icon;
          return (
            <button key={item.id} type="button" className={view === item.id ? "active" : ""} onClick={() => navigate(item.id)}>
              <Icon size={19} />
              <span>{item.label.split(" ")[0]}</span>
            </button>
          );
        })}
      </nav>
    </div>
  );
}
