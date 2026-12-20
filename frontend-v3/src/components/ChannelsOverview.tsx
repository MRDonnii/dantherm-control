import { Globe, Mail, RefreshCw, Smartphone } from "lucide-react";
import type { ReactNode } from "react";
import { STEP_TONES, mailChannel, pushChannel, type ChannelInfo, type MailSettings, type PushStatus } from "../channels";
import { StatusChip } from "./FeatureCard";

function ChannelTile({
  icon,
  name,
  info,
  link,
  extra,
}: {
  icon: ReactNode;
  name: string;
  info: ChannelInfo;
  link: ReactNode;
  extra?: ReactNode;
}) {
  return (
    <div className="channel-tile">
      <div className="channel-tile-head">
        <span className="channel-tile-name">
          {icon} {name}
        </span>
        <StatusChip tone={STEP_TONES[info.state]}>{info.label}</StatusChip>
      </div>
      {info.rows.length > 0 && (
        <div className="kv-list">
          {info.rows.map(row => (
            <div className="kv-row" key={row.label}>
              <span>{row.label}</span>
              <strong>{row.value}</strong>
            </div>
          ))}
        </div>
      )}
      {extra}
      <div className="channel-tile-actions">{link}</div>
    </div>
  );
}

/**
 * "Kanaler" øverst på Beskeder: hvor alarmerne bliver sendt hen. Kun læsning;
 * E-mail vises kun for dem, der må se mailindstillingerne.
 */
export function ChannelsOverview({
  push,
  mail,
  pushFailed = false,
  mailFailed = false,
  retrying = false,
  onRetry,
  showMail,
  secure,
  canOpenRemote,
  onOpenTab,
  onOpenRemote,
}: {
  push: PushStatus | null;
  mail: MailSettings | null;
  /** Push-status kunne ikke hentes. */
  pushFailed?: boolean;
  /** Mailindstillingerne kunne ikke hentes. */
  mailFailed?: boolean;
  retrying?: boolean;
  onRetry?: () => void;
  showMail: boolean;
  /** Siden er åbnet over HTTPS (krav for push). */
  secure: boolean;
  /** Brugeren må åbne Adgang › Fjernadgang. */
  canOpenRemote: boolean;
  onOpenTab: (tab: "push" | "mail") => void;
  onOpenRemote: () => void;
}) {
  const pushInfo = pushChannel(push, pushFailed);
  const needsHttps = !secure && pushInfo.state !== "ready";
  const retryButton = onRetry ? (
    <button type="button" className="btn-secondary btn-sm" onClick={onRetry} disabled={retrying}>
      <RefreshCw size={13} className={retrying ? "spin" : ""} /> Prøv igen
    </button>
  ) : null;

  return (
    <section className="channels-overview" aria-label="Kanaler">
      <div className="channels-overview-title">
        <strong>Kanaler</strong>
        <span>Hvor alarmerne bliver sendt hen</span>
      </div>
      <div className={`channels-grid${showMail ? "" : " is-single"}`}>
        <ChannelTile
          icon={<Smartphone size={15} />}
          name="Push"
          info={pushInfo}
          extra={
            needsHttps ? (
              <p className="channel-tile-note">
                Push kræver, at siden er åbnet over sikker HTTPS.
                {!canOpenRemote && " Bed en administrator om at slå sikker HTTPS via Tailscale til."}
              </p>
            ) : undefined
          }
          link={
            <>
              {pushFailed && !push && retryButton}
              {needsHttps && canOpenRemote && (
                <button type="button" className="btn-primary btn-sm" onClick={onOpenRemote}>
                  <Globe size={13} /> Gå til Adgang › Fjernadgang
                </button>
              )}
              <button type="button" className="btn-secondary btn-sm" onClick={() => onOpenTab("push")}>
                Åbn Push til telefon
              </button>
            </>
          }
        />
        {showMail && (
          <ChannelTile
            icon={<Mail size={15} />}
            name="E-mail"
            info={mailChannel(mail, mailFailed)}
            link={
              <>
                {mailFailed && !mail && retryButton}
                <button type="button" className="btn-secondary btn-sm" onClick={() => onOpenTab("mail")}>
                  Åbn E-mail
                </button>
              </>
            }
          />
        )}
      </div>
    </section>
  );
}
