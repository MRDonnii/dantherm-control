import { ChevronRight, ListChecks } from "lucide-react";
import {
  STEP_LABELS,
  STEP_TONES,
  httpsStep,
  pushStep,
  twoFactorStep,
  type PushStatus,
  type RemoteAccessStatus,
  type StepInfo,
  type TwoFactorStatus,
} from "../channels";
import { CardHeader, StatusChip } from "./FeatureCard";

interface Row {
  n: string;
  title: string;
  info: StepInfo;
  action: string;
  onClick: () => void;
}

/** "Fjernadgang trin for trin": HTTPS, to-trins-login og push, med en knap til hvert sted. */
export function RemoteAccessChecklist({
  remote,
  twoFactor,
  push,
  twoFactorFailed = false,
  pushFailed = false,
  authEnabled,
  remoteAllowed,
  onShowHttps,
  onOpenLogin,
  onOpenPush,
}: {
  remote: RemoteAccessStatus | null;
  twoFactor: TwoFactorStatus | null;
  push: PushStatus | null;
  twoFactorFailed?: boolean;
  pushFailed?: boolean;
  authEnabled: boolean | null | undefined;
  /** Brugeren må se Tailscale-status (administrator). */
  remoteAllowed: boolean;
  onShowHttps: () => void;
  onOpenLogin: () => void;
  onOpenPush: () => void;
}) {
  const rows: Row[] = [
    { n: "1", title: "Sikker HTTPS via Tailscale", info: httpsStep(remote, remoteAllowed), action: "Vis opsætning", onClick: onShowHttps },
    { n: "2", title: "To-trins-login udefra", info: twoFactorStep(twoFactor, authEnabled, twoFactorFailed), action: "Åbn Login & to-trin", onClick: onOpenLogin },
    { n: "3", title: "Push på telefonen", info: pushStep(push, pushFailed), action: "Åbn Push til telefon", onClick: onOpenPush },
  ];
  const done = rows.filter(r => r.info.state === "ready").length;

  return (
    <article className="s-card">
      <CardHeader
        icon={<ListChecks size={18} />}
        tone="teal"
        title="Fjernadgang trin for trin"
        description="Tre ting gør det sikkert at bruge anlægget hjemmefra og få alarmer på telefonen"
        side={<StatusChip tone={done === rows.length ? "ok" : "info"}>{done} af {rows.length} klar</StatusChip>}
      />
      <ol className="step-list">
        {rows.map(row => (
          <li key={row.n} className={`step-row is-${row.info.state}`}>
            <span className="step-num" aria-hidden="true">
              {row.n}
            </span>
            <div className="step-text">
              <strong>{row.title}</strong>
              <span>{row.info.text}</span>
            </div>
            <StatusChip tone={STEP_TONES[row.info.state]}>{STEP_LABELS[row.info.state]}</StatusChip>
            <button type="button" className="btn-secondary btn-sm" onClick={row.onClick}>
              {row.action} <ChevronRight size={13} />
            </button>
          </li>
        ))}
      </ol>
    </article>
  );
}
