import { useState } from "react";
import { postJson } from "../api";
import { balanceCalibrationInfo, fmt, type CalibrationPoint, type CalibrationReport, type Dict } from "../types";

/**
 * "Kalibrér balance" (1.14.0-beta.34): finder kanalforholdet ud fra temperaturerne i veksleren.
 * Vises kun når det er koldt nok udenfor, mens en kørsel er i gang, eller når et resultat ikke er brugt.
 */
export function BalanceCalibrationCard({
  controller,
  csrf,
  onUpdated,
}: {
  controller: Dict;
  csrf?: string | null;
  onUpdated: (next?: Dict) => void;
}) {
  const info = balanceCalibrationInfo(controller);
  const raw = (controller.balance_calibration ?? {}) as Dict;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!info.visible) return null;

  const send = async (patch: Dict) => {
    setBusy(true);
    setError("");
    try {
      onUpdated(await postJson<Dict>("/api/controller/config", patch, csrf));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kunne ikke sende besked til styringen");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fc-box bal-cal" data-testid="balance-calibration">
      <div style={{ display: "flex", justifyContent: "space-between", gap: 10, flexWrap: "wrap", alignItems: "baseline" }}>
        <strong style={{ fontSize: "0.92rem" }}>Kalibrér balance</strong>
        {info.running && <span className="bal-cal-status">{info.statusText}</span>}
      </div>
      <p className="bal-cal-help">
        Styringen flytter indblæsningen lidt op og ned og ser, hvornår luften ind og luften ud bliver varmet og
        kølet lige meget. Så er der lige meget luft begge veje. {info.durationText}
      </p>

      {info.running && (
        <>
          <div className="bal-cal-bar" role="progressbar" aria-valuemin={0} aria-valuemax={100}
            aria-valuenow={Math.round(info.progress * 100)}>
            <span style={{ width: `${Math.max(4, info.progress * 100)}%` }} />
          </div>
          <div className="bal-cal-live">
            <div><span>Luft ind opvarmes</span><strong>{info.epsIn !== null ? `${fmt(info.epsIn, 1)} %` : "—"}</strong></div>
            <div><span>Luft ud afkøles</span><strong>{info.epsOut !== null ? `${fmt(info.epsOut, 1)} %` : "—"}</strong></div>
          </div>
          {info.condensing && (
            <div className="bal-cal-note">Der dannes kondensvand i veksleren lige nu; det regnes der med.</div>
          )}
        </>
      )}

      {info.points.length > 0 && (
        <CalibrationChart points={info.points} line={info.running ? null : info.line} zeroX={info.running ? null : info.zeroX} />
      )}

      {!info.running && info.report && <CalibrationReportView report={info.report} />}
      {!info.running && !info.report && info.statusText && <div className="bal-cal-result">{info.statusText}</div>}

      <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
        {info.running ? (
          <button type="button" className="btn-secondary" disabled={busy}
            onClick={() => send({ balance_calibration_action: "stop" })}>Stop</button>
        ) : info.canStart ? (
          <button type="button" className="btn-secondary" disabled={busy}
            onClick={() => send({ balance_calibration_action: "start" })}>Kalibrér balance nu</button>
        ) : null}
        {!info.running && info.canApply && (
          <button type="button" className={info.report?.fixWarning ? "btn-secondary" : "btn-primary"} disabled={busy}
            onClick={() => send({ balance_calibration_action: "apply" })}>
            {info.report?.kind === "possible_fault" ? "Ret det alligevel" : "Ret det"}
          </button>
        )}
        {!info.running && info.canUndo && (
          <button type="button" className="btn-secondary" disabled={busy}
            onClick={() => send({ balance_calibration_action: "undo" })}>Fortryd</button>
        )}
        {!info.running && info.report && (
          <button type="button" className="btn-ghost" disabled={busy}
            onClick={() => send({ balance_calibration_action: "dismiss" })}>Luk rapporten</button>
        )}
      </div>
      {error && <div className="bal-cal-error">{error}</div>}

      <label className="fc-check">
        <input type="checkbox" disabled={busy} checked={raw.monthly === true}
          onChange={e => send({ balance_calibration_monthly: e.target.checked })} />
        <span>Kør selv en gang om måneden om natten, når det er koldt nok</span>
      </label>
      {raw.monthly === true && (
        <label className="fc-check">
          <input type="checkbox" disabled={busy} checked={raw.auto_apply === true}
            onChange={e => send({ balance_calibration_auto_apply: e.target.checked })} />
          <span>Brug resultatet af sig selv, når sikkerheden er høj</span>
        </label>
      )}
    </div>
  );
}

/** Målepunkterne (forskel mellem luft ud og luft ind) mod indblæsningen, med linjen og balancepunktet. */
function CalibrationChart({ points, line, zeroX }: {
  points: CalibrationPoint[];
  line: { slope: number; intercept: number } | null;
  zeroX: number | null;
}) {
  const W = 320, H = 150, L = 34, R = 10, T = 10, B = 26;
  const xs = points.map(p => p.x).concat(zeroX !== null ? [zeroX] : []);
  const ds = points.map(p => p.d).concat([0]);
  let x0 = Math.min(...xs), x1 = Math.max(...xs);
  if (x1 - x0 < 0.02) { x0 -= 0.01; x1 += 0.01; }
  const padX = (x1 - x0) * 0.08;
  x0 -= padX; x1 += padX;
  let d0 = Math.min(...ds), d1 = Math.max(...ds);
  if (d1 - d0 < 1) { d0 -= 0.5; d1 += 0.5; }
  const padD = (d1 - d0) * 0.12;
  d0 -= padD; d1 += padD;
  const sx = (x: number) => L + ((x - x0) / (x1 - x0)) * (W - L - R);
  const sy = (d: number) => T + (1 - (d - d0) / (d1 - d0)) * (H - T - B);
  const zeroY = sy(0);
  return (
    <figure className="bal-cal-chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img"
        aria-label="Forskel mellem luft ud og luft ind ved hver indblæsning">
        <line x1={L} x2={W - R} y1={zeroY} y2={zeroY} className="bal-cal-axis" />
        <text x={L - 4} y={zeroY + 3} textAnchor="end" className="bal-cal-tick">0</text>
        <text x={L - 4} y={T + 8} textAnchor="end" className="bal-cal-tick">{fmt(d1, 0)}</text>
        <text x={L} y={H - 8} className="bal-cal-tick">mindre luft ind</text>
        <text x={W - R} y={H - 8} textAnchor="end" className="bal-cal-tick">mere luft ind</text>
        {line && (
          <line x1={sx(x0)} y1={sy(line.intercept + line.slope * x0)} x2={sx(x1)} y2={sy(line.intercept + line.slope * x1)}
            className="bal-cal-line" />
        )}
        {points.map((p, i) => (
          <circle key={i} cx={sx(p.x)} cy={sy(p.d)} r={4.5} className={p.steady ? "bal-cal-dot" : "bal-cal-dot unsteady"}>
            <title>{`Indblæsning ${p.supply ?? "?"} %: luft ud ${fmt(p.d, 1)} %-point mere end luft ind`}</title>
          </circle>
        ))}
        {zeroX !== null && (
          <g>
            <circle cx={sx(zeroX)} cy={zeroY} r={5.5} className="bal-cal-zero" />
            <title>Her er der lige meget luft begge veje</title>
          </g>
        )}
      </svg>
      <figcaption>Punkterne: hvor meget mere luften ud køles end luften ind varmes. Hvor linjen rammer 0, er der lige meget luft begge veje.</figcaption>
    </figure>
  );
}

/** Rapporten efter en kørsel: kun justering, mulig fejl eller intet resultat, med før/efter for normaltrinnet. */
function CalibrationReportView({ report }: { report: CalibrationReport }) {
  const when = report.createdAt
    ? new Date(report.createdAt * 1000).toLocaleString("da-DK", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })
    : null;
  return (
    <div className={`bal-cal-report ${report.kind}`} data-testid="balance-calibration-report">
      <div className="bal-cal-report-head">
        <strong>{report.title}</strong>
        {when && <span>{when}</span>}
      </div>
      <p>{report.conclusion}</p>
      {(report.ratioOld !== null || report.ratioMeasured !== null) && (
        <div className="bal-cal-compare">
          <div><span>Forhold nu</span><strong>{report.ratioOld !== null ? fmt(report.ratioOld, 2) : "—"}</strong></div>
          <div><span>Målt</span><strong>{report.ratioMeasured !== null ? fmt(report.ratioMeasured, 2) : "—"}</strong></div>
          {report.before && (
            <div><span>Trin {report.level ?? ""} ind nu</span>
              <strong>{report.before.supplyPercent ?? "—"} %{report.before.supplyM3h !== null ? ` · ${fmt(report.before.supplyM3h, 0)} m³/h` : ""}</strong></div>
          )}
          {report.after && report.fixAllowed && (
            <div><span>Efter rettelsen</span>
              <strong>{report.after.supplyPercent ?? "—"} %{report.after.supplyM3h !== null ? ` · ${fmt(report.after.supplyM3h, 0)} m³/h` : ""}</strong></div>
          )}
        </div>
      )}
      {report.findings.map((finding, i) => (
        <div key={i} className="bal-cal-finding">
          <div className="bal-cal-seen">{finding.seen}</div>
          {finding.causes.length > 0 && (
            <>
              <div className="bal-cal-sub">Det kan skyldes (mest sandsynligt først):</div>
              <ol>{finding.causes.map((cause, j) => <li key={j}>{cause}</li>)}</ol>
            </>
          )}
          {finding.check && <div className="bal-cal-sub">Sådan finder du ud af det: {finding.check}</div>}
        </div>
      ))}
      {report.notes.map((note, i) => <div key={i} className="bal-cal-note">{note}</div>)}
      {report.airflowText && <div className="bal-cal-note">{report.airflowText}</div>}
      {report.fixWarning && <div className="bal-cal-warning" role="alert">{report.fixWarning}</div>}
      {report.checklist.length > 0 && (
        <details className="bal-cal-check">
          <summary>Tegn på over- eller undertryk, du selv kan se efter</summary>
          <ul>{report.checklist.map((line, i) => <li key={i}>{line}</li>)}</ul>
        </details>
      )}
      <div className="bal-cal-method">{report.methodNote}</div>
    </div>
  );
}
