import { fmtValve, valveHeadline, valveSubline, type ValveInfo } from "../types";

/**
 * Eftervarmeventilen som én rolig måler: hvem der styrer, ét stort tal og én zoomet bjælke (0–30 % osv.),
 * så 11–16 % kan læses. Under korte varmestød vises båndet low–high og "lige nu"-prikken.
 */
export function ValveGauge({
  info,
  compact = false,
  dock = false,
  note = null,
}: {
  info: ValveInfo;
  compact?: boolean;
  /** Indlejret i Styring-panelet: ingen ramme og ingen "hvem styrer"-chip (står i overskriften), ingen advarsel (vises over). */
  dock?: boolean;
  /** Kort note under bjælken (kun dock). */
  note?: string | null;
}) {
  const { controller, effective, pulse, zTop } = info;
  const starting = controller === "starting";
  const hac1 = controller === "hac1";
  const takeover = info.takeover;
  const chip =
    controller === "shelly" ? "Shelly styrer" : starting ? "Shelly tager over" : takeover ? "HAC1 har overtaget" : "HAC1 styrer";
  const pos = (v: number) => `${Math.max(0, Math.min(100, (v / zTop) * 100))}%`;
  const step = zTop <= 30 ? 5 : 10;
  const ticks: number[] = [];
  for (let t = 0; t <= zTop + 0.001; t += step) ticks.push(t);
  const labelStep = zTop <= 60 ? 10 : 20;
  const subline = dock ? (starting ? valveSubline(info) : null) : valveSubline(info);
  const showNow = pulse !== null && info.actual !== null;

  return (
    <div
      className={`valve-gauge valve-gauge--${controller}${takeover ? " valve-gauge--takeover" : ""}${compact ? " valve-gauge--compact" : ""}${dock ? " valve-gauge--dock" : ""}`}
      role="group"
      aria-label={`Ventilåbning. ${chip}. ${valveHeadline(info)}`}
    >
      {!dock && (
        <div className="valve-gauge__head">
          <span className="valve-gauge__label">Ventilåbning</span>
          <span className="valve-gauge__chip">
            <span className="valve-gauge__dot" aria-hidden="true" />
            {chip}
          </span>
        </div>
      )}
      <div className="valve-gauge__headline tabular">{valveHeadline(info)}</div>
      {subline && <div className="valve-gauge__sub">{subline}</div>}
      {takeover && !dock && (
        <div className="valve-gauge__sub valve-gauge__warn">
          {takeover.headline}
          {takeover.hint ? `. ${takeover.hint}.` : ""}
        </div>
      )}

      <div className="valve-gauge__scale">
        <div className={`valve-gauge__bar${starting ? " is-empty" : ""}`}>
          {!starting && effective !== null && <div className="valve-gauge__fill" style={{ width: pos(effective) }} />}
          {pulse && (
            <div
              className="valve-gauge__band"
              style={{ left: pos(pulse.low), width: `calc(${pos(pulse.high)} - ${pos(pulse.low)})` }}
            />
          )}
          {!starting &&
            ticks.slice(1, -1).map(t => (
              <span key={t} className={`valve-gauge__tick${hac1 ? " is-hac1" : ""}`} style={{ left: pos(t) }} />
            ))}
          {!starting && effective !== null && <span className="valve-gauge__marker" style={{ left: pos(effective) }} />}
          {showNow && <span className="valve-gauge__now" style={{ left: pos(info.actual as number) }} />}
        </div>
        <div className="valve-gauge__ticks tabular" aria-hidden="true">
          {ticks
            .filter(t => t % labelStep === 0 || t === zTop)
            .map(t => (
              <span key={t} className={t === zTop ? "is-end" : t === 0 ? "is-start" : undefined} style={{ left: pos(t) }}>
                {t.toLocaleString("da-DK")} %{t === zTop && zTop < 100 && <em className="valve-gauge__of"> af 100 %</em>}
              </span>
            ))}
        </div>
      </div>

      {pulse && effective !== null && (
        <div className="valve-gauge__legend tabular">
          <span><i className="lg-fill" />virker som {fmtValve(effective)}</span>
          <span><i className="lg-band" />skifter {Math.round(pulse.low)}–{Math.round(pulse.high)} %</span>
          {showNow && <span><i className="lg-now" />lige nu {fmtValve(info.actual, true)}</span>}
        </div>
      )}
      {dock && note && <div className="valve-gauge__note tabular">{note}</div>}
    </div>
  );
}
