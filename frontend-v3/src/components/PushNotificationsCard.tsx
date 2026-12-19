import { useCallback, useEffect, useState } from "react";
import { Bell, Send, Trash2 } from "lucide-react";
import { fetchJson, postJson } from "../api";

interface PushDevice {
  id: string;
  label: string;
  host: string;
  created_at?: number | null;
  last_ok?: number | null;
}

interface PushPreferences {
  enabled: boolean;
  min_severity: "info" | "warning" | "critical";
  resolved: boolean;
}

interface PushStatus {
  available: boolean;
  public_key: string;
  devices: PushDevice[];
  total_devices: number;
  preferences: PushPreferences;
}

function urlBase64ToUint8Array(base64String: string): Uint8Array {
  const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
  const rawData = window.atob(base64);
  const output = new Uint8Array(rawData.length);
  for (let i = 0; i < rawData.length; ++i) output[i] = rawData.charCodeAt(i);
  return output;
}

export function PushNotificationsCard({ csrf, canConfigure }: { csrf?: string | null; canConfigure: boolean }) {
  const [st, setSt] = useState<PushStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  const isSecure = typeof window !== "undefined" && window.isSecureContext;
  const browserSupported =
    typeof window !== "undefined" && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

  const load = useCallback(async () => {
    try {
      const data = await fetchJson<PushStatus>("/api/push/status");
      setSt(data);
    } catch {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const subscribeThisDevice = async () => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      if (!isSecure) throw new Error("Push kræver HTTPS – åbn Dantherm Control over Tailscale HTTPS først.");
      if (!browserSupported) throw new Error("Denne browser understøtter ikke Web Push (på iPhone: tilføj først til hjemmeskærm).");
      if (!st?.public_key) throw new Error("Serveren mangler VAPID-nøgle (Python-pakken cryptography).");
      const perm = await Notification.requestPermission();
      if (perm !== "granted") throw new Error("Notifikationer blev ikke tilladt i browseren.");
      const reg = await navigator.serviceWorker.register("/sw.js", { scope: "/" });
      await navigator.serviceWorker.ready;
      const existing = await reg.pushManager.getSubscription();
      const sub =
        existing ??
        (await reg.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: urlBase64ToUint8Array(st.public_key) as BufferSource,
        }));
      const ua = navigator.userAgent;
      const label = /iPhone|iPad/.test(ua)
        ? "iPhone / iPad"
        : /Android/.test(ua)
          ? "Android"
          : /Mac/.test(ua)
            ? "Mac"
            : /Windows/.test(ua)
              ? "Windows"
              : "Browser";
      const res = await postJson<PushStatus>(
        "/api/push/subscribe",
        { subscription: sub.toJSON(), label },
        csrf ?? null
      );
      setSt(res);
      setNotice("Push-notifikationer er nu aktiveret på denne enhed.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kunne ikke aktivere push");
    } finally {
      setBusy(false);
    }
  };

  const removeDevice = async (id: string) => {
    setBusy(true);
    setError("");
    try {
      const res = await postJson<PushStatus>("/api/push/unsubscribe", { id }, csrf ?? null);
      setSt(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kunne ikke fjerne enhed");
    } finally {
      setBusy(false);
    }
  };

  const sendTest = async () => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const res = await postJson<{ ok: boolean; sent: number; failed: number }>("/api/push/test", {}, csrf ?? null);
      if (res.sent > 0) setNotice(`Testbesked sendt til ${res.sent} enhed(er).`);
      else setError("Ingen enheder modtog testbeskeden.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Testbesked fejlede");
    } finally {
      setBusy(false);
    }
  };

  const updatePrefs = async (patch: Partial<PushPreferences>) => {
    setBusy(true);
    setError("");
    try {
      const res = await postJson<{ ok: boolean; preferences: PushPreferences }>(
        "/api/push/preferences",
        patch,
        csrf ?? null
      );
      setSt(prev => (prev ? { ...prev, preferences: res.preferences } : prev));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kunne ikke gemme indstillinger");
    } finally {
      setBusy(false);
    }
  };

  return (
    <article className="panel-card">
      <div className="panel-head">
        <div>
          <h3>
            <Bell size={16} /> Push-notifikationer til telefonen
          </h3>
          <p className="muted small">
            Modtag alarmer (frostlås, eftervarme, blæserfejl, følere m.m.) direkte på iPhone/Android uden Home Assistant eller e-mail.
          </p>
        </div>
        <span className={st && st.devices.length > 0 ? "status-badge is-ok" : "status-badge"}>
          {st ? `${st.devices.length} enhed(er)` : "—"}
        </span>
      </div>

      {!isSecure && (
        <div className="panel-alert is-warn">
          Du bruger HTTP lige nu. Slå <strong>Indbygget Tailscale HTTPS</strong> til under{" "}
          <em>System &amp; Adgang → Home Assistant &amp; Adgang</em> og åbn HTTPS-adressen – så kan du aktivere push (på iPhone: Del → Føj til hjemmeskærm).
        </div>
      )}

      {st && !st.available && (
        <div className="panel-alert is-warn">
          Python-pakken <code>cryptography</code> er ikke installeret på Pi&apos;en endnu (installeres automatisk ved næste opdatering).
        </div>
      )}

      {error && (
        <div className="panel-alert is-error" role="alert">
          {error}
        </div>
      )}
      {notice && !error && (
        <div className="panel-alert is-ok" role="status">
          {notice}
        </div>
      )}

      <div className="panel-actions">
        <button
          type="button"
          className="btn-primary"
          disabled={busy || !st?.available || !isSecure}
          onClick={() => void subscribeThisDevice()}
        >
          <Bell size={14} /> Aktivér på denne enhed
        </button>
        <button
          type="button"
          className="btn-secondary"
          disabled={busy || !st?.devices.length}
          onClick={() => void sendTest()}
        >
          <Send size={14} /> Send testbesked
        </button>
      </div>

      {st && st.devices.length > 0 && (
        <div className="table-wrap" style={{ marginTop: 10 }}>
          <table className="data-table">
            <thead>
              <tr>
                <th>Enhed</th>
                <th>Tjeneste</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {st.devices.map(d => (
                <tr key={d.id}>
                  <td>{d.label}</td>
                  <td>{d.host}</td>
                  <td style={{ textAlign: "right" }}>
                    <button type="button" className="btn-secondary" disabled={busy} onClick={() => void removeDevice(d.id)}>
                      <Trash2 size={14} /> Fjern
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {canConfigure && st && (
        <div className="panel-form" style={{ marginTop: 12 }}>
          <label className="field-row">
            <span>Send push ved alarmniveau</span>
            <select
              value={st.preferences.min_severity}
              disabled={busy}
              onChange={e =>
                void updatePrefs({ min_severity: e.target.value as PushPreferences["min_severity"] })
              }
            >
              <option value="info">Info og opefter</option>
              <option value="warning">Advarsel og kritisk</option>
              <option value="critical">Kun kritiske alarmer</option>
            </select>
          </label>
          <label className="field-row" style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
            <input
              type="checkbox"
              checked={st.preferences.resolved}
              disabled={busy}
              onChange={e => void updatePrefs({ resolved: e.target.checked })}
            />
            <span>Send også besked når en alarm er løst</span>
          </label>
        </div>
      )}
    </article>
  );
}
