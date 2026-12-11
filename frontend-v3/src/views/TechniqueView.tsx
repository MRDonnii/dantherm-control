import { useEffect, useState } from "react";
import { AlertTriangle, Flame, SlidersHorizontal } from "lucide-react";
import { type Dict } from "../types";
import { AfterheatControlPanel } from "../components/AfterheatControlPanel";
import { ControllerHardwarePanel } from "../components/ControllerHardwarePanel";
import { DiagnosticsAlarmsPanel } from "../components/DiagnosticsAlarmsPanel";
import { hardwareProfile, normalizeTechniqueTab, techniqueTabs, type TechniqueTab } from "../hardware";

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
  const hw = hardwareProfile(controller);
  const [activeTab, setActiveTab] = useState<TechniqueTab>(() => normalizeTechniqueTab(tab, hw));
  const shownTab = normalizeTechniqueTab(activeTab, hw);
  const tabs = TABS.filter(item => techniqueTabs(hw).includes(item.id));
  // Før første svar fra gatewayen ved vi ikke, om der er eftervarme: vent med panelerne.
  const ready = Object.keys(controller).length > 0;

  useEffect(() => {
    setActiveTab(normalizeTechniqueTab(tab, hw));
  }, [tab, hw.afterheat]);

  const selectTab = (next: TechniqueTab) => {
    setActiveTab(next);
    onSelectTab?.(next);
  };

  return (
    <section style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      <nav className="subtab-bar" role="tablist" aria-label="Teknik og styring">
        {tabs.map(item => {
          const Icon = item.icon;
          const isActive = shownTab === item.id;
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

      {ready && shownTab === "afterheat" && <AfterheatControlPanel controller={controller} csrf={csrf} onUpdated={onUpdated} />}
      {ready && shownTab === "hardware" && (
        <ControllerHardwarePanel controller={controller} csrf={csrf} onUpdated={onUpdated} />
      )}
      {ready && shownTab === "diagnostics" && (
        <DiagnosticsAlarmsPanel unit={unit} controller={controller} csrf={csrf} />
      )}
    </section>
  );
}
