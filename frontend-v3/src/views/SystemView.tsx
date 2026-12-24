import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Cpu, Filter, HeartPulse, RefreshCw, Thermometer } from "lucide-react";
import { fetchJson } from "../api";
import { fmt, fmtInt, fmtTemp, num, str, type Dict } from "../types";
import { hardwareProfile } from "../hardware";
import type { NavTab } from "../nav";
import { CardHeader } from "../components/FeatureCard";
import { SubTabBar } from "../components/SubTabBar";
import { SystemToolsCard } from "../components/SystemToolsCard";
import { UpdatesPanel } from "../components/UpdatesPanel";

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

/** System: sundhed, opdateringer og værktøjer. */
export function SystemView({
  unit,
  controller,
  csrf,
  tabs,
  tab,
  onSelectTab,
}: {
  unit: Dict;
  controller: Dict;
  csrf?: string | null;
  tabs: readonly NavTab[];
  tab?: string;
  onSelectTab: (tab: string) => void;
}) {
  const activeTab = tab;

  const [weekly, setWeekly] = useState<WeeklyHealthReport | null>(null);
  const [weeklyLoading, setWeeklyLoading] = useState(true);
  const [weeklyError, setWeeklyError] = useState("");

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
      <SubTabBar tabs={tabs} active={activeTab} onSelect={onSelectTab} label="System" />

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
                        : controller.filter_saturation_source === "power_later_ref" ? "Ukendt · sen reference" : "Afventer stabil drift"}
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

          {/* Forbindelser, 1-Wire & Raspberry Pi */}
          <article className="s-card">
            <CardHeader
              icon={<Cpu size={18} />}
              tone="purple"
              title="Forbindelser, 1-Wire & Raspberry Pi"
              description="Busstatus, DS18B20-følere og Pi-hardware"
              side={
                <span className="chip">
                  v<strong>{softwareVersion}</strong>
                </span>
              }
            />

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
                            Ligner luften efter eftervarmefladen. Vælg den under Opsætning › Eftervarme &amp; ventil › Ventilstyring med Shelly.
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </article>
        </div>
      )}

      {activeTab === "updates" && <UpdatesPanel csrf={csrf} />}

      {activeTab === "tools" && <SystemToolsCard unit={unit} controller={controller} csrf={csrf} />}
    </section>
  );
}
