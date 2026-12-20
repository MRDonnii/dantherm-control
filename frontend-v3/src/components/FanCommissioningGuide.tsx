import { useEffect, useState } from "react";
import { AlertTriangle, ArrowLeft, ArrowRight, CheckCircle2, Download, X } from "lucide-react";
import { postJson } from "../api";
import { num, type Dict } from "../types";
import {
  CAPTURE_WAIT_S,
  GUIDE_STEPS,
  KNOB_GEAR_OFFSET,
  KNOB_VALUES,
  OFFSET_DEFAULT,
  OFFSET_RANGE,
  NOMINAL_RANGE,
  commissioningInfo,
  knobToGear,
  ladder,
  manualError,
  masterInfo,
  sixFromCommissioning,
  sourceLabel,
  stepAfter,
  type CaptureKey,
  type GuidePath,
  type StepPair,
} from "../fanCommissioning";
import { Hcp4RearIllustration } from "./Hcp4RearIllustration";
// The same drawings as docs/hcp4-indregulering.da.md (one source, inlined in the bundle).
import terminalHcp4Svg from "../../../docs/images/hcp4-guide/terminal-hcp4.svg?raw";
import terminalPiSvg from "../../../docs/images/hcp4-guide/terminal-pi-only.svg?raw";
import pressStep3Svg from "../../../docs/images/hcp4-guide/press-step3.svg?raw";
import hcp4ActiveSvg from "../../../docs/images/hcp4-guide/hcp4-active.svg?raw";
import piMasterSvg from "../../../docs/images/hcp4-guide/pi-master.svg?raw";

function Figure({ svg, label }: { svg: string; label: string }) {
  return <div className="fc-figure" role="img" aria-label={label} dangerouslySetInnerHTML={{ __html: svg }} />;
}

function MasterStatus({ controller, want }: { controller: Dict; want: "pi" | "hcp4" }) {
  const info = masterInfo(controller);
  const ok = info.who === want;
  return (
    <div className={`fc-live${ok ? " is-ok" : ""}`} aria-live="polite">
      <span className="fc-live-dot" />
      <div>
        <strong>Lige nu: </strong>
        {info.text}
      </div>
    </div>
  );
}

/** Gear per fan for each step, as bars; the nominal step is marked. */
export function StepsView({ steps, nominal, label }: { steps: StepPair[]; nominal: number; label: string }) {
  return (
    <div className="fc-ladder" role="table" aria-label={label}>
      {steps.map(step => (
        <div key={step.level} className={`fc-ladder-row${step.level === nominal ? " is-nominal" : ""}`} role="row">
          <span className="fc-ladder-level" role="rowheader">Trin {step.level}</span>
          <div className="fc-ladder-bars" role="cell">
            <div className="fc-bar supply"><span style={{ width: `${step.supply}%` }} /><em>Indblæsning {step.supply}</em></div>
            <div className="fc-bar extract"><span style={{ width: `${step.extract}%` }} /><em>Udsugning {step.extract}</em></div>
          </div>
        </div>
      ))}
    </div>
  );
}

function LadderView({ supply, extract, offset, maxSupply, maxExtract }: {
  supply: number; extract: number; offset: number; maxSupply?: number; maxExtract?: number;
}) {
  return <StepsView steps={ladder(supply, extract, offset, maxSupply, maxExtract)} nominal={3} label="De fire trin" />;
}

/** Six steps active: ask whether the six-step table should follow the new values (default no). */
function RebuildSix({ on, setOn, supply, extract, offset, maxSupply, maxExtract, disabled }: {
  on: boolean; setOn: (v: boolean) => void; supply: number; extract: number; offset: number;
  maxSupply?: number; maxExtract?: number; disabled: boolean;
}) {
  return (
    <div className="fc-box">
      <p>
        Anlægget kører med 6 trin. Din 6-trins-tabel ændres ikke, medmindre du vælger det her. De 4 trin ovenfor
        gemmes under alle omstændigheder.
      </p>
      <label className="fc-check">
        <input type="checkbox" checked={on} disabled={disabled} onChange={e => setOn(e.target.checked)} />
        <span>Byg også de 6 trin om ud fra de nye tal</span>
      </label>
      {on && (
        <>
          <p className="fc-muted">Sådan bliver de 6 trin. De 4 punkter beholdes, og der lægges et trin ind under og over trin 3, som nu hedder trin 4.</p>
          <StepsView steps={sixFromCommissioning(supply, extract, offset, maxSupply, maxExtract)} nominal={4} label="De seks trin" />
        </>
      )}
    </div>
  );
}

/** The knob number a saved gear came from (gear - 1), when it is one of the printed numbers. */
function knobFromGear(gear: number | null): number | null {
  if (gear === null) return null;
  const knob = gear - KNOB_GEAR_OFFSET;
  return KNOB_VALUES.includes(knob) ? knob : null;
}

function KnobSelect({ label, hint, value, disabled, onChange }: {
  label: string; hint: string; value: number | null; disabled: boolean; onChange: (v: number | null) => void;
}) {
  return (
    <label className="field">
      <span>{label}</span>
      <select value={value === null ? "" : String(value)} disabled={disabled}
        onChange={e => onChange(e.target.value === "" ? null : Number(e.target.value))}>
        <option value="">Vælg tallet</option>
        {KNOB_VALUES.map(v => <option key={v} value={v}>{v}</option>)}
      </select>
      <small>{hint}</small>
    </label>
  );
}

function wholeOrNull(text: string): number | null {
  if (text.trim() === "") return null;
  const value = Number(text.replace(",", "."));
  return Number.isFinite(value) ? value : NaN;
}

export function FanCommissioningGuide({
  controller,
  csrf,
  onUpdated,
  onClose,
  onLater,
}: {
  controller: Dict;
  csrf?: string | null;
  onUpdated: (next?: Dict) => void;
  onClose: () => void;
  onLater: () => void;
}) {
  const info = commissioningInfo(controller);
  const settings = ((controller.fan_steps as Dict | undefined)?.settings ?? {}) as Dict;
  const current = {
    supply: num(settings.supply) ?? 64,
    extract: num(settings.extract) ?? 64,
    offset: num(settings.offset) ?? OFFSET_DEFAULT,
    maxSupply: num(settings.max_supply) ?? 100,
    maxExtract: num(settings.max_extract) ?? 100,
  };
  const [path, setPath] = useState<GuidePath>("start");
  const [index, setIndex] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [showOffsetSteps, setShowOffsetSteps] = useState(false);
  const [rebuildSix, setRebuildSix] = useState(false);
  const sixActive = num(controller.fan_step_count) === 6;
  const [entry, setEntry] = useState<"knobs" | "gears">("knobs");
  const [extractKnob, setExtractKnob] = useState<number | null>(info.pending ? null : knobFromGear(current.extract));
  const [supplyKnob, setSupplyKnob] = useState<number | null>(info.pending ? null : knobFromGear(current.supply));
  const [supplyText, setSupplyText] = useState(info.pending ? "" : String(current.supply));
  const [extractText, setExtractText] = useState(info.pending ? "" : String(current.extract));
  const [offsetText, setOffsetText] = useState(String(info.pending ? OFFSET_DEFAULT : current.offset));

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const steps = GUIDE_STEPS[path];
  const step = steps[Math.min(index, steps.length - 1)];
  const go = (nextPath: GuidePath, nextIndex = 0) => {
    setPath(nextPath);
    setIndex(nextIndex);
    setError(null);
    setSaved(false);
  };
  const move = (delta: 1 | -1) => {
    const next = stepAfter(path, index, delta);
    setPath(next.path);
    setIndex(next.index);
    setError(null);
  };

  const send = async (patch: Dict): Promise<boolean> => {
    setBusy(true);
    setError(null);
    try {
      const next = await postJson<Dict>("/api/controller/config", patch, csrf);
      onUpdated(next);
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const capture = (which: CaptureKey) => void send({ fan_commissioning_capture: which });

  const top = info.captured.step3;
  const topFour = info.captured.step4;
  const busOffset = info.derivedOffset ?? OFFSET_DEFAULT;
  const byKnobs = entry === "knobs";
  const manualSupply = byKnobs ? knobToGear(supplyKnob) : wholeOrNull(supplyText);
  const manualExtract = byKnobs ? knobToGear(extractKnob) : wholeOrNull(extractText);
  const manualOffset = wholeOrNull(offsetText) ?? OFFSET_DEFAULT;
  const knobsMissing = byKnobs && (manualSupply === null || manualExtract === null);
  const manualProblem = knobsMissing ? "Vælg tallet for begge knapper." : manualError(manualSupply, manualExtract, manualOffset);
  const showManualProblem = byKnobs ? !knobsMissing : Boolean(supplyText || extractText);
  const busLine = info.bus.supply !== null && info.bus.extract !== null ? (
    <p className="fc-muted">
      Sidst sendt fra HCP 4: indblæsning {info.bus.supply}, udsugning {info.bus.extract}
      {info.bus.stable !== null ? `, uændret i ${Math.round(info.bus.stable)} sekunder` : ""}.
      {info.bus.waitLeft !== null && info.bus.waitLeft > 0 ? ` Vent ca. ${info.bus.waitLeft} sekunder mere, før du trykker Hent.` : ""}
    </p>
  ) : null;

  let canNext = true;
  if (step.id === "bus-press") canNext = Boolean(top);
  if (step.id === "bus-save" || step.id === "manual-enter") canNext = saved;
  const last = index >= steps.length - 1;

  const body = (() => {
    switch (step.id) {
      case "start":
        return (
          <>
            <p>
              Anlæggets to ventilatorer skal indstilles til netop dit hus. Installatøren gør det på trin 3 med to
              drejeknapper bag på HCP 4-panelet. Når HCP 4 er taget af, kender Pi'en ikke de tal og bruger fabrikkens
              (gear 64 på begge ventilatorer). De passer sjældent, så huset kan få for lidt eller for meget luft.
            </p>
            <p className="fc-muted">
              Pi'en kører nu med trin 3: indblæsning {current.supply}, udsugning {current.extract}, afstand mellem
              trinene {current.offset}{info.pending ? "" : ` (${sourceLabel(info.source)})`}.
            </p>
            <div className="fc-choices">
              <button type="button" className="fc-choice" onClick={() => go("manual")}>
                <strong>A. Skriv tallene ind selv</strong>
                <span>Aflæs de to drejeknapper bag på HCP 4, eller brug tallene fra installatørens mærkat eller rapport.</span>
              </button>
              <button type="button" className="fc-choice" onClick={() => go("bus")}>
                <strong>B. Sæt HCP 4 til midlertidigt, mens Pi'en kører</strong>
                <span>
                  Pi'en henter tallene fra HCP 4 over ledningen. Sidder HCP 4 stadig på, er det nemmest. Er den taget af,
                  sætter du den til i et par minutter.
                </span>
              </button>
              <button type="button" className="fc-choice is-quiet" onClick={() => go("keep")}>
                <strong>Behold de nuværende tal</strong>
                <span>Kun hvis du ved, at de passer. Fabrikkens tal passer sjældent.</span>
              </button>
            </div>
          </>
        );
      case "bus-connect":
        return (
          <>
            <Figure svg={terminalHcp4Svg} label="Den grønne klemme med HCP 4-kablet og Pi'ens adapter" />
            <ol className="fc-steps">
              <li>Sidder HCP 4 stadig på anlægget? Så spring dette over og tryk Næste.</li>
              <li>
                Har HCP 4-kablet et stik? Så sæt det bare i, mens anlægget og Pi'en kører. HCP 4 tager selv over, og
                Pi'en giver plads.
              </li>
              <li>
                Skal løse ledere skrues i den grønne klemme? Sluk først for strømmen til anlægget. Sæt 12V, 0V, D+ og D-
                i hullerne med samme navn, og tænd igen. Pi'ens adapter bliver siddende i D+ og D-.
              </li>
            </ol>
          </>
        );
      case "bus-wait":
        return (
          <>
            <Figure svg={hcp4ActiveSvg} label="HCP 4 styrer, Pi'en lytter" />
            <MasterStatus controller={controller} want="hcp4" />
            <p className="fc-muted">
              Vent, til der står, at HCP 4 styrer anlægget. Det tager som regel under et minut. Sker der ikke noget, så
              tjek ledningerne i klemmen. Pi'en skriver intet til anlægget, så længe HCP 4 styrer.
            </p>
          </>
        );
      case "bus-press":
        return (
          <>
            <Figure svg={pressStep3Svg} label="Tryk på knappen på HCP 4, til lampen for trin 3 lyser" />
            <p>Tryk på knappen, til lampen for trin 3 lyser, vent {CAPTURE_WAIT_S} sekunder, og tryk Hent.</p>
            <p className="fc-muted">
              HCP 4 har én knap, der skifter et trin ad gangen. Den skruer blødt op og ned, så Pi'en tager først tallene,
              når de har ligget stille lidt.
            </p>
            <button type="button" className="btn-primary" disabled={busy} onClick={() => capture("step3")}>
              <Download size={15} /> Hent
            </button>
            {busLine}
            {top && (
              <p className="fc-ok">
                <CheckCircle2 size={15} /> Trin 3 er hentet: indblæsning {top.supply}, udsugning {top.extract}.
              </p>
            )}
            <button type="button" className="btn-ghost fc-link" onClick={() => setShowOffsetSteps(v => !v)}>
              Hent også trin 1, 2 og 4 (anbefales, hvis en HRC 2 har ændret afstanden)
            </button>
            {showOffsetSteps && (
              <div className="fc-box">
                <p>
                  Afstanden mellem trinene er 25 fra fabrikken. Kun en HRC 2 kan ændre den, og den står ikke på HCP 4.
                  Gør det samme for hvert trin: tryk på knappen, til lampen for trinnet lyser, vent {CAPTURE_WAIT_S} sekunder,
                  og tryk Hent trin 2 (eller 1 eller 4). Guiden regner afstanden ud, og et hentet trin 4 bruges, som det er.
                </p>
                <div className="fc-actions">
                  <button type="button" className="btn-secondary btn-sm" disabled={busy} onClick={() => capture("step2")}>Hent trin 2</button>
                  <button type="button" className="btn-secondary btn-sm" disabled={busy} onClick={() => capture("step1")}>Hent trin 1</button>
                  <button type="button" className="btn-secondary btn-sm" disabled={busy} onClick={() => capture("step4")}>Hent trin 4</button>
                </div>
                {(info.captured.step2 || info.captured.step1 || info.captured.step4) && (
                  <p className="fc-muted">
                    {info.captured.step1 && `Trin 1: ${info.captured.step1.supply} / ${info.captured.step1.extract}. `}
                    {info.captured.step2 && `Trin 2: ${info.captured.step2.supply} / ${info.captured.step2.extract}. `}
                    {info.captured.step4 && `Trin 4: ${info.captured.step4.supply} / ${info.captured.step4.extract}. `}
                    {info.derivedOffset !== null && `Afstanden mellem trinene er ${info.derivedOffset}.`}
                  </p>
                )}
              </div>
            )}
            {info.warnings.map(w => (
              <p key={w} className="fc-warn"><AlertTriangle size={15} /> {w}</p>
            ))}
          </>
        );
      case "bus-save":
        return top ? (
          <>
            <p>
              Sådan bliver de fire trin. Trin 3 er hentet fra HCP 4. Afstanden mellem trinene er {busOffset}
              {info.derivedOffset === null ? " (fabrikkens afstand)" : ""}.{" "}
              {topFour
                ? "Trin 4 er hentet fra HCP 4."
                : "På trin 4 kører den højeste ventilator fuld fart, og den anden holder samme forskel som på trin 3."}
            </p>
            <LadderView supply={top.supply} extract={top.extract} offset={busOffset}
              maxSupply={topFour?.supply} maxExtract={topFour?.extract} />
            {info.warnings.map(w => (
              <p key={w} className="fc-warn"><AlertTriangle size={15} /> {w}</p>
            ))}
            {sixActive && (
              <RebuildSix on={rebuildSix} setOn={setRebuildSix} disabled={saved} supply={top.supply} extract={top.extract}
                offset={busOffset} maxSupply={topFour?.supply} maxExtract={topFour?.extract} />
            )}
            {saved ? (
              <p className="fc-ok"><CheckCircle2 size={15} /> Gemt. Pi'en bruger nu husets egne tal.</p>
            ) : (
              <button type="button" className="btn-primary" disabled={busy}
                onClick={async () => setSaved(await send({ fan_commissioning_save: { source: "hcp4_bus", rebuild_six: sixActive && rebuildSix } }))}>
                Gem
              </button>
            )}
          </>
        ) : (
          <p className="fc-warn"><AlertTriangle size={15} /> Hent trin 3 fra HCP 4 først.</p>
        );
      case "bus-disconnect":
        return (
          <>
            <Figure svg={terminalPiSvg} label="Den grønne klemme med kun Pi'ens adapter" />
            <ol className="fc-steps">
              <li>Har HCP 4-kablet et stik? Så træk det bare ud, mens anlægget kører.</li>
              <li>
                Sidder HCP 4 med løse ledere i den grønne klemme? Sluk først for strømmen, skru HCP 4's ledere ud, og
                tænd igen. Pi'ens adapter i D+ og D- bliver siddende.
              </li>
            </ol>
            <p className="fc-muted">
              Bliver HCP 4 siddende, skiftes den og Pi'en til at styre. Derfor skal den af igen.
            </p>
          </>
        );
      case "bus-check":
        return (
          <>
            <Figure svg={piMasterSvg} label="Pi'en styrer igen" />
            <MasterStatus controller={controller} want="pi" />
            <p className="fc-muted">
              Pi'en tager over, når HCP 4 har været stille lidt tid. Det tager normalt under et halvt minut, efter at
              HCP 4 er taget af.
            </p>
          </>
        );
      case "manual-enter":
        return (
          <>
            <p>
              Drejeknapperne sidder bag på HCP 4 under en mærkat med pile. Venstre knap er udsugning, højre knap er
              indblæsning. Aflæs tallet, som pilen på hver knap peger på, og vælg det samme tal herunder.
            </p>
            <div className="fc-knobs">
              <Hcp4RearIllustration extract={byKnobs ? extractKnob : null} supply={byKnobs ? supplyKnob : null} />
              <div className="fc-fields">
                {byKnobs ? (
                  <>
                    <KnobSelect label="Udsugning (venstre knap)" hint="Exhaust / Udblæsning på mærkaten" value={extractKnob}
                      disabled={saved} onChange={setExtractKnob} />
                    <KnobSelect label="Indblæsning (højre knap)" hint="Supply på mærkaten" value={supplyKnob}
                      disabled={saved} onChange={setSupplyKnob} />
                  </>
                ) : (
                  <>
                    <label className="field">
                      <span>Udsugning, gear på trin 3 ({NOMINAL_RANGE[0]} til {NOMINAL_RANGE[1]})</span>
                      <input type="number" inputMode="numeric" min={NOMINAL_RANGE[0]} max={NOMINAL_RANGE[1]} step={1}
                        value={extractText} disabled={saved} onChange={e => setExtractText(e.target.value)} />
                    </label>
                    <label className="field">
                      <span>Indblæsning, gear på trin 3 ({NOMINAL_RANGE[0]} til {NOMINAL_RANGE[1]})</span>
                      <input type="number" inputMode="numeric" min={NOMINAL_RANGE[0]} max={NOMINAL_RANGE[1]} step={1}
                        value={supplyText} disabled={saved} onChange={e => setSupplyText(e.target.value)} />
                    </label>
                  </>
                )}
                <label className="field">
                  <span>Afstand mellem trinene ({OFFSET_RANGE[0]} til {OFFSET_RANGE[1]})</span>
                  <input type="number" inputMode="numeric" min={OFFSET_RANGE[0]} max={OFFSET_RANGE[1]} step={1}
                    value={offsetText} disabled={saved} onChange={e => setOffsetText(e.target.value)} />
                  <small>
                    Står ikke på HCP 4. Fra fabrikken er den 25. Er den ændret med en HRC 2, så hent den fra HCP 4 i stedet.
                  </small>
                </label>
              </div>
            </div>
            {byKnobs && (
              <p className="fc-muted">
                HCP 4 sender tallet ved knappen plus 1 til anlægget, fx bliver 73 til gear 74. Det er målt på ét panel.
              </p>
            )}
            {manualProblem ? (
              showManualProblem && <p className="fc-warn"><AlertTriangle size={15} /> {manualProblem}</p>
            ) : (
              <>
                <p className="fc-muted">
                  Sådan bliver de fire trin. På trin 4 kører den højeste ventilator fuld fart, og den anden holder samme
                  forskel som på trin 3.
                </p>
                <LadderView supply={manualSupply as number} extract={manualExtract as number} offset={manualOffset} />
              </>
            )}
            {sixActive && !manualProblem && (
              <RebuildSix on={rebuildSix} setOn={setRebuildSix} disabled={saved} supply={manualSupply as number}
                extract={manualExtract as number} offset={manualOffset} />
            )}
            {saved ? (
              <p className="fc-ok"><CheckCircle2 size={15} /> Gemt. Pi'en bruger nu husets egne tal.</p>
            ) : (
              <button type="button" className="btn-primary" disabled={busy || Boolean(manualProblem)}
                onClick={async () => setSaved(await send({
                  fan_commissioning_save: byKnobs
                    ? {
                      source: "manual", input: "knobs", supply_knob: supplyKnob, extract_knob: extractKnob,
                      offset: manualOffset, rebuild_six: sixActive && rebuildSix,
                    }
                    : {
                      source: "manual", supply: manualSupply, extract: manualExtract, offset: manualOffset,
                      rebuild_six: sixActive && rebuildSix,
                    },
                }))}>
                Gem
              </button>
            )}
            {!saved && (
              <button type="button" className="btn-ghost fc-link" onClick={() => setEntry(byKnobs ? "gears" : "knobs")}>
                {byKnobs ? "Har du gear-tallene fra en rapport i stedet? Skriv dem her." : "Aflæs drejeknapperne i stedet."}
              </button>
            )}
            <button type="button" className="btn-ghost fc-link" onClick={() => go("bus")}>
              Kan du ikke se knapperne? Sæt HCP 4 til midlertidigt i stedet.
            </button>
          </>
        );
      case "manual-done":
        return (
          <>
            <p className="fc-ok"><CheckCircle2 size={15} /> Husets 4 trin er nu:</p>
            <LadderView supply={current.supply} extract={current.extract} offset={current.offset}
              maxSupply={current.maxSupply} maxExtract={current.maxExtract} />
            <p>
              Sidder HCP 4 stadig på RS485-ledningen? Så tag den af. Med stik trækker du det bare ud, mens anlægget kører.
              Sidder den med løse ledere i den grønne klemme, så sluk først for strømmen. Pi'ens adapter bliver siddende.
            </p>
            <MasterStatus controller={controller} want="pi" />
          </>
        );
      case "keep":
        return !saved ? (
          <>
            <p className="fc-warn">
              <AlertTriangle size={15} /> Fabrikkens tal (gear 64 på begge ventilatorer) passer sjældent til et hus. Behold
              kun tallene, hvis du ved, at de er rigtige, fx fordi du selv har indstillet trinene.
            </p>
            <LadderView supply={current.supply} extract={current.extract} offset={current.offset}
              maxSupply={current.maxSupply} maxExtract={current.maxExtract} />
            <button type="button" className="btn-secondary" disabled={busy}
              onClick={async () => setSaved(await send({ fan_commissioning_save: { source: "confirmed_current" } }))}>
              Behold de nuværende tal
            </button>
          </>
        ) : (
          <p className="fc-ok"><CheckCircle2 size={15} /> De nuværende tal er beholdt.</p>
        );
      default:
        return null;
    }
  })();

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="fc-guide-title">
      <div className="modal-card fc-guide">
        <div className="modal-card-head">
          <h3 id="fc-guide-title">Husets indregulering</h3>
          <button type="button" className="btn-ghost btn-sm" onClick={onClose} aria-label="Luk">
            <X size={16} />
          </button>
        </div>
        {path !== "start" && (
          <div className="fc-progress">
            <span>
              Trin {index + 1} af {steps.length}: {step.title}
            </span>
            <div className="fc-dots" aria-hidden="true">
              {steps.map((s, i) => <i key={s.id} className={i <= index ? "on" : ""} />)}
            </div>
          </div>
        )}
        <div className="fc-body">{body}</div>
        {error && <p className="fc-warn" role="alert"><AlertTriangle size={15} /> {error}</p>}
        <div className="fc-nav">
          {path !== "start" && (
            <button type="button" className="btn-secondary" onClick={() => move(-1)} disabled={busy}>
              <ArrowLeft size={15} /> Tilbage
            </button>
          )}
          {path !== "start" && !last && (
            <button type="button" className="btn-primary" onClick={() => move(1)} disabled={busy || !canNext}>
              Næste <ArrowRight size={15} />
            </button>
          )}
          {path !== "start" && last && (path !== "keep" || saved) && (
            <button type="button" className="btn-primary" onClick={onClose}>Færdig</button>
          )}
        </div>
        {info.pending && (
          <button type="button" className="btn-ghost fc-link" onClick={onLater}>
            Jeg skriver tallene ind senere
          </button>
        )}
      </div>
    </div>
  );
}

/** The row on Opsætning › Luftbalance & indregulering: status, and the button that opens the guide again. */
export function FanCommissioningRow({ controller, allowed, onOpen }: { controller: Dict; allowed: boolean; onOpen: () => void }) {
  const info = commissioningInfo(controller);
  if (!info.known) return null;
  return (
    <div className={`fc-row${info.pending ? " is-pending" : ""}`}>
      <div>
        <strong>{info.pending ? "Husets indregulering mangler" : "Husets indregulering"}</strong>
        <span>{info.text}</span>
        {!allowed && info.pending && <span>Bed en administrator om at åbne guiden.</span>}
      </div>
      {allowed && (
        <button type="button" className={info.pending ? "btn-primary btn-sm" : "btn-secondary btn-sm"} onClick={onOpen}>
          Åbn guiden
        </button>
      )}
    </div>
  );
}
