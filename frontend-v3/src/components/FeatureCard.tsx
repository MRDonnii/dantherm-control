import { useId, useState, type ReactNode } from "react";

export type ChipTone = "ok" | "warn" | "bad" | "info" | "off";
export type IconTone = "blue" | "teal" | "purple" | "amber" | "red";

/** Lille statusmærke til højre i et korts overskrift. */
export function StatusChip({ tone = "off", children }: { tone?: ChipTone; children: ReactNode }) {
  return <span className={`status-badge${tone === "off" ? "" : ` is-${tone}`}`}>{children}</span>;
}

/** Fælles overskrift: ikon, titel, én linjes forklaring og (til højre) status og knapper. */
export function CardHeader({
  icon,
  title,
  description,
  tone = "blue",
  side,
}: {
  icon: ReactNode;
  title: ReactNode;
  description?: ReactNode;
  tone?: IconTone;
  side?: ReactNode;
}) {
  return (
    <div className="s-card-head card-head">
      <div className="card-head-main">
        <div className={`card-icon tone-${tone}`} aria-hidden="true">
          {icon}
        </div>
        <div>
          <h2>{title}</h2>
          {description && <p>{description}</p>}
        </div>
      </div>
      {side && <div className="card-head-side">{side}</div>}
    </div>
  );
}

/** Tænd/sluk-kontakt. */
export function Toggle({
  checked,
  onChange,
  label,
  disabled,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
  disabled?: boolean;
}) {
  return (
    <label className="toggle" title={label}>
      <input
        type="checkbox"
        role="switch"
        aria-label={label}
        checked={checked}
        disabled={disabled}
        onChange={e => onChange(e.target.checked)}
      />
      <span className="toggle-track" aria-hidden="true">
        <span className="toggle-thumb" />
      </span>
    </label>
  );
}

/**
 * Et kort for en funktion, der kan slås til og fra. Kontakten sidder i
 * overskriften og styrer præcis det samme felt som før (kladde + gem-knap eller
 * straks). Er funktionen slået fra, foldes indholdet sammen til én dæmpet linje;
 * værdierne bevares. "Vis indstillinger" folder dem ud igen (kun her på siden,
 * kontakten ændres ikke), så man fx kan gøre en ugeplan klar, før den slås til.
 */
export function FeatureCard({
  id,
  icon,
  title,
  description,
  tone,
  enabled,
  onToggle,
  toggleDisabled,
  status,
  offHint,
  offContent,
  before,
  after,
  actions,
  children,
}: {
  id?: string;
  icon: ReactNode;
  title: string;
  description?: ReactNode;
  tone?: IconTone;
  enabled: boolean;
  /** Uden onToggle vises ingen kontakt (fx når funktionen ikke kan bruges). */
  onToggle?: (next: boolean) => void;
  toggleDisabled?: boolean;
  /** Statusmærket; uden vises "Til", når funktionen er slået til. */
  status?: ReactNode;
  /** Kort forklaring efter "Slået fra". */
  offHint?: string;
  /** Erstatter linjen "Slået fra", når funktionen er slået fra. */
  offContent?: ReactNode;
  /** Vises altid, før indholdet. */
  before?: ReactNode;
  /** Vises altid, efter indholdet. */
  after?: ReactNode;
  /** Knapper nederst (fx Gem), vises altid. */
  actions?: ReactNode;
  children?: ReactNode;
}) {
  const chip = status ?? (enabled ? <StatusChip tone="ok">Til</StatusChip> : null);
  const [showOff, setShowOff] = useState(false);
  const bodyId = useId();
  const hasBody = Boolean(children);
  return (
    <article id={id} className={`s-card feature-card${enabled ? "" : " is-off"}`}>
      <CardHeader
        icon={icon}
        title={title}
        description={description}
        tone={tone}
        side={
          chip || onToggle ? (
            <>
              {chip}
              {onToggle && (
                <Toggle
                  checked={enabled}
                  onChange={next => {
                    setShowOff(false);
                    onToggle(next);
                  }}
                  disabled={toggleDisabled}
                  label={`${title}: ${enabled ? "slå fra" : "slå til"}`}
                />
              )}
            </>
          ) : undefined
        }
      />
      {before}
      {enabled ? (
        children && <div className="feature-body">{children}</div>
      ) : (
        offContent ?? (
          <>
            <div className={`feature-off${hasBody ? " has-more" : ""}`}>
              <span>
                <strong>Slået fra</strong>
                {offHint && <span> · {offHint}</span>}
              </span>
              {hasBody && (
                <button
                  type="button"
                  className="feature-off-more"
                  aria-expanded={showOff}
                  aria-controls={bodyId}
                  onClick={() => setShowOff(v => !v)}
                >
                  {showOff ? "Skjul indstillinger" : "Vis indstillinger"}
                </button>
              )}
            </div>
            {hasBody && showOff && (
              <div className="feature-body is-preview" id={bodyId}>
                <p className="muted small feature-preview-note">
                  Du kan rette indstillingerne nu. De bruges først, når funktionen er slået til.
                </p>
                {children}
              </div>
            )}
          </>
        )
      )}
      {after}
      {actions && <div className="feature-actions">{actions}</div>}
    </article>
  );
}

/** Lille overskrift mellem grupper af kort. */
export function SectionHeading({ children }: { children: ReactNode }) {
  return <h2 className="section-heading">{children}</h2>;
}
