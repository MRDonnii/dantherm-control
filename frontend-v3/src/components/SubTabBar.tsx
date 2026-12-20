import type { NavTab } from "../nav";
import { NAV_ICONS } from "../navIcons";

/** Fanebjælken øverst på en side (samme udseende på alle sider). */
export function SubTabBar({
  tabs,
  active,
  onSelect,
  label,
}: {
  tabs: readonly NavTab[];
  active: string | undefined;
  onSelect: (tab: string) => void;
  label: string;
}) {
  if (tabs.length < 2) return null;
  return (
    <nav className="subtab-bar" role="tablist" aria-label={label}>
      {tabs.map(item => {
        const Icon = NAV_ICONS[item.icon];
        const isActive = active === item.id;
        return (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={isActive}
            className={`subtab-btn${isActive ? " active" : ""}`}
            onClick={() => onSelect(item.id)}
          >
            <Icon size={15} />
            <span>{item.label}</span>
          </button>
        );
      })}
    </nav>
  );
}
