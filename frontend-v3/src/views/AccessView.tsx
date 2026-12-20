import { useCallback, useEffect, useState } from "react";
import { fetchJson } from "../api";
import { type AuthState, type Dict } from "../types";
import type { PushStatus, RemoteAccessStatus, TwoFactorStatus } from "../channels";
import type { NavTab, ViewId } from "../nav";
import { AccessHaPanel } from "../components/AccessHaPanel";
import { AccountSecurityCard } from "../components/AccountSecurityCard";
import { RemoteAccessChecklist } from "../components/RemoteAccessChecklist";
import { SubTabBar } from "../components/SubTabBar";
import { TailscaleAccessCard } from "../components/TailscaleAccessCard";
import { TwoFactorCard } from "../components/TwoFactorCard";
import { UsersRolesCard } from "../components/UsersRolesCard";

/** Fjernadgang: tjeklisten øverst og Tailscale-kortet under den. */
function RemoteTab({
  auth,
  csrf,
  isAdmin,
  onNavigate,
}: {
  auth: AuthState;
  csrf: string | null;
  isAdmin: boolean;
  onNavigate: (view: ViewId, tab?: string) => void;
}) {
  const [remote, setRemote] = useState<RemoteAccessStatus | null>(null);
  const [twoFactor, setTwoFactor] = useState<TwoFactorStatus | null>(null);
  const [push, setPush] = useState<PushStatus | null>(null);
  const [failed, setFailed] = useState({ twoFactor: false, push: false });

  const load = useCallback(async () => {
    const [tf, ps] = await Promise.allSettled([
      fetchJson<TwoFactorStatus>("/api/auth/2fa/status"),
      fetchJson<PushStatus>("/api/push/status"),
    ]);
    if (tf.status === "fulfilled") setTwoFactor(tf.value);
    if (ps.status === "fulfilled") setPush(ps.value);
    setFailed({ twoFactor: tf.status === "rejected", push: ps.status === "rejected" });
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <>
      <RemoteAccessChecklist
        remote={remote}
        twoFactor={twoFactor}
        push={push}
        twoFactorFailed={failed.twoFactor}
        pushFailed={failed.push}
        authEnabled={auth.enabled}
        remoteAllowed={isAdmin}
        onShowHttps={() => document.getElementById("tailscale-card")?.scrollIntoView({ behavior: "smooth", block: "start" })}
        onOpenLogin={() => onNavigate("access", "login")}
        onOpenPush={() => onNavigate("messages", "push")}
      />
      {/* Tailscale-kortet henter selv sin status og deler den med tjeklisten. */}
      <TailscaleAccessCard csrf={csrf} isAdmin={isAdmin} onStatus={setRemote} />
    </>
  );
}

/** Adgang: fjernadgang, login og to-trin, brugere og nøgler til Home Assistant. */
export function AccessView({
  controller,
  auth,
  csrf,
  tabs,
  tab,
  onSelectTab,
  onNavigate,
}: {
  controller: Dict;
  auth: AuthState;
  csrf?: string | null;
  tabs: readonly NavTab[];
  tab?: string;
  onSelectTab: (tab: string) => void;
  onNavigate: (view: ViewId, tab?: string) => void;
}) {
  const effectiveCsrf = csrf ?? auth.csrf ?? null;
  // Samme regel som Tailscale-kortet havde under Home Assistant & API.
  const isAdmin = !auth.enabled || auth.role === "admin";

  return (
    <section style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      <SubTabBar tabs={tabs} active={tab} onSelect={onSelectTab} label="Adgang" />

      {tab === "remote" && <RemoteTab auth={auth} csrf={effectiveCsrf} isAdmin={isAdmin} onNavigate={onNavigate} />}
      {tab === "login" && (
        <>
          <AccountSecurityCard auth={auth} csrf={effectiveCsrf} />
          <TwoFactorCard csrf={effectiveCsrf} />
        </>
      )}
      {tab === "users" && <UsersRolesCard auth={auth} csrf={effectiveCsrf} />}
      {tab === "keys" && <AccessHaPanel controller={controller} auth={auth} csrf={csrf} />}
    </section>
  );
}
