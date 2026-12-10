import { useCallback, useMemo, useState, type ReactNode } from "react";
import { Check, RotateCcw, Save } from "lucide-react";
import { postJson } from "../api";
import { num, type Dict } from "../types";

function valuesEqual(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (typeof a === "number" && typeof b === "number") {
    return Math.abs(a - b) < 1e-9;
  }
  return false;
}

export function SectionCard({
  title,
  subtitle,
  icon,
  badge,
  children,
}: {
  title: string;
  subtitle?: string;
  icon: ReactNode;
  badge?: ReactNode;
  children: ReactNode;
}) {
  return (
    <article className="s-card">
      <div className="s-card-head">
        <div style={{ display: "flex", alignItems: "flex-start", gap: 11 }}>
          <div
            style={{
              width: 34,
              height: 34,
              borderRadius: 10,
              display: "grid",
              placeItems: "center",
              background: "var(--accent-blue-soft)",
              color: "var(--accent-blue)",
              flexShrink: 0,
              marginTop: 1,
            }}
            aria-hidden="true"
          >
            {icon}
          </div>
          <div>
            <h2>{title}</h2>
            {subtitle && <p>{subtitle}</p>}
          </div>
        </div>
        {badge}
      </div>
      {children}
    </article>
  );
}

export function useControllerConfigForm({
  controller,
  csrf,
  numericKeys,
  onUpdated,
}: {
  controller: Dict;
  csrf?: string | null;
  numericKeys: ReadonlySet<string>;
  onUpdated: (next?: Dict) => void;
}) {
  const [edits, setEdits] = useState<Record<string, unknown>>({});
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const [saveOk, setSaveOk] = useState(false);

  const val = useCallback(
    (key: string): unknown => (key in edits ? edits[key] : controller[key]),
    [edits, controller],
  );

  const boolVal = useCallback(
    (key: string, defaultValue = false): boolean => {
      const raw = val(key);
      return typeof raw === "boolean" ? raw : defaultValue;
    },
    [val],
  );

  const numInputVal = useCallback(
    (key: string, fallback: number): string | number => {
      const raw = val(key);
      if (raw === "") return "";
      const parsed = num(raw);
      return parsed !== null ? parsed : fallback;
    },
    [val],
  );

  const numVal = useCallback(
    (key: string, fallback: number): number => {
      const parsed = num(val(key));
      return parsed !== null ? parsed : fallback;
    },
    [val],
  );

  const strVal = useCallback(
    (key: string, fallback: string): string => {
      const raw = val(key);
      return typeof raw === "string" && raw !== "" ? raw : fallback;
    },
    [val],
  );

  const setField = useCallback((key: string, nextValue: unknown) => {
    setSaveOk(false);
    setSaveError("");
    setEdits(prev => ({ ...prev, [key]: nextValue }));
  }, []);

  const setNumberField = useCallback((key: string, rawText: string) => {
    setSaveOk(false);
    setSaveError("");
    if (rawText.trim() === "") {
      setEdits(prev => ({ ...prev, [key]: "" }));
      return;
    }
    const parsed = Number(rawText.replace(",", "."));
    if (Number.isFinite(parsed)) {
      setEdits(prev => ({ ...prev, [key]: parsed }));
    }
  }, []);

  const { patch, invalidKeys } = useMemo(() => {
    const nextPatch: Dict = {};
    const bad: string[] = [];
    for (const [key, draftValue] of Object.entries(edits)) {
      if (numericKeys.has(key)) {
        if (draftValue === "" || typeof draftValue !== "number" || !Number.isFinite(draftValue)) {
          bad.push(key);
          continue;
        }
      }
      if (!valuesEqual(draftValue, controller[key])) {
        nextPatch[key] = draftValue;
      }
    }
    return { patch: nextPatch, invalidKeys: bad };
  }, [edits, controller, numericKeys]);

  const changedCount = Object.keys(patch).length;
  const hasUnsaved = changedCount > 0 || invalidKeys.length > 0;

  const handleCancel = useCallback(() => {
    setEdits({});
    setSaveError("");
    setSaveOk(false);
  }, []);

  const handleSave = useCallback(async () => {
    if (!csrf) {
      setSaveError("Manglende sikkerhedstoken (CSRF) — genindlæs siden eller log ind igen.");
      return;
    }
    if (invalidKeys.length > 0) {
      setSaveError("Udfyld alle redigerede talfelter med gyldige værdier før du gemmer.");
      return;
    }
    if (changedCount === 0) return;

    setSaving(true);
    setSaveError("");
    setSaveOk(false);
    try {
      const res = await postJson<Dict>("/api/controller/config", patch, csrf);
      setEdits({});
      setSaveOk(true);
      onUpdated(res);
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : "Kunne ikke gemme ændringer");
    } finally {
      setSaving(false);
    }
  }, [csrf, invalidKeys.length, changedCount, patch, onUpdated]);

  return {
    val,
    boolVal,
    numInputVal,
    numVal,
    strVal,
    setField,
    setNumberField,
    saving,
    saveError,
    saveOk,
    invalidKeys,
    changedCount,
    hasUnsaved,
    handleCancel,
    handleSave,
  };
}

export function ControllerSaveStatus({ visible }: { visible: boolean }) {
  if (!visible) return null;
  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        gap: 8,
        padding: "10px 16px",
        borderRadius: 12,
        background: "var(--accent-teal-soft)",
        border: "1px solid var(--accent-teal)",
        color: "var(--accent-teal)",
        fontSize: "0.84rem",
        fontWeight: 600,
      }}
      role="status"
    >
      <Check size={16} /> Ændringerne er gemt og sendt til styringen.
    </div>
  );
}

export function ControllerSaveBar({
  hasUnsaved,
  changedCount,
  invalidCount,
  saving,
  saveError,
  onCancel,
  onSave,
}: {
  hasUnsaved: boolean;
  changedCount: number;
  invalidCount: number;
  saving: boolean;
  saveError: string;
  onCancel: () => void;
  onSave: () => void;
}) {
  if (!hasUnsaved) return null;
  return (
    <div className="save-bar" role="region" aria-label="Ikke-gemte ændringer">
      <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
        <strong style={{ fontSize: "0.88rem" }}>
          {changedCount > 0
            ? `${changedCount} ${changedCount === 1 ? "ændring" : "ændringer"} klar til at blive gemt`
            : "Kontrollér indtastede værdier"}
        </strong>
        {saveError ? (
          <span style={{ fontSize: "0.77rem", color: "var(--accent-red)" }}>{saveError}</span>
        ) : (
          <span style={{ fontSize: "0.76rem", color: "var(--text-secondary)" }}>
            Kun de ændrede indstillinger sendes til controlleren.
          </span>
        )}
      </div>
      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
        <button type="button" className="btn-secondary" disabled={saving} onClick={onCancel}>
          <RotateCcw size={14} /> Annullér
        </button>
        <button
          type="button"
          className="btn-primary"
          disabled={saving || invalidCount > 0 || changedCount === 0}
          onClick={onSave}
        >
          <Save size={14} /> {saving ? "Gemmer…" : "Gem ændringer"}
        </button>
      </div>
    </div>
  );
}
