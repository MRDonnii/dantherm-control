import { useState } from "react";
import { Cpu } from "lucide-react";
import { postJson } from "../api";
import { canCommission } from "../fanCommissioning";
import { AFTERHEAT_INSTALLED_CHOICES, hardwareProfile, type AfterheatInstalled } from "../hardware";
import type { AuthState, Dict } from "../types";
import { SectionCard } from "./ControllerFormHelpers";

/** "Anlæggets udstyr": hvad gatewayen har fundet, og installatørens valg for eftervarmen. */
export function HardwareProfileCard({
  controller,
  auth,
  csrf,
  onUpdated,
}: {
  controller: Dict;
  auth: AuthState;
  csrf?: string | null;
  onUpdated: (next?: Dict) => void;
}) {
  const hw = hardwareProfile(controller);
  const [busy, setBusy] = useState<AfterheatInstalled | null>(null);
  const [error, setError] = useState("");
  const mayChange = canCommission(auth);

  const choose = async (next: AfterheatInstalled) => {
    if (!mayChange || busy || next === hw.afterheatInstalled) return;
    if (!csrf) {
      setError("Manglende sikkerhedstoken (CSRF) — genindlæs siden eller log ind igen.");
      return;
    }
    setBusy(next);
    setError("");
    try {
      const res = await postJson<Dict>("/api/controller/config", { afterheat_installed: next }, csrf);
      onUpdated(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kunne ikke gemme valget");
    } finally {
      setBusy(null);
    }
  };

  const rows: [string, string][] = (
    [
      ["Eftervarme", hw.texts.afterheat],
      ["HAC 1", hw.texts.hac1],
      ["Ventil", hw.texts.valve],
      ["Følere på vandsiden", hw.texts.waterSensors],
    ] as [string, string][]
  ).filter(([, text]) => text !== "");

  return (
    <SectionCard
      title="Anlæggets udstyr"
      subtitle={hw.texts.summary || "Hvilke dele der er koblet til anlægget"}
      icon={<Cpu size={18} />}
      badge={
        hw.hac1Fault ? (
          <span className="badge-pill warn">HAC 1 svarer ikke</span>
        ) : hw.detecting ? (
          <span className="badge-pill info">Leder …</span>
        ) : undefined
      }
    >
      <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        {rows.length > 0 && (
          <div className="kv-list">
            {rows.map(([label, text]) => (
              <div className="kv-row" key={label}>
                <span>{label}</span>
                <strong>{text}</strong>
              </div>
            ))}
          </div>
        )}

        <div className="field" style={{ gap: 8 }}>
          <label id="hw-afterheat-label">Er der eftervarme på anlægget?</label>
          <div className="subtab-bar" role="radiogroup" aria-labelledby="hw-afterheat-label" style={{ marginBottom: 0, alignSelf: "flex-start", maxWidth: "100%" }}>
            {AFTERHEAT_INSTALLED_CHOICES.map(choice => {
              const active = hw.afterheatInstalled === choice.id;
              return (
                <button
                  key={choice.id}
                  type="button"
                  role="radio"
                  aria-checked={active}
                  className={`subtab-btn${active ? " active" : ""}`}
                  disabled={!mayChange || busy !== null}
                  onClick={() => void choose(choice.id)}
                >
                  {busy === choice.id ? "Gemmer…" : choice.label}
                </button>
              );
            })}
          </div>
          <small>
            "Find selv" leder efter en HAC 1 de første cirka 10 minutter efter start. En HAC 1, der har svaret før og
            holder op med at svare, vises som en fejl og bliver aldrig skjult.
          </small>
          {!mayChange && <small>Kun en administrator eller tekniker kan ændre dette.</small>}
          {error && (
            <small role="alert" style={{ color: "var(--accent-red)" }}>
              {error}
            </small>
          )}
        </div>
      </div>
    </SectionCard>
  );
}
