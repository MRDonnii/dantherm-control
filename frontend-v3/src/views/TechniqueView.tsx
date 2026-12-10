import { useEffect, useState } from "react";
import { AlertTriangle, Flame, SlidersHorizontal } from "lucide-react";
import { type Dict } from "../types";
import { AfterheatControlPanel } from "../components/AfterheatControlPanel";
import { ControllerHardwarePanel } from "../components/ControllerHardwarePanel";
import { DiagnosticsAlarmsPanel } from "../components/DiagnosticsAlarmsPanel";

type TechniqueTab = "afterheat" | "hardware" | "diagnostics";

function normalizeTechniqueTab(tab?: string): TechniqueTab {
  if (tab === "hardware" || tab === "diagnostics") return tab;
  return "afterheat";
}

const TABS: { id: TechniqueTab; label: string; icon: typeof Flame }[] = [
  { id: "afterheat", label: "Eftervarmens styring", icon: Flame },
  { id: "hardware", label: "Controller & Hardware", icon: SlidersHorizontal },
  { id: "diagnostics", label: "Diagnostik & Alarmer", icon: AlertTriangle },
];

export function TechniqueView({
  unit,
  controller,
  csrf,
  onUpdated,
  tab,
  onSelectTab,
}: {
  unit: Dict;
  controller: Dict;
  csrf?: string | null;
  onUpdated: (next?: Dict) => void;
  tab?: string;
  onSelectTab?: (nextTab: string) => void;
}) {
  const [activeTab, setActiveTab] = useState<TechniqueTab>(() => normalizeTechniqueTab(tab));

  useEffect(() => {
    setActiveTab(normalizeTechniqueTab(tab));
  }, [tab]);

  const selectTab = (next: TechniqueTab) => {
    setActiveTab(next);
    onSelectTab?.(next);
  };

  return (
    <section style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      <nav className="subtab-bar" role="tablist" aria-label="Teknik og styring">
        {TABS.map(item => {
          const Icon = item.icon;
          const isActive = activeTab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={isActive}
              className={`subtab-btn${isActive ? " active" : ""}`}
              onClick={() => selectTab(item.id)}
            >
              <Icon size={15} />
              <span>{item.label}</span>
            </button>
          );
        })}
      </nav>

      {activeTab === "afterheat" && <AfterheatControlPanel controller={controller} csrf={csrf} onUpdated={onUpdated} />}
      {activeTab === "hardware" && (
        <ControllerHardwarePanel controller={controller} csrf={csrf} onUpdated={onUpdated} />
      )}
      {activeTab === "diagnostics" && (
        <DiagnosticsAlarmsPanel unit={unit} controller={controller} csrf={csrf} />
      )}
    </section>
  );
}
