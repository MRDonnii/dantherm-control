import { useEffect, useRef, useState } from "react";
import { AlertTriangle, ChevronDown } from "lucide-react";
import { valveDetailRows, valveDetailsOpenNext, type Dict, type ValveInfo } from "../types";

const COLLAPSED_KEY = "dantherm-v3-valve-details-closed";

function userClosedThisSession(): boolean {
  try {
    return window.sessionStorage.getItem(COLLAPSED_KEY) === "1";
  } catch {
    return false;
  }
}

function rememberClosed(closed: boolean): void {
  try {
    if (closed) window.sessionStorage.setItem(COLLAPSED_KEY, "1");
    else window.sessionStorage.removeItem(COLLAPSED_KEY);
  } catch {
    // privat tilstand uden sessionStorage: så husker vi det bare ikke
  }
}

/** HAC1 har overtaget, selv om Shelly'en er sat op: rolig, men tydelig advarsel med grunden. */
export function ValveTakeoverNotice({ info, compact = false }: { info: ValveInfo; compact?: boolean }) {
  const t = info.takeover;
  if (!t) return null;
  return (
    <div className={`valve-takeover valve-takeover--${t.state}${compact ? " valve-takeover--compact" : ""}`} role="status">
      <AlertTriangle size={compact ? 15 : 17} aria-hidden="true" />
      <div>
        <strong>{t.headline}</strong>
        {t.hint && <span>{t.hint}</span>}
      </div>
    </div>
  );
}

/**
 * Den udvidede visning af, hvad Shelly'en gør (åbning, varmestød, hvorfor, relæ, forbindelse).
 * Åbner af sig selv, når Shelly'en begynder at styre, medmindre brugeren selv har lukket den i denne session.
 */
export function ValveDetails({ info, controller, compact = false }: { info: ValveInfo; controller: Dict; compact?: boolean }) {
  const drives = info.controller === "shelly";
  const [open, setOpen] = useState(() => drives && !userClosedThisSession());
  const prevDrives = useRef(drives);
  useEffect(() => {
    setOpen(o => valveDetailsOpenNext(prevDrives.current, drives, o, userClosedThisSession()));
    prevDrives.current = drives;
  }, [drives]);

  const rows = valveDetailRows(info, controller);
  if (rows.length === 0) return null;
  const toggle = () => {
    const next = !open;
    if (drives) rememberClosed(!next);
    setOpen(next);
  };
  return (
    <div className={`valve-details${open ? " is-open" : ""}${compact ? " valve-details--compact" : ""}`}>
      <button type="button" className="valve-details__toggle" aria-expanded={open} onClick={toggle}>
        <span>{drives ? "Det gør Shelly'en lige nu" : "Shelly'en · detaljer"}</span>
        <ChevronDown size={16} aria-hidden="true" />
      </button>
      {open && (
        <dl className="valve-details__grid tabular">
          {rows.map(r => (
            <div key={r.label} className={r.bad ? "is-bad" : undefined}>
              <dt>{r.label}</dt>
              <dd>{r.value}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}
