import { useState, type ComponentType, type ReactNode } from "react";
import { Gauge, Snowflake, Thermometer, Wind } from "lucide-react";
import { postJson } from "../api";
import {
  afterCoilCandidates,
  airSourceInfo,
  airSourceLine,
  coilInfo,
  fmt,
  fmtTemp,
  fmtValve,
  num,
  crackTestInfo,
  extractDuctInfo,
  fmtSignedK,
  ONEWIRE_ROLE_OPTIONS,
  waterUsedText,
  str,
  valveInfo,
  valveSubline,
  withAfterCoilRole,
  withOneWireRole,
  type Dict,
} from "../types";
import { ValveGauge } from "./ValveGauge";
import { BalanceCalibrationCard } from "./BalanceCalibrationCard";
import {
  ControllerFormPage,
  NumberField,
  SectionCard,
  formStepCount,
  useControllerConfigForm,
  type ControllerForm,
} from "./ControllerFormHelpers";
import { FeatureCard, StatusChip } from "./FeatureCard";
import { StepsView } from "./FanCommissioningGuide";
import { sameSteps, sixFromCommissioning, storedSix } from "../fanCommissioning";
import { hardwareProfile, type HardwareProfile } from "../hardware";

// Kortene under Opsætning. Hver fane viser sine kort med én fælles kladde og
// én gem-bjælke, der kun sender de ændrede felter (POST /api/controller/config).

/** Tryk med fortegn, fx "+2,9 Pa" eller "−0,04 Pa" (inde minus ude: plus = overtryk). */
function fmtSignedPa(v: unknown, digits?: number): string {
  const n = num(v);
  if (n === null) return "—";
  const d = digits ?? (Math.abs(n) < 1 ? 2 : 1);
  const text = Math.abs(n).toLocaleString("da-DK", { minimumFractionDigits: d, maximumFractionDigits: d });
  return `${n > 0 ? "+" : n < 0 ? "−" : ""}${text} Pa`;
}

function pressureWord(v: unknown): string {
  const n = num(v);
  if (n === null) return "";
  if (n > 0.2) return "overtryk";
  if (n < -0.2) return "undertryk";
  if (n < -0.02) return "svagt undertryk";
  if (n > 0.02) return "svagt overtryk";
  return "i balance";
}

const ALGORITHMS: { key: string; label: string; help: string }[] = [
  { key: "mpc", label: "Forudseende (MPC)", help: "Beregner 12 minutter frem og vælger det trin, der holder luften tættest på målet uden kuldefald." },
  { key: "mpc_simple", label: "Forudseende enkel", help: "Beregner 6 minutter frem med én enkel model; foretrækker hellere lidt varmere end for kold luft." },
  { key: "standard", label: "Standard (Pi-pilot)", help: "Holder indblæsningen i komfortbåndet og veksler mellem to trin, når intet trin rammer præcist." },
  { key: "pid", label: "Klassisk regulator (PID)", help: "Justerer ud fra afvigelse, varighed og ændringshastighed." },
  { key: "tpi", label: "Tidsdeling (TPI)", help: "Deler tiden mellem de to nærmeste trin i faste 6-minutters runder." },
  { key: "heat_power", label: "Varmeeffekt", help: "Vælger trin ud fra hvert trins aktuelle varmeeffekt og finjusterer løbende." },
];

interface HardwareCardProps {
  form: ControllerForm;
  controller: Dict;
  csrf?: string | null;
  onUpdated: (next?: Dict) => void;
  hw: HardwareProfile;
}

/** Ventilen i kladden: hvem der driver den, og pulsperioden der vises. */
function draftValve(form: ControllerForm, controller: Dict) {
  return valveInfo(controller, { afterheat_valve_pulse_period_s: form.numVal("afterheat_valve_pulse_period_s", 120) });
}

/** 1. Eftervarmens regulator. */
function RegulatorCard({ form, controller }: HardwareCardProps) {
  const { numInputVal, strVal, setField, setNumberField } = form;
  const piMode = strVal("afterheat_control_mode", "native") === "pi";
  const valveDrives = draftValve(form, controller).controller !== "hac1";
  return (
    <SectionCard
      title="Eftervarmens regulator"
      subtitle="Valg mellem Pi-styring af HAC1-ventilen eller anlæggets egen regulering"
      icon={<Gauge size={18} />}
      badge={
        <span className="chip">
          Aktiv: <strong>{piMode ? "Pi-styring" : "HAC1 selv"}</strong>
        </span>
      }
    >
      <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        {valveDrives && (
          <div style={{ fontSize: "0.8rem", color: "var(--text-secondary)" }}>
            Bruges ikke, mens Shelly'en styrer.
          </div>
        )}
        <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
          <span style={{ fontSize: "0.82rem", color: "var(--text-secondary)", fontWeight: 580 }}>
            Reguleringstilstand:
          </span>
          <div className="theme-seg" role="radiogroup" aria-label="Reguleringstilstand" style={{ gridTemplateColumns: "repeat(2, 1fr)", minWidth: 260 }}>
            <button
              type="button"
              role="radio"
              aria-checked={piMode}
              className={piMode ? "active" : ""}
              onClick={() => setField("afterheat_control_mode", "pi")}
            >
              Pi-styring (PI/MPC)
            </button>
            <button
              type="button"
              role="radio"
              aria-checked={!piMode}
              className={!piMode ? "active" : ""}
              onClick={() => setField("afterheat_control_mode", "native")}
            >
              HAC1 styrer selv
            </button>
          </div>
        </div>

        <div className="form-grid">
          <div className="field">
            <label htmlFor="tech-alg">Reguleringsalgoritme</label>
            <select
              id="tech-alg"
              disabled={!piMode}
              value={strVal("afterheat_algorithm", "mpc")}
              onChange={e => setField("afterheat_algorithm", e.target.value)}
            >
              {ALGORITHMS.map(a => (
                <option key={a.key} value={a.key}>
                  {a.label}
                </option>
              ))}
            </select>
            <small>
              {ALGORITHMS.find(a => a.key === strVal("afterheat_algorithm", "mpc"))?.help}
            </small>
          </div>

          <div className="field">
            <label htmlFor="tech-pi-band">Komfortbånd (± K)</label>
            <input
              id="tech-pi-band"
              type="number"
              min={0.1}
              max={1.5}
              step={0.1}
              disabled={!piMode}
              value={numInputVal("afterheat_pi_band", 0.5)}
              onChange={e => setNumberField("afterheat_pi_band", e.target.value)}
            />
            <small>Tolerancebånd før ventiltrinnet skiftes.</small>
          </div>

          <div className="field">
            <label htmlFor="tech-pi-dwell">Mindste tid pr. trin (ticks / min)</label>
            <input
              id="tech-pi-dwell"
              type="number"
              min={1}
              max={10}
              step={1}
              disabled={!piMode}
              value={numInputVal("afterheat_pi_min_dwell_ticks", 3)}
              onChange={e => setNumberField("afterheat_pi_min_dwell_ticks", e.target.value)}
            />
            <small>Antal 1-minutters ticks før nyt trinskift.</small>
          </div>

          <div className="field">
            <label htmlFor="tech-soft-floor">Blød bundgrænse under mål (K)</label>
            <input
              id="tech-soft-floor"
              type="number"
              min={0.2}
              max={1.5}
              step={0.1}
              disabled={!piMode}
              value={numInputVal("afterheat_soft_floor_k", 0.6)}
              onChange={e => setNumberField("afterheat_soft_floor_k", e.target.value)}
            />
            <small>Hvor langt indblæsningen kortvarigt må dykke.</small>
          </div>

          <div className="field">
            <label htmlFor="tech-hard-floor">Fast bundgrænse under mål (K)</label>
            <input
              id="tech-hard-floor"
              type="number"
              min={0.4}
              max={2.5}
              step={0.1}
              disabled={!piMode}
              value={numInputVal("afterheat_hard_floor_k", 1.0)}
              onChange={e => setNumberField("afterheat_hard_floor_k", e.target.value)}
            />
            <small>Absolut undergrænse, hvor der altid skrues op.</small>
          </div>
        </div>
      </div>
    </SectionCard>
  );
}

/** 2. Ventilstyring med Shelly. */
function ShellyValveCard({ form, controller, csrf, onUpdated }: HardwareCardProps) {
  const { val, boolVal, numInputVal, strVal, setField, setNumberField } = form;
  const shellyOn = strVal("afterheat_actuator", "hac1") === "shelly";
  const valve = draftValve(form, controller);
  const valveDrives = valve.controller !== "hac1";
  const crack = crackTestInfo(controller);
  const [crackBusy, setCrackBusy] = useState(false);
  const [crackError, setCrackError] = useState("");
  const sendCrackTest = async (action: "start" | "stop") => {
    setCrackBusy(true);
    setCrackError("");
    try {
      const res = await postJson<Dict>("/api/controller/config", { afterheat_valve_crack_test: action }, csrf);
      onUpdated(res);
    } catch (err) {
      setCrackError(err instanceof Error ? err.message : "Kunne ikke sende besked til ventilen");
    } finally {
      setCrackBusy(false);
    }
  };
  const shellyChannel = str(controller.afterheat_shelly_channel);
  const handbackAt = num(controller.afterheat_valve_handback_at);
  const handbackWhat = str(controller.afterheat_valve_handback_reason);
  const handbackText = handbackWhat
    ? `${handbackWhat}${handbackAt !== null ? ` (${new Date(handbackAt * 1000).toLocaleString("da-DK", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })})` : ""}`
    : "Aldrig";

  // Luft efter fladen: HAC1's føler eller egen 1-wire-føler (1.14.0-beta.13).
  const air = airSourceInfo(controller);
  const airOwnChosen = strVal("afterheat_air_source", "hac1") === "onewire";
  const draftRoles = val("onewire_roles");
  const draftAfterId = (() => {
    if (draftRoles && typeof draftRoles === "object") {
      for (const [id, entry] of Object.entries(draftRoles as Record<string, unknown>)) {
        if (entry && typeof entry === "object" && (entry as Dict).role === "after_coil") return id;
      }
    }
    return air.assignedId ?? "";
  })();
  const afterCandidates = afterCoilCandidates(air);
  const chooseAfterSensor = (id: string) => setField("onewire_roles", withAfterCoilRole(draftRoles, id));

  return (
    <SectionCard
      title="Ventilstyring med Shelly"
      subtitle="Lader Pi'en styre eftervarmeventilen helt præcist. Fejler noget, tager HAC1 over igen"
      icon={<Gauge size={18} />}
      badge={
        <span className={valve.takeover ? "chip amber" : "chip"}>
          Styres af: <strong>{valve.takeover ? "HAC1 har overtaget" : valve.known ? valve.driver : shellyOn ? "Pi via Shelly" : "HAC1"}</strong>
        </span>
      }
    >
      <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        {(valveDrives || valve.takeover) && <ValveGauge info={valve} compact />}
        <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
          <span style={{ fontSize: "0.82rem", color: "var(--text-secondary)", fontWeight: 580 }}>Ventilen styres af:</span>
          <div className="theme-seg" role="radiogroup" aria-label="Ventilstyring" style={{ gridTemplateColumns: "repeat(2, 1fr)", minWidth: 260 }}>
            <button type="button" role="radio" aria-checked={!shellyOn} className={!shellyOn ? "active" : ""} onClick={() => setField("afterheat_actuator", "hac1")}>
              HAC1
            </button>
            <button type="button" role="radio" aria-checked={shellyOn} className={shellyOn ? "active" : ""} onClick={() => setField("afterheat_actuator", "shelly")}>
              Pi via Shelly
            </button>
          </div>
        </div>

        <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))" }}>
          <div className="field">
            <label htmlFor="tech-shelly-host">Shellyens adresse</label>
            <input
              id="tech-shelly-host"
              type="text"
              placeholder="192.168.1.50"
              value={strVal("afterheat_shelly_host", "")}
              onChange={e => setField("afterheat_shelly_host", e.target.value.trim())}
            />
            <small>IP-nummer eller navn. Skal udfyldes, før Shellyen kan bruges.</small>
          </div>
          <div className="field">
            <label htmlFor="tech-shelly-wd">Sikkerhedstid (sek.)</label>
            <input id="tech-shelly-wd" type="number" min={30} max={300} step={1} value={numInputVal("afterheat_shelly_watchdog_s", 90)} onChange={e => setNumberField("afterheat_shelly_watchdog_s", e.target.value)} />
            <small>Shellyen slukker selv og giver ventilen tilbage til HAC1, hvis Pi'en tier så længe.</small>
          </div>
          <div className="field">
            <label htmlFor="tech-shelly-renew">Forny hvert (sek.)</label>
            <input id="tech-shelly-renew" type="number" min={5} max={60} step={1} value={numInputVal("afterheat_shelly_renew_s", 20)} onChange={e => setNumberField("afterheat_shelly_renew_s", e.target.value)} />
            <small>Højst en tredjedel af sikkerhedstiden.</small>
          </div>
          <div className="field">
            <label htmlFor="tech-valve-min">Mindste åbning (%)</label>
            <input id="tech-valve-min" type="number" min={1} max={30} step={0.1} value={numInputVal("afterheat_valve_min_percent", 1)} onChange={e => setNumberField("afterheat_valve_min_percent", e.target.value)} />
            <small>Ventilen lukkes ikke helt under dette, mens Pi'en styrer.</small>
          </div>
          <div className="field">
            <label htmlFor="tech-valve-max">Største åbning (%)</label>
            <input id="tech-valve-max" type="number" min={20} max={100} step={0.1} value={numInputVal("afterheat_valve_max_percent", 100)} onChange={e => setNumberField("afterheat_valve_max_percent", e.target.value)} />
            <small>Mindst 5 % over mindste åbning.</small>
          </div>
          <div className="field">
            <label htmlFor="tech-shelly-relay">Tjek at relæet trækker (W)</label>
            <input id="tech-shelly-relay" type="number" min={0} max={20} step={0.1} value={numInputVal("afterheat_shelly_relay_min_w", 0.8)} onChange={e => setNumberField("afterheat_shelly_relay_min_w", e.target.value)} />
            <small>Giver ventilen tilbage til HAC1, hvis relæet ikke trækker. 0 slår tjekket fra.</small>
          </div>
        </div>

        <label className="switch-row">
          <div>
            <div style={{ fontSize: "0.85rem", fontWeight: 600 }}>Korte varmestød ved lukkepunktet</div>
            <div style={{ fontSize: "0.74rem", color: "var(--text-secondary)" }}>
              Ventilen kan ikke stå stille lige over lukkepunktet. Når der kun skal lidt varme til, åbner den i stedet helt kort og lukker igen.
            </div>
            {valve.pulse && (
              <div style={{ fontSize: "0.74rem", color: "var(--text-primary)", marginTop: 4 }}>{valveSubline(valve)}</div>
            )}
          </div>
          <input type="checkbox" checked={boolVal("afterheat_valve_pulse_enabled", false)} onChange={e => setField("afterheat_valve_pulse_enabled", e.target.checked)} />
        </label>
        {boolVal("afterheat_valve_pulse_enabled", false) && (
          <label className="switch-row">
            <div>
              <div style={{ fontSize: "0.85rem", fontWeight: 600 }}>Vælg selv, hvor ofte varmestødene kommer</div>
              <div style={{ fontSize: "0.74rem", color: "var(--text-secondary)" }}>
                Ventilen hviler så længe som muligt (20 til 60 sekunder), uden at luften svinger mere end ca. 0,6 grader. Er luften langt fra målet, kommer stødene oftere.
              </div>
            </div>
            <input type="checkbox" checked={boolVal("afterheat_valve_pulse_auto", false)} onChange={e => setField("afterheat_valve_pulse_auto", e.target.checked)} />
          </label>
        )}
        {boolVal("afterheat_valve_pulse_enabled", false) && (
          <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))" }}>
            <div className="field">
              <label htmlFor="tech-pulse-low">Lukket (%)</label>
              <input id="tech-pulse-low" type="number" min={1} max={30} step={1} value={numInputVal("afterheat_valve_pulse_low_percent", 11)} onChange={e => setNumberField("afterheat_valve_pulse_low_percent", e.target.value)} />
              <small>Lidt under det sted, hvor ventilen lukker.</small>
            </div>
            <div className="field">
              <label htmlFor="tech-pulse-high">Åben under varmestød (%)</label>
              <input id="tech-pulse-high" type="number" min={2} max={40} step={1} value={numInputVal("afterheat_valve_pulse_high_percent", 16)} onChange={e => setNumberField("afterheat_valve_pulse_high_percent", e.target.value)} />
              <small>Sikkert over det sted, hvor ventilen åbner. Mindst 2 % over lukket.</small>
            </div>
            {!boolVal("afterheat_valve_pulse_auto", false) && (
              <div className="field">
                <label htmlFor="tech-pulse-period">Varmestød hvert (sek.)</label>
                <input id="tech-pulse-period" type="number" min={20} max={300} step={1} value={numInputVal("afterheat_valve_pulse_period_s", 120)} onChange={e => setNumberField("afterheat_valve_pulse_period_s", e.target.value)} />
                <small>20 til 300 sekunder. Kort tid giver mange små stød i stedet for få store.</small>
              </div>
            )}
            <div className="field">
              <label htmlFor="tech-motor-speed">Ventilens motor (sek. pr. %)</label>
              <input id="tech-motor-speed" type="number" min={0} max={10} step={0.1} value={numInputVal("afterheat_valve_motor_s_per_percent", 0.3)} onChange={e => setNumberField("afterheat_valve_motor_s_per_percent", e.target.value)} />
              <small>Ventilmotoren bruger ca. 30 sek. fra lukket til helt åben, altså ca. 0,3 sek. pr. %. Stødene gøres så lange, at de giver den varme, der skal til. 0 = ventilen flytter sig med det samme.</small>
            </div>
            <div className="field">
              <label htmlFor="tech-crack">Vandet begynder at løbe ved (%)</label>
              <input id="tech-crack" type="number" min={0} max={40} step={0.5} value={numInputVal("afterheat_valve_crack_percent", 0)} onChange={e => setNumberField("afterheat_valve_crack_percent", e.target.value)} />
              <small>0 = automatisk (1 % over lukket). Ellers mellem lukket og åben under varmestød.</small>
            </div>
          </div>
        )}

        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <button
              type="button"
              className="btn-secondary"
              disabled={crackBusy || (!crack.running && (!!crack.blockedReason || !(shellyOn && valve.controller === "shelly")))}
              onClick={() => sendCrackTest(crack.running ? "stop" : "start")}
            >
              {crack.running ? "Stop målingen" : "Find ventilens åbningspunkt"}
            </button>
            {crack.canApply && (
              <button
                type="button"
                className="btn-secondary"
                onClick={() => {
                  setField("afterheat_valve_pulse_enabled", true);
                  setNumberField("afterheat_valve_pulse_low_percent", String(crack.pulseLow));
                  setNumberField("afterheat_valve_pulse_high_percent", String(crack.pulseHigh));
                  setNumberField("afterheat_valve_crack_percent", String(crack.crackPercent));
                }}
              >
                Brug forslaget
              </button>
            )}
          </div>
          <div style={{ fontSize: "0.74rem", color: "var(--text-secondary)" }}>
            Ventilen åbner lidt ad gangen (1 % mere hvert minut eller to), mens luften efter fladen måles med egen føler. Så ses det, hvor vandet begynder at løbe, og hvor meget varmere luften bliver for hver % over det. Virker kun, når Shellyen styrer ventilen, og det ikke fryser. Intet ændres af sig selv: du vælger selv at bruge forslaget og gemme.
          </div>
          {!crack.running && crack.blockedReason && (
            <div style={{ fontSize: "0.78rem", color: "var(--warning, #b7791f)" }}>Kan ikke startes nu: {crack.blockedReason}</div>
          )}
          {crack.running && crack.fanHoldText && (
            <div style={{ fontSize: "0.78rem", color: "var(--text-primary)" }}>{crack.fanHoldText}</div>
          )}
          {crack.text && (
            <div style={{ fontSize: "0.78rem", color: "var(--text-primary)" }}>
              {crack.text}
            </div>
          )}
          {crackError && <div style={{ fontSize: "0.78rem", color: "var(--danger, #c0392b)" }}>{crackError}</div>}
        </div>

        <label className="switch-row">
          <div>
            <div style={{ fontSize: "0.85rem", fontWeight: 600 }}>Bluetooth som reserve</div>
            <div style={{ fontSize: "0.74rem", color: "var(--text-secondary)" }}>
              Bruger Bluetooth, hvis WiFi ikke svarer. Kræver Shellyens Bluetooth-adresse.
            </div>
          </div>
          <input type="checkbox" checked={boolVal("afterheat_shelly_ble", false)} onChange={e => setField("afterheat_shelly_ble", e.target.checked)} />
        </label>
        <div className="field">
          <label htmlFor="tech-shelly-mac">Shellyens Bluetooth-adresse</label>
          <input
            id="tech-shelly-mac"
            type="text"
            placeholder="AA:BB:CC:DD:EE:FF"
            value={strVal("afterheat_shelly_ble_mac", "")}
            onChange={e => setField("afterheat_shelly_ble_mac", e.target.value.trim().toUpperCase())}
          />
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: 10, paddingTop: 4, borderTop: "1px solid var(--border-subtle)" }}>
          <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap", paddingTop: 10 }}>
            <span style={{ fontSize: "0.82rem", color: "var(--text-secondary)", fontWeight: 580 }}>Luft efter flade måles med:</span>
            <div className="theme-seg" role="radiogroup" aria-label="Luft efter flade måles med" style={{ gridTemplateColumns: "repeat(2, 1fr)", minWidth: 260 }}>
              <button type="button" role="radio" aria-checked={!airOwnChosen} className={!airOwnChosen ? "active" : ""} onClick={() => setField("afterheat_air_source", "hac1")}>
                HAC1
              </button>
              <button type="button" role="radio" aria-checked={airOwnChosen} className={airOwnChosen ? "active" : ""} onClick={() => setField("afterheat_air_source", "onewire")}>
                Egen føler (1-wire)
              </button>
            </div>
          </div>
          <div style={{ fontSize: "0.74rem", color: "var(--text-secondary)" }}>
            Egen føler sidder i kanalen 20–30 cm efter eftervarmefladen. HAC1's føler bruges stadig som kontrol: svarer din føler ikke, eller er de to mere end 3 grader fra hinanden i over 2 minutter, skifter Pi'en selv tilbage til HAC1's føler. Den højeste af de to målinger bruges altid til grænsen ved 29 °C.
          </div>
          <div className="field">
            <label htmlFor="tech-after-coil-sensor">Egen føler efter fladen</label>
            <select id="tech-after-coil-sensor" value={draftAfterId} onChange={e => chooseAfterSensor(e.target.value)}>
              <option value="">Ingen valgt</option>
              {afterCandidates.map(s => (
                <option key={s.id} value={s.id}>
                  {s.id} · {fmtTemp(s.temperature)}{s.id === air.suggestionId ? " · forslag" : ""}
                </option>
              ))}
            </select>
            <small>
              {afterCandidates.length === 0
                ? "Ingen ledige 1-wire-følere fundet. Sæt føleren på bussen, så dukker den op her."
                : "Vælg føleren og gem. Den får rollen \"Efter eftervarmeflade\"."}
            </small>
          </div>
          {air.suggestionId && draftAfterId === "" && (
            <div className="chip" style={{ alignSelf: "flex-start", display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
              Ny føler {air.suggestionId} ligner luften efter fladen
              <button type="button" className="btn-secondary" onClick={() => chooseAfterSensor(air.suggestionId ?? "")}>
                Brug den
              </button>
            </div>
          )}
          <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))" }}>
            <div className="kv-row"><span>Efter flade · HAC1</span><strong className="tabular">{fmtTemp(air.hac1)}</strong></div>
            <div className="kv-row"><span>Efter flade · egen føler</span><strong className="tabular">{fmtTemp(air.own)}</strong></div>
          </div>
          <div className="kv-row">
            <span>Bruges nu</span>
            <strong style={{ maxWidth: "68%", textAlign: "right" }}>{airSourceLine(air)}</strong>
          </div>
        </div>

        <div className="kv-list">
          <div className="kv-row"><span>Ventilåbning nu</span><strong className="tabular">{fmtValve(controller.afterheat_valve_percent)}</strong></div>
          <div className="kv-row"><span>Bedt om</span><strong className="tabular">{shellyOn || controller.afterheat_valve_active === true ? fmtValve(controller.afterheat_valve_command) : "—"}</strong></div>
          {controller.afterheat_valve_pulse_active === true && (
            <div className="kv-row"><span>Virker som</span><strong className="tabular">{fmtValve(controller.afterheat_valve_equivalent_percent)}</strong></div>
          )}
          <div className="kv-row"><span>Hvad sker der</span><strong style={{ maxWidth: "68%", textAlign: "right" }}>{str(controller.afterheat_valve_reason, "—")}</strong></div>
          {controller.afterheat_valve_seat_leak === true && (
            <div className="kv-row"><span>Ventilen</span><strong style={{ maxWidth: "68%", textAlign: "right", color: "var(--warning, #b7791f)" }}>{str(controller.afterheat_valve_seat_leak_text, "Lukker ikke helt")}</strong></div>
          )}
          <div className="kv-row"><span>Vand frem / retur ved fladen</span><strong className="tabular">{fmt(controller.afterheat_water_flow_c, 1, "°C")} / {fmt(controller.afterheat_water_return_c, 1, "°C")}</strong></div>
          <div className="kv-row"><span>Vandet afkøles i fladen</span><strong className="tabular">{fmt(controller.afterheat_water_delta_k, 1, "grader")}</strong></div>
          <div className="kv-row"><span>Fremløb styringen regner med</span><strong className="tabular">{waterUsedText(controller)}</strong></div>
          {(controller.afterheat_heating_supply_c != null || controller.afterheat_heating_supply_wanted_c != null) && (
            <div className="kv-row"><span>Fjernvarmeunit frem (ønsket)</span><strong className="tabular">{fmt(controller.afterheat_heating_supply_c, 1, "°C")} ({fmt(controller.afterheat_heating_supply_wanted_c, 1, "°C")})</strong></div>
          )}
          {typeof controller.afterheat_heating_pump_running === "boolean" && (
            <div className="kv-row"><span>Cirkulationspumpen</span><strong>{controller.afterheat_heating_pump_running ? "Kører" : controller.afterheat_valve_pump_pause === true ? "Stoppet (ventilen hviler)" : "Stoppet"}</strong></div>
          )}
          <div className="kv-row"><span>Shellyen svarer</span><strong>{controller.afterheat_shelly_online === true ? "Ja" : controller.afterheat_shelly_online === false ? "Nej" : "—"}</strong></div>
          <div className="kv-row"><span>Forbindelse</span><strong>{shellyChannel === "wifi" ? "WiFi" : shellyChannel === "bluetooth" ? "Bluetooth" : "—"}</strong></div>
          {str(controller.afterheat_shelly_ble_state) && (
            <div className="kv-row"><span>Bluetooth-reserve</span><strong>{str(controller.afterheat_shelly_ble_state)}</strong></div>
          )}
          <div className="kv-row"><span>Shellyens temperatur</span><strong className="tabular">{fmt(controller.afterheat_shelly_temperature, 1, "°C")}</strong></div>
          <div className="kv-row"><span>Relæet trækker</span><strong>{controller.afterheat_valve_relay_ok === true ? "Ja" : controller.afterheat_valve_relay_ok === false ? "Nej" : "—"}</strong></div>
          <div className="kv-row"><span>Sidst tilbage til HAC1</span><strong style={{ maxWidth: "68%", textAlign: "right" }}>{handbackText}</strong></div>
          <div className="kv-row"><span>Seneste fejl</span><strong style={{ maxWidth: "68%", textAlign: "right" }}>{str(controller.afterheat_shelly_error, "Ingen")}</strong></div>
        </div>
      </div>
    </SectionCard>
  );
}

/** 3. Frostlås (vandflade). */
function FrostLockCard({ form, controller }: HardwareCardProps) {
  const { boolVal, numVal, strVal, setField } = form;
  const frostKnown = typeof controller.afterheat_frost_lock === "boolean" || typeof controller.frost_lock_active === "boolean";
  const frostActive = controller.afterheat_frost_lock === true || controller.frost_lock_active === true;
  const frostFloor = num(controller.afterheat_frost_lock_floor) ?? numVal("frost_lock_min_setpoint_c", 18);
  const frostReason = str(controller.afterheat_frost_lock_reason ?? controller.frost_lock_reason);
  const frostEnforced = controller.afterheat_frost_lock_enforced !== false;
  // Flade-type (1.14.0-beta.33): frostlåsen virker kun på en vandflade.
  const coil = coilInfo(controller, strVal("afterheat_coil_choice", str(controller.afterheat_coil_choice, "auto")));
  const enabled = coil.water && boolVal("frost_lock_enabled", true);
  const statusText = !coil.water
    ? "Ikke i brug (elflade)"
    : !frostKnown
      ? "Status ukendt"
      : frostActive
        ? `Aktiv · min. ${fmt(frostFloor, 1, "°C")}`
        : "Ikke aktiv";

  return (
    <FeatureCard
      icon={<Snowflake size={18} />}
      title="Frostlås (vandflade)"
      description="Beskytter vandvarmefladen mod frost ved lav ude-, lofts- eller vandtemperatur"
      enabled={enabled}
      onToggle={coil.water ? next => setField("frost_lock_enabled", next) : undefined}
      status={!coil.water || enabled ? <StatusChip tone={coil.water && frostActive ? "info" : "off"}>{statusText}</StatusChip> : undefined}
      offHint="Vandfladen beskyttes ikke mod frost."
      offContent={
        coil.water ? undefined : (
          <div className="coil-note" role="note">
            <Snowflake size={16} aria-hidden />
            <span>
              Frostlåsen er ikke i brug, fordi eftervarmen står som elflade. En elflade kan ikke fryse i stykker.
              Har anlægget en vandflade, så vælg &quot;Vandflade&quot; ovenfor.
            </span>
          </div>
        )
      }
      before={
        <div className="field" style={{ marginBottom: 14 }}>
          <label htmlFor="tech-coil-type">Eftervarmeflade</label>
          <select id="tech-coil-type" value={coil.choice} onChange={e => setField("afterheat_coil_choice", e.target.value)}>
            <option value="auto">{coil.autoLabel}</option>
            <option value="water">Vandflade (fjernvarme eller radiatorvand)</option>
            <option value="electric">Elflade</option>
          </select>
          <div className="field-help">{coil.help}</div>
        </div>
      }
    >
      <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))" }}>
          <NumberField form={form} id="tech-frost-out" field="frost_lock_outdoor_c" label="Frost ude eller loft (°C)" fallback={3} min={-10} max={10} step={0.5} />
          <NumberField form={form} id="tech-frost-coil" field="frost_lock_coil_c" label="Frost ved vandflade (°C)" fallback={8} min={3} max={15} step={0.5} />
          <NumberField form={form} id="tech-frost-min" field="frost_lock_min_setpoint_c" label="Mindste setpunkt i frost (°C)" fallback={18} min={15} max={25} step={0.5} />
        </div>

        <div className="kv-list" style={{ background: "var(--bg-inset)", padding: "8px 14px", borderRadius: 12, border: "1px solid var(--border-subtle)" }}>
          <div className="kv-row">
            <span>Frostlås nu</span>
            <strong>{!frostKnown ? "—" : frostActive ? `Aktiv (min. ${fmt(frostFloor, 1, "°C")})` : "Inaktiv"}</strong>
          </div>
          <div className="kv-row">
            <span>Årsag</span>
            <strong>{frostActive && frostReason ? frostReason : "Ingen frostbetingelse"}</strong>
          </div>
          <div className="kv-row">
            <span>Håndhævelse</span>
            <strong>{frostEnforced ? "Håndhæves af Pi" : "Ikke håndhævet (Pi er ikke busmaster)"}</strong>
          </div>
        </div>
      </div>
    </FeatureCard>
  );
}

/** 4a. Blæsertrin og største luftmængde. */
function FanStepsCard({ form, controller }: HardwareCardProps) {
  const { strVal, setField } = form;
  const stepCount = formStepCount(form);
  // Four to six: the six steps are built from the house's commissioning (shown before saving).
  const savedStepCount = num(controller.fan_step_count) === 6 ? 6 : 4;
  const commissioning = ((controller.fan_steps as Dict | undefined)?.settings ?? {}) as Dict;
  const sixPreview = sixFromCommissioning(
    num(commissioning.supply) ?? 64, num(commissioning.extract) ?? 64, num(commissioning.offset) ?? 25,
    num(commissioning.max_supply) ?? 100, num(commissioning.max_extract) ?? 100,
  );
  const sixStored = storedSix(controller);
  const sixSource = strVal("six_step_source", "commissioning") === "saved" ? "saved" : "commissioning";

  return (
    <SectionCard title="Blæsertrin" subtitle="Antal trin og anlæggets største luftmængde" icon={<Wind size={18} />}>
      <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
            <span style={{ fontSize: "0.82rem", color: "var(--text-secondary)", fontWeight: 580 }}>
              Antal blæsertrin:
            </span>
            <div className="theme-seg" role="radiogroup" aria-label="Antal blæsertrin" style={{ gridTemplateColumns: "repeat(2, 1fr)", minWidth: 240 }}>
              <button
                type="button"
                role="radio"
                aria-checked={stepCount === 4}
                className={stepCount === 4 ? "active" : ""}
                onClick={() => setField("fan_step_count", 4)}
              >
                4 trin (Dantherm)
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={stepCount === 6}
                className={stepCount === 6 ? "active" : ""}
                onClick={() => setField("fan_step_count", 6)}
              >
                6 trin (udvidet)
              </button>
            </div>
          </div>
          {stepCount === 6 && savedStepCount === 4 && (
            <div className="fc-box">
              <p style={{ margin: 0, fontSize: "0.84rem", lineHeight: 1.5 }}>
                {sixSource === "saved"
                  ? "De 6 trin tages fra den gemte 6-trins-tabel."
                  : "Sådan bliver de 6 trin, når du gemmer. De 4 trin fra husets indregulering beholdes præcist, og der lægges et trin ind under og over trin 3, som nu hedder trin 4. Dine valg af trin flyttes med."}
              </p>
              <StepsView steps={sixSource === "saved" && sixStored ? sixStored : sixPreview} nominal={4} label="De seks trin" />
              {sixStored && !sameSteps(sixStored, sixPreview) && (
                <label className="fc-check">
                  <input
                    type="checkbox"
                    checked={sixSource === "saved"}
                    onChange={e => setField("six_step_source", e.target.checked ? "saved" : "commissioning")}
                  />
                  <span>Brug i stedet den gemte 6-trins-tabel</span>
                </label>
              )}
            </div>
          )}

        <div className="form-grid">
          <NumberField
            form={form}
            id="tech-airflow-max"
            field="airflow_max_m3h"
            label="Maks. luftmængde (m³/h)"
            fallback={350}
            min={50}
            max={650}
            step={10}
            help={`Anlæggets kapacitet ved trin ${stepCount} (100 %).`}
          />
        </div>
      </div>
    </SectionCard>
  );
}

/** 4c. Trykmåler og styret overtryk (vises kun, når Pi'en har en trykmåler på I2C). */
function HousePressureCard({ form, controller, csrf, onUpdated }: HardwareCardProps) {
  const { boolVal, numInputVal, setField, setNumberField } = form;
  const [baseBusy, setBaseBusy] = useState(false);
  const [baseErr, setBaseErr] = useState("");
  const pressureStatus = str(controller.house_pressure_status);
  const pressureShown = pressureStatus === "ok" || pressureStatus === "lost"
    || num(controller.house_pressure_pa) !== null || controller.overpressure_enabled === true;
  if (!pressureShown) return null;

  const overpressureOn = boolVal("overpressure_enabled", false);
  const trendStatus = str(controller.pressure_trend_status);
  const trendDrift = num(controller.pressure_trend_drift_pa);
  const trendBase = num(controller.pressure_trend_baseline_pa);
  const trendCurr = num(controller.pressure_trend_current_pa);
  const trendText = str(controller.pressure_trend_text);
  const trendTone =
    trendStatus === "supply_clogging" || trendStatus === "extract_clogging"
      ? "warn"
      : trendStatus === "ok"
        ? "ok"
        : "info";
  const trendLabel =
    trendStatus === "supply_clogging"
      ? "Tjek indblæsningsfilter"
      : trendStatus === "extract_clogging"
        ? "Tjek udsugningsfilter"
        : trendStatus === "watch"
          ? "Hold øje"
          : trendStatus === "ok"
            ? "Stabil balance"
            : "Indsamler data";

  const sendBaseline = async (action: "set_now" | "clear") => {
    setBaseBusy(true);
    setBaseErr("");
    try {
      const res = await postJson<Dict>("/api/controller/config", { pressure_baseline_action: action }, csrf);
      onUpdated(res);
    } catch (err) {
      setBaseErr(err instanceof Error ? err.message : "Kunne ikke opdatere udgangspunkt");
    } finally {
      setBaseBusy(false);
    }
  };

  return (
    <SectionCard
      title="Trykmåler & styret overtryk"
      subtitle="Trykket inde i forhold til ude, filter-/balancevagt og overtryk under pejsefunktion"
      icon={<Gauge size={18} />}
      badge={<span className="chip tabular">{fmtSignedPa(controller.house_pressure_pa)}</span>}
    >
      <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        <div className="kv-list">
          <div className="kv-row">
            <span>Inde − ude, 1 minut</span>
            <strong className="tabular">
              {fmtSignedPa(controller.house_pressure_pa)}
              {pressureWord(controller.house_pressure_pa) && ` · ${pressureWord(controller.house_pressure_pa)}`}
            </strong>
          </div>
          <div className="kv-row"><span>Inde − ude, 10 sekunder</span><strong className="tabular">{fmtSignedPa(controller.house_pressure_10s_pa)}</strong></div>
          {controller.house_pressure_compensated === true && num(controller.house_pressure_raw_pa) !== null && (
            <div className="kv-row">
              <span>Rå måling / kompensation</span>
              <strong className="tabular" style={{ maxWidth: "64%", textAlign: "right" }}>
                {fmtSignedPa(controller.house_pressure_raw_pa)}
                {num(controller.house_pressure_stack_offset_pa) !== null && Math.abs(num(controller.house_pressure_stack_offset_pa) ?? 0) > 0.005
                  ? ` · skorsten −${Math.abs(num(controller.house_pressure_stack_offset_pa) ?? 0).toLocaleString("da-DK", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} Pa`
                  : ""}
                {num(controller.house_pressure_zero_offset_pa) !== null && Math.abs(num(controller.house_pressure_zero_offset_pa) ?? 0) > 0.005
                  ? ` · nulpunkt ${fmtSignedPa(controller.house_pressure_zero_offset_pa)}`
                  : ""}
              </strong>
            </div>
          )}
          <div className="kv-row"><span>Temperatur i måleren</span><strong className="tabular">{fmtTemp(controller.house_pressure_temperature)}</strong></div>
          <div className="kv-row">
            <span>Måler</span>
            <strong style={{ maxWidth: "62%", textAlign: "right" }}>
              {pressureStatus === "ok" ? str(controller.house_pressure_sensor, "Fundet") : str(controller.house_pressure_note, "—")}
            </strong>
          </div>
          <div className="kv-row">
            <span>Filter- &amp; balancevagt</span>
            <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
              <StatusChip tone={trendTone}>{trendLabel}</StatusChip>
              {trendDrift !== null && <strong className="tabular">{fmtSignedPa(trendDrift)}</strong>}
            </span>
          </div>
          {trendText && (
            <div style={{ fontSize: "0.76rem", color: "var(--text-secondary)", padding: "2px 0 4px" }}>
              {trendText}
              {trendCurr !== null && trendBase !== null && (
                <span> (7d snit {fmtSignedPa(trendCurr)} · udgangspunkt {fmtSignedPa(trendBase)})</span>
              )}
            </div>
          )}
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", paddingBottom: 4 }}>
            <button
              type="button"
              className="btn-secondary"
              disabled={baseBusy}
              onClick={() => void sendBaseline("set_now")}
              style={{ fontSize: "0.78rem", padding: "6px 10px" }}
            >
              Gem nuværende tryk som udgangspunkt
            </button>
            {trendBase !== null && (
              <button
                type="button"
                className="btn-secondary"
                disabled={baseBusy}
                onClick={() => void sendBaseline("clear")}
                style={{ fontSize: "0.78rem", padding: "6px 10px" }}
              >
                Nulstil udgangspunkt
              </button>
            )}
          </div>
          {baseErr && <div style={{ fontSize: "0.78rem", color: "var(--accent-red)" }}>{baseErr}</div>}
          <div className="kv-row">
            <span>Styret overtryk</span>
            <strong style={{ maxWidth: "62%", textAlign: "right" }}>{str(controller.overpressure_text, "—")}</strong>
          </div>
          {controller.overpressure_active === true && num(controller.overpressure_remaining_seconds) !== null && (
            <div className="kv-row">
              <span>Stopper senest om</span>
              <strong className="tabular">{fmt((num(controller.overpressure_remaining_seconds) ?? 0) / 60, 0, "min")}</strong>
            </div>
          )}
        </div>

        <label className="switch-row">
          <div>
            <div style={{ fontSize: "0.85rem", fontWeight: 600 }}>Styret overtryk under pejsefunktion</div>
            <div style={{ fontSize: "0.74rem", color: "var(--text-secondary)" }}>
              Mens pejsefunktionen kører, skruer Pi&apos;en langsomt op og ned for luften ind, så trykket i huset
              holder målet. Over 5 Pa skrues der altid ned. Stopper af sig selv efter den valgte tid
            </div>
          </div>
          <input
            type="checkbox"
            checked={overpressureOn}
            onChange={e => setField("overpressure_enabled", e.target.checked)}
          />
        </label>

        <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))" }}>
          <div className="field">
            <label htmlFor="tech-op-target">Mål for overtryk (Pa)</label>
            <input
              id="tech-op-target"
              type="number"
              min={1}
              max={5}
              step={0.5}
              value={numInputVal("overpressure_target_pa", 3)}
              onChange={e => setNumberField("overpressure_target_pa", e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="tech-op-max">Højst i minutter pr. gang</label>
            <input
              id="tech-op-max"
              type="number"
              min={5}
              max={180}
              step={5}
              value={numInputVal("overpressure_max_minutes", 30)}
              onChange={e => setNumberField("overpressure_max_minutes", e.target.value)}
            />
          </div>
        </div>

        <label className="switch-row">
          <div>
            <div style={{ fontSize: "0.85rem", fontWeight: 600 }}>Slangerne sidder omvendt</div>
            <div style={{ fontSize: "0.74rem", color: "var(--text-secondary)" }}>
              Slå til, hvis måleren viser undertryk, mens pejsefunktionen kører (så sidder &quot;+&quot; og &quot;−&quot; byttet om)
            </div>
          </div>
          <input
            type="checkbox"
            checked={boolVal("house_pressure_invert", false)}
            onChange={e => setField("house_pressure_invert", e.target.checked)}
          />
        </label>

        <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))" }}>
          <div className="field">
            <label htmlFor="tech-hp-stack">Skorstenshøjde over nulplan (m)</label>
            <input
              id="tech-hp-stack"
              type="number"
              min={0}
              max={3}
              step={0.05}
              value={numInputVal("house_pressure_stack_height_m", 0)}
              onChange={e => setNumberField("house_pressure_stack_height_m", e.target.value)}
            />
            <span className="field-hint">
              Kompenserer for varm opdrift ved loftslange (0 = fra; fx 0,25–1,0 m)
            </span>
          </div>
          <div className="field">
            <label htmlFor="tech-hp-zero">Nulpunktsjustering (Pa)</label>
            <input
              id="tech-hp-zero"
              type="number"
              min={-5}
              max={5}
              step={0.05}
              value={numInputVal("house_pressure_zero_offset_pa", 0)}
              onChange={e => setNumberField("house_pressure_zero_offset_pa", e.target.value)}
            />
            <span className="field-hint">
              Fast forskydning, hvis måleren ikke viser 0,0 Pa med slukket anlæg
            </span>
          </div>
        </div>
      </div>
    </SectionCard>
  );
}

/** 4b. Automatisk luftbalance (og kalibrering af kanalforholdet). */
function AutoBalanceCard({ form, controller, csrf, onUpdated }: HardwareCardProps) {
  const { boolVal, numInputVal, strVal, setField, setNumberField } = form;
  const enabled = boolVal("balance_enabled", false);
  const ratioMode = strVal("balance_ratio_mode", "auto");
  const balanceLearned = (controller.balance_learned ?? {}) as Dict;
  const balanceLive = (controller.balance_live ?? {}) as Dict;
  const learnedRatio = num(balanceLearned.ratio_in_use) ?? num(balanceLearned.ratio);
  const learnedConf = str(balanceLearned.confidence);
  const confLabel = learnedConf === "ok" ? "Sikker" : learnedConf === "low" ? "Foreløbig" : "Ingen målinger endnu";

  return (
    <FeatureCard
      icon={<Gauge size={18} />}
      title="Automatisk luftbalance"
      description="Regulerer indblæsningen ud fra udsugning og kanalforhold"
      enabled={enabled}
      onToggle={next => setField("balance_enabled", next)}
      offHint="Indblæsningen følger blæsertrinnene uden udligning."
      after={<BalanceCalibrationCard controller={controller} csrf={csrf} onUpdated={onUpdated} />}
    >
      <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        <div className="form-grid">
          <div className="field">
            <label htmlFor="tech-bal-excess">Udsugningsoverskud (%)</label>
            <input
              id="tech-bal-excess"
              type="number"
              min={-15}
              max={30}
              step={0.5}
              value={numInputVal("balance_extract_excess_percent", 5)}
              onChange={e => setNumberField("balance_extract_excess_percent", e.target.value)}
            />
            <small>Anbefalet 0–10 % let undertryk for at undgå fugt i konstruktion.</small>
          </div>

          <div className="field">
            <label htmlFor="tech-bal-mode">Kanalforhold kilde</label>
            <select id="tech-bal-mode" value={ratioMode} onChange={e => setField("balance_ratio_mode", e.target.value)}>
              <option value="auto">Auto (lært fra varmebalance)</option>
              <option value="fixed">Fast værdi</option>
            </select>
          </div>

          <div className="field">
            <label htmlFor="tech-bal-ratio">Fast kanalforhold</label>
            <input
              id="tech-bal-ratio"
              type="number"
              min={0.7}
              max={1.5}
              step={0.01}
              disabled={ratioMode === "auto"}
              value={numInputVal("balance_duct_ratio", 1.0)}
              onChange={e => setNumberField("balance_duct_ratio", e.target.value)}
            />
            <small>Indblæsning / udsugning ved ens omdrejninger.</small>
          </div>
        </div>

        <div className="kv-list" style={{ background: "var(--bg-inset)", padding: "8px 14px", borderRadius: 12, border: "1px solid var(--border-subtle)" }}>
          <div className="kv-row">
            <span>Lært kanalforhold</span>
            <strong>
              {learnedRatio !== null ? fmt(learnedRatio, 3) : "—"} · {confLabel}
            </strong>
          </div>
          {str(balanceLive.reason) && (
            <div className="kv-row">
              <span>Målestatus</span>
              <strong>{str(balanceLive.reason)}</strong>
            </div>
          )}
        </div>
      </div>
    </FeatureCard>
  );
}

/** T2-følerens korrektion. */
function T2OffsetCard({ form, controller, hw }: HardwareCardProps) {
  const { numInputVal, setField, setNumberField } = form;
  const t2Suggested = num(controller.t2_offset_suggested_k);
  return (
    <SectionCard
      title="T2 følerkorrektion"
      subtitle="Retter T2-føleren, så varmegenvindingen regnes rigtigt"
      icon={<Thermometer size={18} />}
    >
      <div className="field">
        <label htmlFor="tech-t2-offset">T2 følerkorrektion (K)</label>
        <div style={{ display: "flex", gap: 6 }}>
          <input
            id="tech-t2-offset"
            type="number"
            min={-3}
            max={3}
            step={0.05}
            style={{ flex: 1, minWidth: 0 }}
            value={numInputVal("t2_offset_k", 0)}
            onChange={e => setNumberField("t2_offset_k", e.target.value)}
          />
          {t2Suggested !== null && (
            <button
              type="button"
              className="btn-secondary"
              style={{ padding: "6px 10px", fontSize: "0.76rem", whiteSpace: "nowrap" }}
              onClick={() => setField("t2_offset_k", Number(t2Suggested.toFixed(2)))}
              title="Indsæt foreslået korrektion fra varmebalancen"
            >
              Brug {fmt(t2Suggested, 2, "K")}
            </button>
          )}
        </div>
        <small>
          {t2Suggested !== null
            ? `Foreslået korrektion: ${fmt(t2Suggested, 2, "K")} ud fra sammenligning med T2AH uden varme.`
            : hw.afterheat
              ? "Justerer T2 før eftervarmefladen i genvindingsberegningen."
              : "Justerer T2 (luften efter veksleren) i genvindingsberegningen."}
        </small>
      </div>
    </SectionCard>
  );
}

/** 1-Wire-følere og udsugningskanalen. */
function OneWireCard({ form, controller, hw }: HardwareCardProps) {
  const { val, setField } = form;
  const air = airSourceInfo(controller);
  const roleSensors = air.sensors;
  const draftRoles = val("onewire_roles");
  const draftRoleOf = (id: string, fallback: string): string => {
    if (draftRoles && typeof draftRoles === "object") {
      const entry = (draftRoles as Record<string, unknown>)[id];
      if (entry && typeof entry === "object") return str((entry as Dict).role, "none");
    }
    return fallback;
  };
  const chooseRole = (id: string, role: string) => setField("onewire_roles", withOneWireRole(draftRoles, roleSensors, id, role));
  const duct = extractDuctInfo(controller);
  const ductChosen = duct.assigned || roleSensors.some(s => draftRoleOf(s.id, s.role) === "extract_duct");

  return (
    <SectionCard
      title="1-Wire-følere"
      subtitle="Hvad hver føler på Pi'ens 1-Wire-bus måler. Værdierne vises, som føleren måler dem"
      icon={<Thermometer size={18} />}
    >
      <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        {roleSensors.length === 0 ? (
          <div style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>
            Ingen 1-Wire-følere fundet. Sæt føleren på bussen, så dukker den op her.
          </div>
        ) : (
          <div className="form-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))" }}>
            {roleSensors.map(sensor => {
              const role = draftRoleOf(sensor.id, sensor.role);
              const options = ONEWIRE_ROLE_OPTIONS.filter(o => hw.afterheat || !o.afterheat || o.role === role);
              return (
                <div className="field" key={sensor.id} style={{ minWidth: 0 }}>
                  <label htmlFor={`tech-onewire-${sensor.id}`} style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                    <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{sensor.name || sensor.id}</span>
                    <strong className="tabular">{fmtTemp(sensor.temperature)}</strong>
                  </label>
                  <select
                    id={`tech-onewire-${sensor.id}`}
                    value={role}
                    style={{ width: "100%", minWidth: 0 }}
                    onChange={e => chooseRole(sensor.id, e.target.value)}
                  >
                    {options.map(o => (
                      <option key={o.role} value={o.role}>{o.label}</option>
                    ))}
                  </select>
                </div>
              );
            })}
          </div>
        )}
        <small style={{ fontSize: "0.74rem", color: "var(--text-secondary)" }}>
          Vælg rollen og gem. T2, efter flade, udsugningskanal, fremløb og retur kan kun have én føler hver.
        </small>

        {ductChosen && (
          <div style={{ display: "flex", flexDirection: "column", gap: 10, paddingTop: 10, borderTop: "1px solid var(--border-subtle)" }}>
            <div style={{ fontSize: "0.85rem", fontWeight: 600 }}>Udsugningskanal</div>
            <div style={{ fontSize: "0.74rem", color: "var(--text-secondary)" }}>
              Føleren sidder i udsugningskanalen lige før anlægget. Når den måler rigtigt, er den udsugningstemperaturen
              alle steder: styring, beregninger, historik og Home Assistant. Måler den ikke, bruger Pi&apos;en anlæggets
              egen T3, og det står her og i diagnosen. Ingen af dem rettes.
            </div>
            {duct.fallback && (
              <div role="status" style={{ fontSize: "0.78rem", color: "var(--accent-amber)", fontWeight: 600 }}>
                Kanalføleren bruges ikke lige nu: {duct.usedText}.
              </div>
            )}
            <div className="kv-list">
              <div className="kv-row"><span>Kanalføler</span><strong className="tabular">{duct.value !== null ? fmtTemp(duct.value) : duct.statusText}</strong></div>
              <div className="kv-row"><span>Anlæggets T3</span><strong className="tabular">{fmtTemp(duct.t3Raw)}</strong></div>
              <div className="kv-row"><span>Udsugning måles nu med</span><strong style={{ maxWidth: "62%", textAlign: "right" }}>{duct.usedText}</strong></div>
              <div className="kv-row"><span>Kanalføler − T3, typisk</span><strong className="tabular" style={{ maxWidth: "62%", textAlign: "right" }}>{duct.difference !== null ? fmtSignedK(duct.difference) : duct.learningText}</strong></div>
            </div>
          </div>
        )}
      </div>
    </SectionCard>
  );
}

export type HardwareSection = "regulator" | "valve" | "frost" | "fanSteps" | "autoBalance" | "pressure" | "t2" | "onewire";

const SECTION_CARDS: Record<HardwareSection, ComponentType<HardwareCardProps>> = {
  regulator: RegulatorCard,
  valve: ShellyValveCard,
  frost: FrostLockCard,
  fanSteps: FanStepsCard,
  autoBalance: AutoBalanceCard,
  pressure: HousePressureCard,
  t2: T2OffsetCard,
  onewire: OneWireCard,
};

/** Kortene, der kun giver mening med eftervarme. */
const AFTERHEAT_SECTIONS: ReadonlySet<HardwareSection> = new Set<HardwareSection>(["regulator", "valve", "frost"]);

/**
 * Controllerens tekniske indstillinger. `sections` vælger kortene (én fane = ét
 * sæt kort), og de deler én kladde og én gem-bjælke.
 */
export function ControllerHardwarePanel({
  sections,
  controller,
  csrf,
  onUpdated,
  lead,
  footer,
}: {
  sections: readonly HardwareSection[];
  controller: Dict;
  csrf?: string | null;
  onUpdated: (next?: Dict) => void;
  /** Første kort i kolonnerne. */
  lead?: ReactNode;
  /** Under kortene, før gem-bjælken. */
  footer?: ReactNode;
}) {
  const form = useControllerConfigForm({ controller, csrf, onUpdated });
  const hw = hardwareProfile(controller);
  const shown = sections.filter(section => hw.afterheat || !AFTERHEAT_SECTIONS.has(section));

  return (
    <ControllerFormPage form={form} lead={lead} footer={footer}>
      {shown.map(section => {
        const Card = SECTION_CARDS[section];
        return <Card key={section} form={form} controller={controller} csrf={csrf} onUpdated={onUpdated} hw={hw} />;
      })}
    </ControllerFormPage>
  );
}
