import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Cpu,
  Download,
  Filter,
  HeartPulse,
  KeyRound,
  Play,
  RefreshCw,
  RotateCcw,
  Thermometer,
  Wrench,
} from "lucide-react";
import { fetchJson, postJson } from "../api";
import { fmt, fmtInt, fmtTemp, num, str, type AuthState, type Dict } from "../types";
import { hardwareProfile } from "../hardware";
import { AccessHaPanel } from "../components/AccessHaPanel";
import { UpdatesPanel } from "../components/UpdatesPanel";

type SystemTab = "health" | "updates" | "access" | "pi";

function normalizeSystemTab(tab?: string): SystemTab {
  if (tab === "updates" || tab === "access" || tab === "pi") return tab;
  return "health";
}

interface WeeklyHealthReport {
  generated_at?: number;
  days?: number;
  data_basis?: {
    state?: string;
    ok?: boolean;
    text?: string;
  };
  total?: {
    samples?: number;
    supply_minutes?: number;
    error_sd?: number | null;
    in_band_percent?: number | null;
    level_changes_per_hour?: number | null;
    fan_changes?: number | null;
    gap_minutes?: number | null;
  };
  command_errors?: {
    alarms?: number;
    pending_now?: string[];
  };
  watchdog_restarts?: {
    count?: number;
  };
}

interface OneWireSensor {
  id: string;
  temperature: number | null;
  role?: string;
  name?: string;
}

const ONEWIRE_ROLE_LABELS: Record<string, string> = {
  t2: "T2 (før eftervarme)",
  after_coil: "Efter eftervarmeflade",
  attic: "Loftrum",
  extract_duct: "Udsugningskanal",
  intake: "Udeluft ind (før veksleren)",
  exhaust: "Afkast (efter veksleren)",
  water_flow: "Fremløb (vand)",
  water_return: "Retur (vand)",
  other: "Ekstra føler",
  none: "Ikke tildelt",
};

const HA_LINK_LABELS: Record<string, { label: string; color: string; bg: string }> = {
  online: { label: "Forbundet", color: "var(--accent-teal)", bg: "var(--accent-teal-soft)" },
  bad_token: { label: "Forkert API-nøgle", color: "var(--accent-red)", bg: "var(--accent-red-soft)" },
  offline: { label: "Ingen kontakt", color: "var(--accent-amber)", bg: "var(--accent-amber-soft)" },
  waiting: { label: "Afventer", color: "var(--text-secondary)", bg: "var(--bg-elevated)" },
  never: { label: "Ikke forbundet", color: "var(--text-secondary)", bg: "var(--bg-elevated)" },
};

const TABS: { id: SystemTab; label: string; icon: typeof HeartPulse }[] = [
  { id: "health", label: "Sundhed & Ugerapport", icon: HeartPulse },
  { id: "updates", label: "Opdateringer", icon: RefreshCw },
  { id: "access", label: "Home Assistant & API", icon: KeyRound },
  { id: "pi", label: "Pi, Services & Genstart", icon: Cpu },
];

function formatAgeSeconds(seconds: number | null): string {
  if (seconds === null) return "";
  if (seconds < 90) return `${Math.max(1, Math.round(seconds))} sek. siden`;
  const mins = Math.round(seconds / 60);
  if (mins < 90) return `${mins} min. siden`;
  const hours = Math.round(mins / 60);
  return hours < 48 ? `${hours} timer siden` : `${Math.round(hours / 24)} dage siden`;
}

function ProgressBar({
  percent,
  color,
}: {
  percent: number | null;
  color: string;
}) {
  const clamped = percent === null ? 0 : Math.max(0, Math.min(100, percent));
  return (
    <div
      style={{
        height: 9,
        width: "100%",
        borderRadius: 999,
        background: "var(--bg-inset)",
        border: "1px solid var(--border-subtle)",
        overflow: "hidden",
      }}
      role="progressbar"
      aria-valuenow={percent !== null ? Math.round(clamped) : undefined}
      aria-valuemin={0}
      aria-valuemax={100}
    >
      <div
        style={{
          height: "100%",
          width: `${clamped}%`,
          borderRadius: 999,
          background: color,
          transition: "width 0.35s ease",
        }}
      />
    </div>
  );
}

function StatusBadge({
  label,
  color,
  bg,
}: {
  label: string;
  color: string;
  bg: string;
}) {
  return (
    <span
      className="chip"
      style={{
        background: bg,
        color,
        borderColor: "transparent",
        fontWeight: 620,
      }}
    >
      {label}
    </span>
  );
}

export function SystemView({
  unit,
  controller,
  auth,
  csrf,
  tab,
  onSelectTab,
}: {
  unit: Dict;
  controller: Dict;
  auth: AuthState;
  csrf?: string | null;
  tab?: string;
  onSelectTab?: (nextTab: string) => void;
}) {
  const [activeTab, setActiveTab] = useState<SystemTab>(() => normalizeSystemTab(tab));

  useEffect(() => {
    setActiveTab(normalizeSystemTab(tab));
  }, [tab]);

  const selectTab = (next: SystemTab) => {
    setActiveTab(next);
    onSelectTab?.(next);
  };

  const [weekly, setWeekly] = useState<WeeklyHealthReport | null>(null);
  const [weeklyLoading, setWeeklyLoading] = useState(true);
  const [weeklyError, setWeeklyError] = useState("");

  const [testRunning, setTestRunning] = useState(false);
  const [testLines, setTestLines] = useState<{ label: string; ok: boolean; detail: string }[]>([]);

  const [restarting, setRestarting] = useState(false);
  const [actionNotice, setActionNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const loadWeekly = useCallback(async () => {
    setWeeklyLoading(true);
    setWeeklyError("");
    try {
      const data = await fetchJson<WeeklyHealthReport>("/api/health/weekly", 15000);
      setWeekly(data);
    } catch (err) {
      setWeeklyError(err instanceof Error ? err.message : "Kunne ikke hente 7-dages sundhedsrapport");
    } finally {
      setWeeklyLoading(false);
    }
  }, []);

  useEffect(() => {
    if (activeTab === "health") {
      void loadWeekly();
    }
  }, [activeTab, loadWeekly]);

  const runSelfTest = async () => {
    setTestRunning(true);
    const [stateRes, ctrlRes, authRes] = await Promise.allSettled([
      fetchJson<Dict>("/state.json", 5000),
      fetchJson<Dict>("/api/controller/state", 5000),
      fetchJson<Dict>("/api/auth/status", 5000),
    ]);

    const ctrlHealth = ctrlRes.status === "fulfilled" ? (ctrlRes.value.controller_health as Dict | undefined) : undefined;
    const rs485Ok = ctrlRes.status === "fulfilled" && ctrlRes.value.rs485_healthy === true;
    const gwOk = stateRes.status === "fulfilled" && stateRes.value.service_gateway_activestate === "active";
    const busOk = stateRes.status === "fulfilled" && stateRes.value.bus_traffic === true;

    setTestLines([
      {
        label: "WebUI & /state.json",
        ok: stateRes.status === "fulfilled",
        detail: stateRes.status === "fulfilled" ? "PASS" : "FEJL",
      },
      {
        label: "Controller runtime",
        ok: ctrlRes.status === "fulfilled" && ctrlHealth?.state === "healthy",
        detail:
          ctrlRes.status !== "fulfilled"
            ? "FEJL"
            : ctrlHealth?.state === "healthy"
              ? "PASS (healthy)"
              : `TJEK (${str(ctrlHealth?.state, "ukendt")})`,
      },
      {
        label: "Auth / session",
        ok: authRes.status === "fulfilled",
        detail: authRes.status === "fulfilled" ? "PASS" : "FEJL",
      },
      {
        label: "RS485-bus",
        ok: rs485Ok && busOk,
        detail: rs485Ok ? (busOk ? "PASS (aktiv trafik)" : "TJEK (ingen trafik)") : "TJEK",
      },
      {
        label: "Gateway systemd-service",
        ok: gwOk,
        detail: gwOk
          ? "PASS (active)"
          : `TJEK (${str(stateRes.status === "fulfilled" ? stateRes.value.service_gateway_activestate : unit.service_gateway_activestate, "ukendt")})`,
      },
    ]);
    setTestRunning(false);
  };

  const handleRestartGateway = async () => {
    if (!csrf) {
      setActionNotice({ ok: false, text: "Manglende sikkerhedstoken (CSRF) — genindlæs siden." });
      return;
    }
    const confirmed = window.confirm(
      "Genstart gateway-service? Anlæggets lokale sikkerhedslogik bevares, men WebUI er kortvarigt utilgængeligt i nogle sekunder.",
    );
    if (!confirmed) return;

    setRestarting(true);
    setActionNotice(null);
    try {
      await postJson("/api/admin/action", { action: "restart_service", target: "gateway" }, csrf);
      setActionNotice({ ok: true, text: "Genstart af gateway-service er sat i gang." });
    } catch (err) {
      setActionNotice({
        ok: false,
        text: err instanceof Error ? err.message : "Kunne ikke genstarte gateway-service.",
      });
    } finally {
      setRestarting(false);
    }
  };

  // Filter & recovery metrics
  const filterLearning = controller.filter_reference_learning === true;
  const filterSat = num(controller.filter_saturation_percent);
  const filterPowerDelta = num(controller.filter_power_change_percent);
  const filterRpmDelta = num(controller.filter_rpm_change_percent);
  const filterRefStatus = str(controller.filter_reference_status, "—");
  const filterTrend = str(controller.filter_trend_status);

  const filterLife = num(controller.filter_life_percent) ?? num(unit.filter_life_percent);
  const filterDays = num(controller.filter_days_remaining) ?? num(unit.filter_days_remaining);
  const filterHours = num(controller.filter_hours_since_change) ?? num(unit.filter_hours_since_change);

  const rec7d = num(controller.recovery_median_7d);
  const rec30d = num(controller.recovery_median_30d);
  const recDrop = num(controller.recovery_trend_drop_pct);
  const recStatus = str(controller.recovery_trend_status, "collecting");

  const recBadge = (() => {
    if (recStatus === "normal") return { label: "Stabil", color: "var(--accent-teal)", bg: "var(--accent-teal-soft)" };
    if (recStatus === "watch") return { label: "Hold øje", color: "var(--accent-amber)", bg: "var(--accent-amber-soft)" };
    if (recStatus === "degraded") return { label: "Faldende", color: "var(--accent-red)", bg: "var(--accent-red-soft)" };
    return { label: "Samler data", color: "var(--text-secondary)", bg: "var(--bg-elevated)" };
  })();

  const satBarColor =
    filterTrend === "clogged"
      ? "var(--accent-red)"
      : filterTrend === "filling"
        ? "var(--accent-amber)"
        : "var(--accent-teal)";

  const lifeBarColor =
    filterLife === null
      ? "var(--text-muted)"
      : filterLife <= 15
        ? "var(--accent-red)"
        : filterLife <= 35
          ? "var(--accent-amber)"
          : "var(--accent-blue)";

  // Connections, 1-Wire & Raspberry Pi
  const rs485Ok = controller.rs485_healthy === true;
  const activeMaster = str(controller.active_master, "—");
  const haState = str(controller.ha_link_state ?? unit.ha_link_state, "unknown");
  const haAge = num(controller.ha_link_age_seconds ?? unit.ha_link_age_seconds);
  const haBadge = HA_LINK_LABELS[haState] ?? { label: haState === "unknown" ? "Ukendt" : haState, color: "var(--text-secondary)", bg: "var(--bg-elevated)" };

  const hw = hardwareProfile(controller);
  const onewireSensors = (Array.isArray(controller.onewire_sensors) ? controller.onewire_sensors : []) as OneWireSensor[];
  const piTemp = num(unit.pi_cpu_temperature ?? controller.pi_cpu_temperature ?? unit.system_cpu_temperature);
  const piMem = num(unit.pi_memory_used_percent ?? controller.pi_memory_used_percent ?? unit.system_memory_used_percent);
  const piDisk = num(unit.pi_disk_used_percent ?? controller.pi_disk_used_percent ?? unit.system_root_used_percent);
  const piUndervoltage = unit.pi_undervoltage_now ?? controller.pi_undervoltage_now;
  const softwareVersion = str(unit.version ?? controller.version ?? unit.system_hch5_version, "—");

  const totalReport = weekly?.total;

  return (
    <section style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      <nav className="subtab-bar" role="tablist" aria-label="System og adgang">
        {TABS.map(item => {
          const Icon = item.icon;
          const isActive = activeTab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={isActive}
              className={`subtab-btn${isActive ? " active" : ""}`}
              onClick={() => selectTab(item.id)}
            >
              <Icon size={15} />
              <span>{item.label}</span>
            </button>
          );
        })}
      </nav>

      {activeTab === "health" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
          {/* 1. Filter- og Varmegenvindings-tendensvagt */}
          <article className="s-card">
            <div className="s-card-head">
              <div style={{ display: "flex", alignItems: "flex-start", gap: 11 }}>
                <div
                  style={{
                    width: 34,
                    height: 34,
                    borderRadius: 10,
                    display: "grid",
                    placeItems: "center",
                    background: "var(--accent-teal-soft)",
                    color: "var(--accent-teal)",
                    flexShrink: 0,
                  }}
                  aria-hidden="true"
                >
                  <Filter size={18} />
                </div>
                <div>
                  <h2>Filter- og Varmegenvindings-tendensvagt</h2>
                  <p>Kontinuerlig overvågning af filtermodstand, timer siden skift og vekslerens effektivitet</p>
                </div>
              </div>
              <StatusBadge label={`Veksler: ${recBadge.label}`} color={recBadge.color} bg={recBadge.bg} />
            </div>

            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))",
                gap: 16,
              }}
            >
              {/* Filtermætning */}
              <div
                style={{
                  padding: "14px 16px",
                  borderRadius: 14,
                  background: "var(--bg-inset)",
                  border: "1px solid var(--border-subtle)",
                  display: "flex",
                  flexDirection: "column",
                  gap: 10,
                }}
              >
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                  <span style={{ fontSize: "0.84rem", fontWeight: 600 }}>Filtermætning (belastning)</span>
                  <strong className="tabular" style={{ fontSize: "1.05rem" }}>
                    {filterLearning
                      ? "Lærer rene filtre (72 t)"
                      : filterSat !== null
                        ? fmt(filterSat, 0, "%")
                        : "Afventer stabil drift"}
                  </strong>
                </div>
                <ProgressBar percent={filterLearning ? 0 : filterSat} color={satBarColor} />
                <div className="kv-list" style={{ marginTop: 2 }}>
                  <div className="kv-row" style={{ padding: "5px 0", fontSize: "0.79rem" }}>
                    <span>Strømafvigelse</span>
                    <strong>
                      {filterPowerDelta === null ? "—" : `${filterPowerDelta > 0 ? "+" : ""}${fmt(filterPowerDelta, 1, "%")}`}
                    </strong>
                  </div>
                  <div className="kv-row" style={{ padding: "5px 0", fontSize: "0.79rem" }}>
                    <span>Omdrejningsafvigelse</span>
                    <strong>
                      {filterRpmDelta === null ? "—" : `${filterRpmDelta > 0 ? "+" : ""}${fmt(filterRpmDelta, 1, "%")}`}
                    </strong>
                  </div>
                  <div className="kv-row" style={{ padding: "5px 0", fontSize: "0.79rem" }}>
                    <span>Referencestatus</span>
                    <strong>{filterRefStatus}</strong>
                  </div>
                </div>
              </div>

              {/* Filter levetid */}
              <div
                style={{
                  padding: "14px 16px",
                  borderRadius: 14,
                  background: "var(--bg-inset)",
                  border: "1px solid var(--border-subtle)",
                  display: "flex",
                  flexDirection: "column",
                  gap: 10,
                }}
              >
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                  <span style={{ fontSize: "0.84rem", fontWeight: 600 }}>Filter levetid (anlæggets tæller)</span>
                  <strong className="tabular" style={{ fontSize: "1.05rem" }}>
                    {filterLife !== null ? fmt(filterLife, 0, "%") : "—"}
                  </strong>
                </div>
                <ProgressBar percent={filterLife} color={lifeBarColor} />
                <div className="kv-list" style={{ marginTop: 2 }}>
                  <div className="kv-row" style={{ padding: "5px 0", fontSize: "0.79rem" }}>
                    <span>Resterende levetid</span>
                    <strong>{filterDays !== null ? fmtInt(filterDays, "dage") : "—"}</strong>
                  </div>
                  <div className="kv-row" style={{ padding: "5px 0", fontSize: "0.79rem" }}>
                    <span>Driftstid siden skift</span>
                    <strong>{filterHours !== null ? fmtInt(filterHours, "timer") : "—"}</strong>
                  </div>
                  <div className="kv-row" style={{ padding: "5px 0", fontSize: "0.79rem" }}>
                    <span>Filteralarm</span>
                    <strong style={{ color: controller.filter_alarm === true || unit.filter_alarm === true ? "var(--accent-red)" : "var(--accent-teal)" }}>
                      {controller.filter_alarm === true || unit.filter_alarm === true ? "Aktiv — skift filter" : "OK"}
                    </strong>
                  </div>
                </div>
              </div>

              {/* Varmegenvindings-tendens */}
              <div
                style={{
                  padding: "14px 16px",
                  borderRadius: 14,
                  background: "var(--bg-inset)",
                  border: "1px solid var(--border-subtle)",
                  display: "flex",
                  flexDirection: "column",
                  gap: 10,
                }}
              >
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                  <span style={{ fontSize: "0.84rem", fontWeight: 600 }}>Varmegenvindings-tendens</span>
                  <StatusBadge label={recBadge.label} color={recBadge.color} bg={recBadge.bg} />
                </div>
                <div style={{ display: "flex", alignItems: "baseline", gap: 14, marginTop: 2 }}>
                  <div>
                    <div style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>7-dages median</div>
                    <div className="tabular" style={{ fontSize: "1.35rem", fontWeight: 700 }}>
                      {fmt(rec7d, 1, "%")}
                    </div>
                  </div>
                  <div style={{ color: "var(--text-muted)", fontSize: "0.85rem" }}>vs.</div>
                  <div>
                    <div style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>30-dages reference</div>
                    <div className="tabular" style={{ fontSize: "1.15rem", fontWeight: 620, color: "var(--text-secondary)" }}>
                      {fmt(rec30d, 1, "%")}
                    </div>
                  </div>
                </div>
                <div className="kv-list" style={{ marginTop: "auto" }}>
                  <div className="kv-row" style={{ padding: "5px 0", fontSize: "0.79rem" }}>
                    <span>Ændring / fald</span>
                    <strong
                      style={{
                        color: recDrop !== null && recDrop >= 4 ? "var(--accent-amber)" : "var(--text-primary)",
                      }}
                    >
                      {recDrop !== null ? `${fmt(recDrop, 1)} %-pt` : "—"}
                    </strong>
                  </div>
                  <div className="kv-row" style={{ padding: "5px 0", fontSize: "0.79rem" }}>
                    <span>Registrerede kolde døgn</span>
                    <strong>{fmtInt(controller.recovery_days_recorded)}</strong>
                  </div>
                </div>
              </div>
            </div>
          </article>

          {/* 2. 7-dages Sundhedsrapport */}
          <article className="s-card">
            <div className="s-card-head">
              <div style={{ display: "flex", alignItems: "flex-start", gap: 11 }}>
                <div
                  style={{
                    width: 34,
                    height: 34,
                    borderRadius: 10,
                    display: "grid",
                    placeItems: "center",
                    background: "var(--accent-blue-soft)",
                    color: "var(--accent-blue)",
                    flexShrink: 0,
                  }}
                  aria-hidden="true"
                >
                  <HeartPulse size={18} />
                </div>
                <div>
                  <h2>7-dages Sundhedsrapport</h2>
                  <p>
                    {hw.afterheat
                      ? "Temperaturpræcision, reguleringsskift og driftshændelser den seneste uge"
                      : "Blæserskift og driftshændelser den seneste uge"}
                  </p>
                </div>
              </div>
              <button
                type="button"
                className="btn-secondary"
                style={{ padding: "6px 10px", fontSize: "0.78rem" }}
                disabled={weeklyLoading}
                onClick={() => void loadWeekly()}
              >
                <RefreshCw size={13} /> {weeklyLoading ? "Henter…" : "Opdatér"}
              </button>
            </div>

            {weeklyError ? (
              <div style={{ fontSize: "0.84rem", color: "var(--accent-red)" }}>{weeklyError}</div>
            ) : weeklyLoading && !weekly ? (
              <div style={{ fontSize: "0.84rem", color: "var(--text-secondary)" }}>Henter sundhedsrapport…</div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                {weekly?.data_basis && weekly.data_basis.ok === false && (
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: 8,
                      padding: "9px 12px",
                      borderRadius: 10,
                      background: "var(--accent-amber-soft)",
                      color: "var(--accent-amber)",
                      fontSize: "0.8rem",
                      fontWeight: 560,
                    }}
                  >
                    <AlertTriangle size={15} />
                    <span>{str(weekly.data_basis.text, "Begrænset datagrundlag")}</span>
                  </div>
                )}

                <div className="kv-list">
                  {hw.afterheat && (
                  <>
                  <div className="kv-row">
                    <span>Spredning (standardafvigelse)</span>
                    <strong>{fmt(totalReport?.error_sd, 2, "K")}</strong>
                  </div>
                  <div className="kv-row">
                    <span>Tid inden for ±0,5 °C</span>
                    <strong>{fmt(totalReport?.in_band_percent, 0, "%")}</strong>
                  </div>
                  <div className="kv-row">
                    <span>Eftervarme skift pr. time</span>
                    <strong>{fmt(totalReport?.level_changes_per_hour, 1)}</strong>
                  </div>
                  </>
                  )}
                  <div className="kv-row">
                    <span>Blæser skift i alt</span>
                    <strong>{fmtInt(totalReport?.fan_changes)}</strong>
                  </div>
                  <div className="kv-row">
                    <span>Vagthund-genstarter</span>
                    <strong
                      style={{
                        color: (weekly?.watchdog_restarts?.count ?? 0) > 0 ? "var(--accent-amber)" : "var(--accent-teal)",
                      }}
                    >
                      {fmtInt(weekly?.watchdog_restarts?.count ?? 0)}
                    </strong>
                  </div>
                  <div className="kv-row">
                    <span>Kommandofejl (alarmer)</span>
                    <strong
                      style={{
                        color: (weekly?.command_errors?.alarms ?? 0) > 0 ? "var(--accent-red)" : "var(--accent-teal)",
                      }}
                    >
                      {fmtInt(weekly?.command_errors?.alarms ?? 0)}
                      {(weekly?.command_errors?.pending_now?.length ?? 0) > 0 &&
                        ` (${weekly?.command_errors?.pending_now?.length} afventer nu)`}
                    </strong>
                  </div>
                </div>
              </div>
            )}
          </article>
        </div>
      )}

      {activeTab === "updates" && <UpdatesPanel csrf={csrf} />}

      {activeTab === "access" && (
        <AccessHaPanel controller={controller} auth={auth} csrf={csrf} />
      )}

      {activeTab === "pi" && (
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(360px, 1fr))",
            gap: 18,
            alignItems: "start",
          }}
        >
          {/* Forbindelser, 1-Wire & Raspberry Pi */}
          <article className="s-card">
            <div className="s-card-head">
              <div style={{ display: "flex", alignItems: "flex-start", gap: 11 }}>
                <div
                  style={{
                    width: 34,
                    height: 34,
                    borderRadius: 10,
                    display: "grid",
                    placeItems: "center",
                    background: "var(--accent-purple-soft)",
                    color: "var(--accent-purple)",
                    flexShrink: 0,
                  }}
                  aria-hidden="true"
                >
                  <Cpu size={18} />
                </div>
                <div>
                  <h2>Forbindelser, 1-Wire & Raspberry Pi</h2>
                  <p>Busstatus, DS18B20-følere og Pi-hardware</p>
                </div>
              </div>
              <span className="chip">
                v<strong>{softwareVersion}</strong>
              </span>
            </div>

            <div className="kv-list">
              <div className="kv-row">
                <span>RS485-forbindelse</span>
                <strong style={{ color: rs485Ok ? "var(--accent-teal)" : "var(--accent-amber)" }}>
                  {rs485Ok ? "Sund og aktiv" : "Afventer / tjek kabel"}
                </strong>
              </div>
              <div className="kv-row">
                <span>Aktiv busmaster</span>
                <strong>{activeMaster === "pi" ? "Raspberry Pi" : activeMaster === "hcp4" ? "HCP4-panel" : activeMaster}</strong>
              </div>
              <div className="kv-row">
                <span>Home Assistant-forbindelse</span>
                <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
                  {haAge !== null && (
                    <span style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>{formatAgeSeconds(haAge)}</span>
                  )}
                  <StatusBadge label={haBadge.label} color={haBadge.color} bg={haBadge.bg} />
                </span>
              </div>
              <div className="kv-row">
                <span>Pi CPU-temperatur</span>
                <strong style={{ color: piTemp !== null && piTemp >= 75 ? "var(--accent-amber)" : "var(--text-primary)" }}>
                  {fmtTemp(piTemp)}
                </strong>
              </div>
              <div className="kv-row">
                <span>Pi hukommelse / disk</span>
                <strong>
                  {fmt(piMem, 0, "%")} RAM · {fmt(piDisk, 0, "%")} disk
                </strong>
              </div>
              <div className="kv-row">
                <span>Strømforsyning (underspænding)</span>
                <strong style={{ color: piUndervoltage === true ? "var(--accent-red)" : "var(--accent-teal)" }}>
                  {piUndervoltage === true ? "Advarsel: underspænding!" : piUndervoltage === false ? "OK (stabil spænding)" : "—"}
                </strong>
              </div>
            </div>

            <div style={{ marginTop: 14 }}>
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 6,
                  fontSize: "0.78rem",
                  fontWeight: 620,
                  color: "var(--text-secondary)",
                  marginBottom: 8,
                }}
              >
                <Thermometer size={14} /> 1-Wire DS18B20 følere
              </div>

              {onewireSensors.length === 0 ? (
                <div
                  style={{
                    fontSize: "0.8rem",
                    color: "var(--text-muted)",
                    padding: "9px 12px",
                    borderRadius: 10,
                    background: "var(--bg-inset)",
                    border: "1px solid var(--border-subtle)",
                  }}
                >
                  Ingen 1-Wire-følere rapporteret i øjeblikket.
                </div>
              ) : (
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "repeat(auto-fill, minmax(185px, 1fr))",
                    gap: 8,
                  }}
                >
                  {onewireSensors.map(sensor => {
                    const roleText = sensor.role ? (ONEWIRE_ROLE_LABELS[sensor.role] ?? sensor.role) : "Føler";
                    const displayName = sensor.name?.trim() || roleText;
                    const suggested = hw.afterheat && sensor.id === str(controller.onewire_after_coil_suggestion);
                    return (
                      <div
                        key={sensor.id}
                        style={{
                          padding: "9px 11px",
                          borderRadius: 11,
                          background: "var(--bg-inset)",
                          border: "1px solid var(--border-subtle)",
                          display: "flex",
                          flexDirection: "column",
                          gap: 2,
                        }}
                      >
                        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6 }}>
                          <span style={{ fontSize: "0.78rem", color: "var(--text-secondary)", fontWeight: 560 }}>
                            {displayName}
                          </span>
                          <strong className="tabular" style={{ fontSize: "0.9rem" }}>
                            {fmtTemp(sensor.temperature)}
                          </strong>
                        </div>
                        <div style={{ fontSize: "0.69rem", color: "var(--text-muted)", fontFamily: "var(--font-mono)" }}>
                          {sensor.id}
                        </div>
                        {suggested && (
                          <div style={{ fontSize: "0.69rem", color: "var(--accent-amber)" }}>
                            Ligner luften efter eftervarmefladen. Vælg den under Controller &amp; Hardware → Ventilstyring med Shelly.
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </article>

          {/* Værktøjer, Genstart & Klassisk v2 */}
          <article className="s-card">
            <div className="s-card-head">
              <div style={{ display: "flex", alignItems: "flex-start", gap: 11 }}>
                <div
                  style={{
                    width: 34,
                    height: 34,
                    borderRadius: 10,
                    display: "grid",
                    placeItems: "center",
                    background: "var(--accent-amber-soft)",
                    color: "var(--accent-amber)",
                    flexShrink: 0,
                  }}
                  aria-hidden="true"
                >
                  <Wrench size={18} />
                </div>
                <div>
                  <h2>Værktøjer & Klassisk v2</h2>
                  <p>Sikker selvkontrol, fejlsøgningsrapport og servicehandlinger</p>
                </div>
              </div>
            </div>

            <div style={{ display: "flex", flexWrap: "wrap", gap: 10 }}>
              <button
                type="button"
                className="btn-primary"
                disabled={testRunning}
                onClick={() => void runSelfTest()}
              >
                <Play size={14} /> {testRunning ? "Tester…" : "Kør sikker systemtest"}
              </button>

              <a className="btn-secondary" href="/api/diagnostics/report">
                <Download size={14} /> Hent diagnosefil
              </a>

              <button
                type="button"
                className="btn-secondary"
                disabled={restarting || !csrf}
                onClick={() => void handleRestartGateway()}
                style={{
                  borderColor: "var(--accent-red)",
                  color: "var(--accent-red)",
                }}
              >
                <RotateCcw size={14} /> {restarting ? "Genstarter…" : "Genstart gateway-service"}
              </button>
            </div>

            {actionNotice && (
              <div
                role="status"
                style={{
                  marginTop: 12,
                  padding: "9px 12px",
                  borderRadius: 10,
                  fontSize: "0.82rem",
                  fontWeight: 580,
                  background: actionNotice.ok ? "var(--accent-teal-soft)" : "var(--accent-red-soft)",
                  color: actionNotice.ok ? "var(--accent-teal)" : "var(--accent-red)",
                }}
              >
                {actionNotice.text}
              </div>
            )}

            {testLines.length > 0 && (
              <div
                style={{
                  marginTop: 14,
                  padding: "10px 14px",
                  borderRadius: 12,
                  background: "var(--bg-inset)",
                  border: "1px solid var(--border-subtle)",
                }}
              >
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: 6,
                    fontSize: "0.76rem",
                    color: "var(--text-muted)",
                    marginBottom: 6,
                  }}
                >
                  <Activity size={13} /> Resultat af skrivebeskyttet systemtest
                </div>
                <div className="kv-list">
                  {testLines.map(line => (
                    <div key={line.label} className="kv-row" style={{ padding: "5px 0", fontSize: "0.81rem" }}>
                      <span>{line.label}</span>
                      <strong style={{ color: line.ok ? "var(--accent-teal)" : "var(--accent-amber)" }}>
                        {line.detail}
                      </strong>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </article>
        </div>
      )}
    </section>
  );
}
