import { useCallback, useEffect, useState } from "react";
import { fetchJson } from "../api";
import { type AuthState } from "../types";
import type { MailSettings, PushStatus } from "../channels";
import type { NavTab, ViewId } from "../nav";
import { AlarmsCard } from "../components/AlarmsCard";
import { ChannelsOverview } from "../components/ChannelsOverview";
import { MailAlertsCard } from "../components/MailAlertsCard";
import { PushNotificationsCard } from "../components/PushNotificationsCard";
import { SubTabBar } from "../components/SubTabBar";

/** Beskeder: alarmer, push til telefonen og e-mail, med en oversigt over kanalerne øverst. */
export function MessagesView({
  auth,
  csrf,
  tabs,
  tab,
  onSelectTab,
  onNavigate,
  canOpenRemote,
}: {
  auth: AuthState;
  csrf?: string | null;
  tabs: readonly NavTab[];
  tab?: string;
  onSelectTab: (tab: string) => void;
  onNavigate: (view: ViewId, tab?: string) => void;
  canOpenRemote: boolean;
}) {
  const effectiveCsrf = csrf ?? auth.csrf ?? null;
  // Samme regler som før: mail kun for administratorer og teknikere.
  const isAdmin = auth.role === "admin" || auth.enabled === false;
  const canMail = isAdmin || auth.role === "technician";

  const [push, setPush] = useState<PushStatus | null>(null);
  const [mail, setMail] = useState<MailSettings | null>(null);
  const [pushFailed, setPushFailed] = useState(false);
  const [mailFailed, setMailFailed] = useState(false);
  const [retrying, setRetrying] = useState(false);

  const load = useCallback(async () => {
    const [pushRes, mailRes] = await Promise.allSettled([
      fetchJson<PushStatus>("/api/push/status"),
      canMail ? fetchJson<MailSettings>("/api/mail") : Promise.resolve(null),
    ]);
    if (pushRes.status === "fulfilled") setPush(pushRes.value);
    setPushFailed(pushRes.status === "rejected");
    if (mailRes.status === "fulfilled" && mailRes.value) setMail(mailRes.value);
    setMailFailed(mailRes.status === "rejected");
  }, [canMail]);

  const retry = useCallback(async () => {
    setRetrying(true);
    try {
      await load();
    } finally {
      setRetrying(false);
    }
  }, [load]);

  // Kortene nedenfor melder deres egen status tilbage; så er hentningen lykkedes.
  const onPushStatus = useCallback((st: PushStatus) => {
    setPush(st);
    setPushFailed(false);
  }, []);
  const onMailSettings = useCallback((m: MailSettings) => {
    setMail(m);
    setMailFailed(false);
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const secure = typeof window !== "undefined" && window.isSecureContext;

  return (
    <section style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      <SubTabBar tabs={tabs} active={tab} onSelect={onSelectTab} label="Beskeder" />

      <ChannelsOverview
        push={push}
        mail={mail}
        pushFailed={pushFailed}
        mailFailed={mailFailed}
        retrying={retrying}
        onRetry={() => void retry()}
        showMail={canMail}
        secure={secure}
        canOpenRemote={canOpenRemote}
        onOpenTab={onSelectTab}
        onOpenRemote={() => onNavigate("access", "remote")}
      />

      {tab === "alarms" && <AlarmsCard />}
      {tab === "push" && <PushNotificationsCard csrf={effectiveCsrf} canConfigure={canMail} onStatus={onPushStatus} />}
      {tab === "mail" && <MailAlertsCard auth={auth} csrf={effectiveCsrf} onMail={onMailSettings} />}
    </section>
  );
}
