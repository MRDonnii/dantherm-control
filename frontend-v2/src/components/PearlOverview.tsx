import { useEffect, useMemo, useState } from "react";
import { NavLink } from "react-router-dom";
import { Droplets, Fan, Flame, Leaf, Thermometer, Wind } from "lucide-react";
import type { ReactNode } from "react";
import { requestJson } from "../lib/api";
import { clean, type Sample } from "../lib/historyData";
import { fmt, roomAirRows, type RoomAir } from "../lib/roomAir";

/** Toppen af Overblik i udseendet Perle: hilsen, nøgletal, "Anlægget lige nu" og rummene.
 *  Alle tal kommer fra de samme kilder som resten af siden; mangler en måling, står der en streg. */
type Data = Record<string, unknown>;
type Range = "1h" | "6h" | "24h";
const RANGES: [Range, string][] = [["1h", "1 time"], ["6h", "6 timer"], ["24h", "Døgn"]];
const SUPPLY = "heating_coil_after_temperature";

const num = (value: unknown): number | null => typeof value === "number" && Number.isFinite(value) ? value : null;
const show = (value: number | null, digits = 0) => value === null ? "—" : value.toLocaleString("da-DK", { minimumFractionDigits: digits, maximumFractionDigits: digits });
const column = (samples: Sample[], key: string) => samples.map(sample => num(sample[key]));

function greeting(hour: number) {
  return hour < 5 ? "Godnat" : hour < 10 ? "Godmorgen" : hour < 18 ? "Goddag" : "Godaften";
}

/** Tal, hvor cifrene ruller på plads. Skærmlæsere får det færdige tal. */
function Rolling({ text }: { text: string }) {
  return <span className="pe-roll"><span className="pe-sr">{text}</span><span aria-hidden="true">{[...text].map((char, index) => /\d/.test(char)
    ? <span key={text.length - index} className="pe-digit"><i style={{ translate: `0 ${-Number(char) * 10}%` }}>{"0123456789".split("").map(digit => <b key={digit}>{digit}</b>)}</i></span>
    : <span key={text.length - index}>{char}</span>)}</span></span>;
}

/** Linjen som SVG-sti i 0..w × 0..h, med huller hvor der mangler målinger. */
function path(values: (number | null)[], w: number, h: number, lo: number, hi: number) {
  const span = hi - lo || 1, step = w / Math.max(1, values.length - 1);
  let open = false;
  return values.map((value, index) => {
    if (value === null) { open = false; return ""; }
    const command = open ? "L" : "M"; open = true;
    return `${command}${(index * step).toFixed(1)} ${(h - (value - lo) / span * h).toFixed(1)}`;
  }).join("");
}
function bounds(values: (number | null)[], least: number, also: (number | null)[] = []): [number, number] | null {
  const real = [...values, ...also].filter((value): value is number => value !== null);
  if (real.length < 2) return null;
  let lo = Math.min(...real), hi = Math.max(...real);
  if (hi - lo < least) { const mid = (hi + lo) / 2; lo = mid - least / 2; hi = mid + least / 2; }
  return [lo, hi];
}
/** Færre punkter (gennemsnit pr. felt), så kurverne er rolige og lette at tegne. */
function thin(values: (number | null)[], count: number): (number | null)[] {
  if (values.length <= count) return values;
  return Array.from({ length: count }, (_, index) => {
    const part = values.slice(Math.floor(index * values.length / count), Math.floor((index + 1) * values.length / count)).filter((value): value is number => value !== null);
    return part.length ? part.reduce((sum, value) => sum + value, 0) / part.length : null;
  });
}

function Spark({ values, least, bars }: { values: (number | null)[]; least: number; bars?: boolean }) {
  const points = thin(values, bars ? 12 : 48), range = bounds(points, least);
  if (!range) return <span className="pe-spark"/>;
  const [lo, hi] = range;
  if (bars) return <svg className="pe-spark" viewBox="0 0 96 36" preserveAspectRatio="none" aria-hidden="true">{points.map((value, index) => {
    if (value === null) return null;
    const height = Math.max(3, value / Math.max(hi, 1) * 34);
    return <rect key={index} x={index * 8 + 1} y={36 - height} width="5" height={height} rx="2" fill="currentColor" opacity={index === points.length - 1 ? 1 : .42}/>;
  })}</svg>;
  const line = path(points, 96, 30, lo, hi);
  return <svg className="pe-spark" viewBox="0 -3 96 40" preserveAspectRatio="none" aria-hidden="true">
    <path d={line} fill="none" stroke="currentColor" strokeWidth="2" vectorEffect="non-scaling-stroke" strokeLinejoin="round" strokeLinecap="round"/>
  </svg>;
}

function Kpi({ icon, tone, label, value, unit, note, spark, onClick }: { icon: ReactNode; tone: string; label: string; value: string; unit?: string; note: string; spark: ReactNode; onClick?: () => void }) {
  const body = <>
    <span className="pe-kpi-head"><i className={`pe-ico ${tone}`} aria-hidden="true">{icon}</i><span>{label}</span></span>
    <span className="pe-kpi-row"><strong><Rolling text={value}/>{unit && value !== "—" && <small>{unit}</small>}</strong><span className={`pe-kpi-spark ${tone}`}>{spark}</span></span>
    <span className="pe-kpi-note">{note}</span>
  </>;
  return onClick ? <button type="button" className="pe-card pe-kpi" onClick={onClick} title={`Vis historik for ${label.toLowerCase()}`}>{body}</button> : <div className="pe-card pe-kpi">{body}</div>;
}

function Ring({ share, tone, label }: { share: number; tone: string; label: string }) {
  const length = 2 * Math.PI * 34;
  return <span className={`pe-ring ${tone}`} role="img" aria-label={label}>
    <svg viewBox="0 0 80 80" aria-hidden="true"><circle className="track" cx="40" cy="40" r="34"/><circle className="value" cx="40" cy="40" r="34" strokeDasharray={`${Math.min(1, share) * length} ${length}`}/></svg>
    <span aria-hidden="true"><b>{Math.round(share * 100)}%</b></span>
  </span>;
}

function RoomCard({ room, temperature }: { room: RoomAir; temperature: number | null }) {
  const tone = room.over ? "bad" : room.closest >= .85 ? "warn" : "ok";
  return <article className="pe-card pe-room">
    <header><i className="pe-ico solid" aria-hidden="true"><Wind size={17}/></i><div><h3>{room.name}</h3><p>{room.decides ? "Bestemmer lige nu" : temperature === null ? "Ingen temperatur" : `${show(temperature, 1)} °C`}</p></div>
      <span className={`pe-chip ${tone}`}>{tone === "bad" ? "Over grænsen" : tone === "warn" ? "Tæt på" : "Fin luft"}</span></header>
    <div className="pe-room-body"><Ring share={room.closest} tone={tone} label={`${Math.round(room.closest * 100)} procent af grænsen`}/>
      <dl>{room.rows.map(row => <div key={row.metric}><dt>{row.label}</dt><dd><b>{fmt(row.value)}</b>/{fmt(row.limit)}{row.unit}</dd></div>)}
        {room.decides && temperature !== null && <div><dt>Temperatur</dt><dd><b>{show(temperature, 1)}</b> °C</dd></div>}</dl></div>
  </article>;
}

export function PearlOverview({ controller, name, live, stale, level, decision, supplyPercent, extractPercent, co2, humidity, supply, outdoor, recovery, target, onSensor }: {
  controller: Data; name: string; live: boolean; stale: boolean; level: number | null; decision: string; supplyPercent: number | null; extractPercent: number | null;
  co2: number | null; humidity: number | null; supply: number | null; outdoor: number | null; recovery: number | null; target: number | "off"; onSensor: (key: string) => void;
}) {
  const [day, setDay] = useState<Sample[]>([]);
  const [recent, setRecent] = useState<Sample[]>([]);
  const [range, setRange] = useState<Range>("1h");
  useEffect(() => {
    let cancelled = false;
    const load = async (which: Range, set: (samples: Sample[]) => void) => {
      try {
        const result = await requestJson<{ samples?: Sample[] }>(`/history.json?range=${which}`, { timeoutMs: 6000 });
        if (!cancelled && Array.isArray(result.samples)) set(clean(result.samples));
      } catch { /* kurverne bliver stående; tallene kommer fra den levende tilstand */ }
    };
    const visible = (run: () => void) => () => { if (!document.hidden) run(); };
    const loadDay = () => void load("24h", setDay);
    const loadRecent = () => { if (range !== "24h") void load(range, setRecent); };
    loadDay(); loadRecent();
    const slow = window.setInterval(visible(loadDay), 300000), quick = window.setInterval(visible(loadRecent), 60000);
    return () => { cancelled = true; window.clearInterval(slow); window.clearInterval(quick); };
  }, [range]);

  const shown = range === "24h" ? day : recent;
  const curves = useMemo(() => {
    const supplyLine = thin(column(shown, SUPPLY), 160), co2Line = thin(column(shown, "co2"), 160);
    const goal = typeof target === "number" ? target : null;
    const supplyRange = bounds(supplyLine, 2, [goal]), co2Range = bounds(co2Line, 80);
    return {
      supply: supplyRange && path(supplyLine, 320, 60, ...supplyRange), co2: co2Range && path(co2Line, 320, 60, ...co2Range),
      goal: supplyRange && goal !== null ? 60 - (goal - supplyRange[0]) / (supplyRange[1] - supplyRange[0]) * 60 : null,
    };
  }, [shown, target]);
  const mean = (key: string) => { const values = column(day, key).filter((value): value is number => value !== null); return values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : null; };
  const average = (key: string, unit: string, digits = 0) => { const value = mean(key); return value === null ? "Intet gennemsnit endnu" : `Døgnets snit ${show(value, digits)}${unit}`; };
  const rooms = roomAirRows(controller);
  const over = rooms.filter(room => room.over).length;
  const who = name ? name.charAt(0).toLocaleUpperCase("da") + name.slice(1) : "";
  const recoveryNow = num(controller.supply_recovery_percent) ?? recovery;

  return <div className="pe">
    <div className="pe-hero">
      <div className="pe-left">
        <div className="pe-head">
          <span className="pe-pill"><i className={live ? "on" : ""}/>{live ? "Live fra anlægget" : stale ? "Ingen kontakt til anlægget" : "Venter på anlægget"}</span>
          <h2>{greeting(new Date().getHours())}{who && <>, <em>{who}</em></>}</h2>
          <p>{decision}{rooms.length > 0 && ` · ${over === 0 ? "fin luft i alle rum" : over === 1 ? "1 rum over grænsen" : `${over} rum over grænsen`}`}</p>
        </div>
        <div className="pe-kpis">
          <Kpi icon={<Fan size={18}/>} tone="blue" label="Blæser" value={level === null ? "—" : String(level)} unit="trin" note={supplyPercent === null ? "Afventer ventilatoren" : `Ind ${show(supplyPercent)} % · ud ${show(extractPercent)} %`} spark={<Spark values={column(day, "fan_supply_percent")} least={10} bars/>}/>
          <Kpi icon={<Wind size={18}/>} tone="green" label="CO₂" value={show(co2)} unit="ppm" note={average("co2", " ppm")} spark={<Spark values={column(day, "co2")} least={80}/>}/>
          <Kpi icon={<Leaf size={18}/>} tone="teal" label="Genvinding" value={show(recoveryNow)} unit="%" note={num(controller.recovered_heat_w) === null ? average("heat_recovery_efficiency", " %") : `${show(num(controller.recovered_heat_w))} W spares lige nu`} spark={<Spark values={column(day, "heat_recovery_efficiency")} least={8}/>}/>
          <Kpi icon={<Thermometer size={18}/>} tone="orange" label="Udeluft" value={show(outdoor, 1)} unit="°C" note={average("outdoor_temp", " °C", 1)} spark={<Spark values={column(day, "outdoor_temp")} least={3}/>} onClick={() => onSensor("outdoor")}/>
        </div>
      </div>
      <section className="pe-monitor" aria-label="Anlægget lige nu">
        <header><div><span className="pe-live" data-on={live ? "" : undefined}><i/>{live ? "Live" : "Afventer"}</span><h3>Anlægget lige nu</h3></div>
          <div className="pe-tabs" role="group" aria-label="Periode">{RANGES.map(([key, label]) => <button key={key} type="button" aria-pressed={range === key} onClick={() => setRange(key)}>{label}</button>)}</div></header>
        <div className="pe-scope" role="img" aria-label={`Indblæsning ${show(supply, 1)} grader og CO₂ ${show(co2)} ppm, kurver for ${RANGES.find(item => item[0] === range)![1].toLowerCase()}`}>
          <div className="green"><span>Indblæsning{typeof target === "number" ? ` · mål ${target} °C` : ""}</span><svg key={`s${range}`} viewBox="0 -4 320 68" preserveAspectRatio="none" aria-hidden="true">{curves.goal !== null && <line x1="0" x2="320" y1={curves.goal} y2={curves.goal} className="goal" vectorEffect="non-scaling-stroke"/>}{curves.supply && <path d={curves.supply} vectorEffect="non-scaling-stroke"/>}</svg></div>
          <div className="blue"><span>CO₂</span><svg key={`c${range}`} viewBox="0 -4 320 68" preserveAspectRatio="none" aria-hidden="true">{curves.co2 && <path d={curves.co2} vectorEffect="non-scaling-stroke"/>}</svg></div>
        </div>
        <div className="pe-vitals">
          <div className="green"><span><Thermometer size={13}/>Indblæsning</span><strong>{show(supply, 1)}<small>°C</small></strong></div>
          <div className="blue"><span><Wind size={13}/>CO₂</span><strong>{show(co2)}<small>ppm</small></strong></div>
          <div className="pink"><span><Droplets size={13}/>Luftfugtighed</span><strong>{show(humidity)}<small>%</small></strong></div>
          <div className="amber"><span><Flame size={13}/>Eftervarme</span><strong>{show(num(controller.afterheat_power_w))}<small>W</small></strong></div>
        </div>
        <NavLink to="/history" className="pe-open">Åbn historik</NavLink>
      </section>
    </div>
  </div>;
}

/** Rummene som kort: hvor tæt hvert rum er på den grænse, der får blæseren op. */
export function PearlRooms({ controller }: { controller: Data }) {
  const rooms = roomAirRows(controller);
  const raw = controller.smart_rooms as Record<string, Data> | undefined;
  if (rooms.length === 0) return null;
  return <section className="pe pe-rooms" aria-label="Luften i rummene">
    <h2>Rummene <em>lige nu</em></h2>
    <p>Ringen viser, hvor tæt rummet er på den grænse, der får blæseren op.</p>
    <div>{rooms.map(room => <RoomCard key={room.name} room={room} temperature={num(raw?.[room.name]?.temperature)}/>)}</div>
  </section>;
}
