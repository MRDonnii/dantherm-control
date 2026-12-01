import { useCallback, useEffect, useLayoutEffect, useRef, useState, type PointerEvent, type ReactNode, type SyntheticEvent } from "react";
import { NavLink } from "react-router-dom";
import { ChevronDown, ChevronLeft, ChevronRight, RefreshCw } from "lucide-react";
import { requestJson } from "../lib/api";
import { usePollHealth } from "../lib/connection";
import { runPullRefresh } from "../lib/pullRefresh";
import { TablerIcon, type TablerName } from "./TablerIcon";
import type { NavItem } from "./AppShell";

const GROUPS_KEY = "hch5-v2-glass-open";
/** Her er der ikke plads til den brede menu: den ligger som smal bjælke og åbnes oven på siden. */
const NARROW = "(max-width: 900px)";
const DESKTOP = "(min-width: 48.0625em)";

type Group = { label: string; items: readonly NavItem[] };
type Plant = { effective_level?: unknown; max_level?: unknown; standby_active?: unknown; diagnostics_alarm_count?: unknown };
type User = { name: string; role: string; initials: string };

export type GlassSidebarProps = {
  topItems: readonly NavItem[]; groups: readonly Group[]; path: string; title: string; updates: number;
  collapsed: boolean; setCollapsed: (value: boolean) => void;
  online: boolean; unitLabel: string; version: string; logo: ReactNode; canDiagnose: boolean;
  menu: string | null; setMenu: (menu: string | null) => void; openSearch: () => void;
  user: User | null; userMenu: ReactNode; appearance: ReactNode; appearanceIcon: TablerName;
};

function useMedia(query: string): boolean {
  const [on, setOn] = useState(() => typeof matchMedia === "function" && matchMedia(query).matches);
  useEffect(() => {
    if (typeof matchMedia !== "function") return;
    const media = matchMedia(query);
    const update = () => setOn(media.matches);
    update();
    media.addEventListener?.("change", update);
    return () => media.removeEventListener?.("change", update);
  }, [query]);
  return on;
}

function readOpen(): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(GROUPS_KEY) ?? "[]");
    return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
  } catch { return []; }
}

const finite = (value: unknown) => typeof value === "number" && Number.isFinite(value) ? value : null;

/** Anlægget i kort form: trin i ringen og det vigtigste at vide lige nu (forbindelse, advarsler, opdatering, i den rækkefølge). */
export function plantStatus(plant: Plant | null, online: boolean, updates: number, canDiagnose: boolean) {
  const level = online ? finite(plant?.effective_level) : null;
  const max = finite(plant?.max_level);
  const standby = online && plant?.standby_active === true;
  const alarms = online ? finite(plant?.diagnostics_alarm_count) ?? 0 : 0;
  const title = standby ? "Standby" : level === null ? "Anlægget" : max ? `Trin ${level} af ${max}` : `Trin ${level}`;
  const fill = level !== null && max ? Math.min(1, Math.max(0, level / max)) : 0;
  const centre = standby ? "0" : level === null ? "–" : String(level);
  if (!online) return { title, centre, fill, tone: "warn", text: "Venter på data", to: "/overview" };
  if (alarms > 0) return { title, centre, fill, tone: "bad", text: alarms === 1 ? "1 advarsel" : `${alarms} advarsler`, to: canDiagnose ? "/diagnostics" : "/overview" };
  if (updates > 0) return { title, centre, fill, tone: "info", text: "Opdatering klar", to: "/updates" };
  if (plant === null) return { title, centre, fill, tone: "ok", text: "Forbundet", to: "/overview" };
  return { title, centre, fill, tone: "ok", text: "Ingen advarsler", to: "/overview" };
}

/** Trin og advarsler hentes roligt (hvert 15. sekund), kun mens glasmenuen vises på en skærm i forgrunden. */
function usePlant(enabled: boolean): Plant | null {
  const [plant, setPlant] = useState<Plant | null>(null);
  const [fresh, report] = usePollHealth(2);
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    let running = false;
    const poll = async () => {
      if (running || document.visibilityState === "hidden") return;
      running = true;
      try {
        const next = await requestJson<Plant>("/api/controller/state?compact=1", { timeoutMs: 4000 });
        if (!cancelled) { setPlant(next); report(true); }
      } catch { if (!cancelled) report(false); }
      finally { running = false; }
    };
    const onVisible = () => void poll();
    void poll();
    const timer = window.setInterval(() => void poll(), 15000);
    document.addEventListener("visibilitychange", onVisible);
    return () => { cancelled = true; window.clearInterval(timer); document.removeEventListener("visibilitychange", onVisible); };
  }, [enabled, report]);
  return fresh ? plant : null;
}

function Ring({ fill, centre }: { fill: number; centre: string }) {
  const length = 2 * Math.PI * 19;
  return <span className="gl-ring" aria-hidden="true">
    <svg viewBox="0 0 44 44"><circle className="track" cx="22" cy="22" r="19"/>{fill > 0 && <circle className="value" cx="22" cy="22" r="19" strokeDasharray={`${length * fill} ${length}`} transform="rotate(-90 22 22)"/>}</svg>
    <b>{centre}</b>
  </span>;
}

/** Glasmenuen: en svævende sidemenu med samme punkter, rettigheder og mærker som de andre menuer. */
export function GlassSidebar(props: GlassSidebarProps) {
  const { topItems, groups, path, title, updates, collapsed, setCollapsed, online, unitLabel, version, logo, menu, setMenu, openSearch, user } = props;
  const narrow = useMedia(NARROW);
  const desktop = useMedia(DESKTOP);
  const [peek, setPeek] = useState(false);
  const rail = narrow ? !peek : collapsed;
  const [opened, setOpened] = useState(readOpen);
  const [tip, setTip] = useState<{ text: string; y: number } | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshed, setRefreshed] = useState("");
  const rootRef = useRef<HTMLElement>(null);
  const listRef = useRef<HTMLElement>(null);
  const shapeRef = useRef<HTMLSpanElement>(null);
  const placedPath = useRef<string | null>(null);
  const status = plantStatus(usePlant(desktop), online, updates, props.canDiagnose);

  const toggleRail = () => { setTip(null); if (narrow) setPeek(rail); else setCollapsed(!collapsed); };
  const toggleGroup = (label: string) => setOpened(current => {
    const next = current.includes(label) ? current.filter(item => item !== label) : [...current, label];
    try { localStorage.setItem(GROUPS_KEY, JSON.stringify(next)); } catch { /* privat tilstand: gælder kun nu */ }
    return next;
  });

  useEffect(() => { setPeek(false); setTip(null); }, [path, narrow]);
  useEffect(() => {
    if (!peek) return;
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") setPeek(false); };
    const onDown = (event: MouseEvent) => { if (!rootRef.current?.contains(event.target as Node)) setPeek(false); };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onDown);
    return () => { window.removeEventListener("keydown", onKey); window.removeEventListener("mousedown", onDown); };
  }, [peek]);

  /** Lægger den hvide form på det valgte punkt. Kun et sideskift animeres; alt andet (rul, grupper, bredde) følges uden forsinkelse. */
  const place = useCallback((animate: boolean) => {
    const list = listRef.current, shape = shapeRef.current;
    if (!list || !shape) return;
    const target = list.querySelector<HTMLElement>("[data-active]:not([data-hidden])");
    shape.hidden = !target;
    if (!target) return;
    const top = target.offsetTop, end = top + target.offsetHeight;
    const previous = parseFloat(shape.style.top);
    shape.dataset.move = !animate || !Number.isFinite(previous) ? "none" : top >= previous ? "down" : "up";
    shape.style.top = `${top}px`;
    shape.style.bottom = `${-end}px`;
  }, []);

  useLayoutEffect(() => {
    const moved = placedPath.current !== null && placedPath.current !== path;
    placedPath.current = path;
    if (!moved) { place(false); return; }
    place(true);
    const list = listRef.current;
    list?.querySelector("[data-active]:not([data-hidden])")?.scrollIntoView?.({ block: "nearest" });
  }, [path, rail, opened, place, topItems.length, groups.length]);

  useEffect(() => {
    const list = listRef.current;
    if (!list || typeof ResizeObserver === "undefined") return;
    let size = list.offsetHeight;
    const observer = new ResizeObserver(() => {
      if (list.offsetHeight === size) return;
      size = list.offsetHeight;
      place(false);
    });
    observer.observe(list);
    list.querySelector("[data-active]:not([data-hidden])")?.scrollIntoView?.({ block: "nearest" });
    return () => observer.disconnect();
  }, [place, desktop]);

  // Forstørrelse som i en dock: kun med mus, og kun i den smalle bjælke.
  const magnify = (event: PointerEvent<HTMLElement>) => {
    if (!rail || event.pointerType !== "mouse") return;
    for (const item of listRef.current?.querySelectorAll<HTMLElement>(".gl-item") ?? []) {
      const box = item.getBoundingClientRect();
      const distance = Math.abs(event.clientY - (box.top + box.bottom) / 2) / 46;
      const scale = distance > 2.4 ? 1 : 1 + .2 * Math.exp(-distance * distance);
      item.style.setProperty("--gl-m", scale.toFixed(3));
      if (item.hasAttribute("data-active")) shapeRef.current?.style.setProperty("--gl-m", scale.toFixed(3));
    }
  };
  const settle = () => {
    for (const item of listRef.current?.querySelectorAll<HTMLElement>(".gl-item") ?? []) item.style.removeProperty("--gl-m");
    shapeRef.current?.style.removeProperty("--gl-m");
  };
  useEffect(settle, [rail, path]);

  const showTip = (event: SyntheticEvent) => {
    const target = rail ? (event.target as Element).closest<HTMLElement>("[data-tip]") : null;
    const root = rootRef.current;
    if (!target || !root) { setTip(null); return; }
    const box = target.getBoundingClientRect();
    setTip({ text: target.dataset.tip ?? "", y: box.top + box.height / 2 - root.getBoundingClientRect().top });
  };
  const hideTip = () => setTip(null);

  const refresh = async () => {
    setRefreshing(true);
    setRefreshed("");
    const started = Date.now();
    try { setRefreshed(await runPullRefresh() === "kept" ? "Ugemte ændringer er bevaret" : "Data er hentet igen"); }
    finally { window.setTimeout(() => setRefreshing(false), Math.max(0, 600 - (Date.now() - started))); }
  };

  const link = ([to, label, icon]: NavItem, plain: boolean, hidden = false) => (
    <NavLink key={to} to={to} className="gl-item" data-plain={plain ? "" : undefined} data-active={path === to ? "" : undefined} data-hidden={hidden ? "" : undefined} data-tip={label}>
      <span className="gl-ico"><TablerIcon name={icon} size={19} stroke={1.7}/></span>
      <span className="gl-label">{label}</span>
      {to === "/updates" && updates > 0 && <span className="gl-badge">{updates}</span>}
    </NavLink>
  );

  return (
    <aside ref={rootRef} className="gl only-desktop" data-rail={rail ? "" : undefined} data-peek={peek && narrow ? "" : undefined} aria-label="Primær navigation"
      onMouseOver={showTip} onMouseLeave={hideTip} onFocus={showTip} onBlur={hideTip} onMouseDown={hideTip}>
      <div className="gl-glass" aria-hidden="true"/>
      <div className="gl-strip" aria-hidden={rail || undefined}>
        <button type="button" className="gl-quick" onClick={() => void refresh()} disabled={refreshing || rail} data-busy={refreshing ? "" : undefined}
          aria-label="Hent nye data" title="Hent nye data"><RefreshCw size={19} strokeWidth={2}/></button>
        <span className="gl-section" key={title} aria-hidden="true">{title}</span>
        <span className="gl-sr" role="status">{refreshed}</span>
      </div>
      <div className="gl-col">
        <div className="gl-brand">
          <NavLink to="/overview" className="gl-brand-link" aria-label="Dantherm Control, til Overblik" data-tip="Dantherm Control" title={rail ? undefined : `${unitLabel} · Dantherm Control ${version}`}>
            {logo}<span className="gl-label"><strong>Dantherm Control</strong><small>{version !== "—" ? version : unitLabel}</small></span>
          </NavLink>
          <button type="button" className="gl-round gl-toggle" onClick={toggleRail} aria-expanded={!rail} aria-label={rail ? "Fold menu ud" : "Fold menu sammen"} data-tip="Fold menu ud">
            {rail ? <ChevronRight size={18}/> : <ChevronLeft size={18}/>}
          </button>
        </div>
        <div className="gl-search" data-menu-root>
          <button type="button" onClick={openSearch} aria-label="Søg efter sider" aria-haspopup="listbox" aria-expanded={menu === "search"} data-tip="Søg (Ctrl K)">
            <span className="gl-ico"><TablerIcon name="search" size={18}/></span><span className="gl-label">Søg…</span><kbd>Ctrl K</kbd>
          </button>
        </div>
        <div className="gl-scroll" onScroll={hideTip} onPointerMove={magnify} onPointerLeave={settle}>
          <nav ref={listRef} className="gl-list sidebar-nav" aria-label="Sider">
            <div className="gl-anchor" aria-hidden="true"><span ref={shapeRef} className="gl-shape" data-move="none"><b/><i/></span></div>
            {topItems.map(item => link(item, false))}
            {groups.map(group => {
              const isClosed = !rail && !opened.includes(group.label);
              const holdsActive = isClosed && group.items.some(item => item[0] === path);
              return <div key={group.label} className="gl-group" data-closed={isClosed ? "" : undefined}>
                <button type="button" className="gl-head" aria-expanded={!isClosed} aria-hidden={rail || undefined} disabled={rail} data-active={holdsActive ? "" : undefined} onClick={() => toggleGroup(group.label)}>
                  <i className="gl-ico" aria-hidden="true"><TablerIcon name={group.items[0][2]} size={18} stroke={1.6}/></i><span>{group.label}</span>
                  {isClosed && updates > 0 && group.items.some(item => item[0] === "/updates") && <span className="gl-badge">{updates}</span>}
                  <ChevronDown size={15}/>
                </button>
                <div className="gl-fold"><div>{group.items.map(item => link(item, true, isClosed))}</div></div>
              </div>;
            })}
          </nav>
        </div>
        <div className="gl-bottom">
          <NavLink to={status.to} className="gl-status" data-tone={status.tone} data-tip={`${status.title} · ${status.text}`}>
            <Ring fill={status.fill} centre={status.centre}/>
            <span className="gl-label"><strong>{status.title}</strong><small><i/>{status.text}</small></span>
            <span className="gl-go" aria-hidden="true"><ChevronRight size={16}/></span>
          </NavLink>
          <div className="gl-user">
            {user && <span className="gl-menu" data-menu-root>
              <button type="button" className="gl-account" aria-label={`Konto: ${user.name}`} aria-haspopup="menu" aria-expanded={menu === "glass-user"} data-tip={user.name}
                onClick={() => setMenu(menu === "glass-user" ? null : "glass-user")}>
                <span className="gl-avatar">{user.initials}<i data-online={online ? "" : undefined}/></span>
                <span className="gl-label"><strong>{user.name}</strong><small>{user.role}</small></span>
              </button>
              {menu === "glass-user" && <div className="fd-drop gl-drop" role="menu">{props.userMenu}</div>}
            </span>}
            <span className="gl-menu gl-menu-look" data-menu-root>
              <button type="button" className="gl-round" aria-label="Udseende" aria-haspopup="menu" aria-expanded={menu === "glass-appearance"} data-tip="Udseende"
                onClick={() => setMenu(menu === "glass-appearance" ? null : "glass-appearance")}><TablerIcon name={props.appearanceIcon} size={18}/></button>
              {menu === "glass-appearance" && <div className="fd-drop gl-drop" role="menu">{props.appearance}</div>}
            </span>
          </div>
        </div>
      </div>
      {rail && tip && <span className="gl-tip" style={{ top: tip.y }} aria-hidden="true">{tip.text}</span>}
    </aside>
  );
}
