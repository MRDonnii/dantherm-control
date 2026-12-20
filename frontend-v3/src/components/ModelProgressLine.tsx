import { modelProgress, modelProgressDetail, type Dict } from "../types";

const TONE: Record<string, string> = {
  blue: "var(--accent-blue)",
  teal: "var(--accent-teal)",
  amber: "var(--accent-amber)",
  muted: "var(--text-muted)",
};

interface ModelProgressLineProps {
  controller: Dict;
  /** Tryk åbner detaljerne (Opsætning › Eftervarme & ventil). */
  onOpen?: () => void;
  /** Hele linjen uden afkortning (detaljevisningen). */
  full?: boolean;
}

/** Om eftervarmens model lærer, og hvor langt den er (1.14.0-beta.23): én linje og en tynd bjælke, mens den lærer. */
export function ModelProgressLine({ controller, onOpen, full = false }: ModelProgressLineProps) {
  const info = modelProgress(controller);
  if (!info.state) return null;
  const color = TONE[info.tone];
  const learning = info.state === "learning";
  const detail = modelProgressDetail(info);
  const label = learning && info.percent !== null ? `${info.word} ${info.percent} %` : info.word;
  const body = (
    <>
      <div
        style={{
          display: "flex",
          alignItems: "baseline",
          gap: "6px",
          minWidth: 0,
          maxWidth: "100%",
          fontSize: full ? "0.8rem" : "0.74rem",
          lineHeight: 1.3,
        }}
      >
        <span className="tabular" style={{ color, fontWeight: 650, flex: "0 0 auto" }}>
          {label}
        </span>
        {detail && (
          <span
            style={{
              color: "var(--text-secondary)",
              minWidth: 0,
              // Hele teksten ombrydes (1.14.0-beta.33). Før blev den skåret til to linjer; en linje med
              // nowrap gjorde siden bredere end mobilen i Safari (1.14.0-beta.26), derfor overflowWrap.
              overflowWrap: "anywhere" as const,
              whiteSpace: "normal" as const,
            }}
          >
            {detail}
          </span>
        )}
      </div>
      {learning && info.percent !== null && (
        <div
          role="progressbar"
          aria-label="Eftervarmens model lærer"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={info.percent}
          style={{ height: "3px", borderRadius: "2px", background: "var(--border-subtle)", overflow: "hidden" }}
        >
          <div
            style={{
              width: `${info.percent}%`,
              height: "100%",
              background: color,
              borderRadius: "2px",
              transition: "width 0.6s ease",
            }}
          />
        </div>
      )}
    </>
  );
  const style = {
    display: "flex",
    flexDirection: "column" as const,
    gap: "4px",
    width: "100%",
    minWidth: 0,
    textAlign: "left" as const,
  };
  if (!onOpen) {
    return (
      <div style={style} title={info.text ?? undefined}>
        {body}
      </div>
    );
  }
  return (
    <button
      type="button"
      onClick={onOpen}
      title={`${info.text ?? ""}\nTryk for detaljer`}
      style={{ ...style, background: "none", border: 0, padding: 0, margin: 0, cursor: "pointer", font: "inherit" }}
    >
      {body}
    </button>
  );
}
