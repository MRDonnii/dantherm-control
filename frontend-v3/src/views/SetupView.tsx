import { type AuthState, type Dict } from "../types";
import { hardwareProfile } from "../hardware";
import type { NavTab } from "../nav";
import { AfterheatControlPanel } from "../components/AfterheatControlPanel";
import { BalancingPanel } from "../components/BalancingPanel";
import { ControllerHardwarePanel } from "../components/ControllerHardwarePanel";
import { FanCommissioningRow } from "../components/FanCommissioningGuide";
import { HardwareProfileCard } from "../components/HardwareProfileCard";
import { RoomsEditorPanel } from "../components/RoomsEditorPanel";
import { SectionHeading } from "../components/FeatureCard";
import { SubTabBar } from "../components/SubTabBar";
import { OPEN_EVENT, canCommission } from "../fanCommissioning";

/** Opsætning: anlæg og udstyr, eftervarme og ventil, luftbalance og rum. */
export function SetupView({
  controller,
  auth,
  csrf,
  onUpdated,
  tabs,
  tab,
  onSelectTab,
}: {
  controller: Dict;
  auth: AuthState;
  csrf?: string | null;
  onUpdated: (next?: Dict) => void;
  tabs: readonly NavTab[];
  tab?: string;
  onSelectTab: (tab: string) => void;
}) {
  const hw = hardwareProfile(controller);
  // Før første svar fra gatewayen ved vi ikke, hvilket udstyr der er: vent med panelerne.
  const ready = Object.keys(controller).length > 0;

  return (
    <section style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      <SubTabBar tabs={tabs} active={tab} onSelect={onSelectTab} label="Opsætning" />

      {ready && tab === "equipment" && (
        <ControllerHardwarePanel
          key="equipment"
          sections={["onewire", "t2"]}
          controller={controller}
          csrf={csrf}
          onUpdated={onUpdated}
          lead={hw.known ? <HardwareProfileCard controller={controller} auth={auth} csrf={csrf} onUpdated={onUpdated} /> : undefined}
        />
      )}

      {ready && tab === "afterheat" && (
        <ControllerHardwarePanel
          key="afterheat"
          sections={["regulator", "valve", "frost"]}
          controller={controller}
          csrf={csrf}
          onUpdated={onUpdated}
          footer={
            <>
              <SectionHeading>Sådan kører den</SectionHeading>
              <AfterheatControlPanel controller={controller} csrf={csrf} onUpdated={onUpdated} />
            </>
          }
        />
      )}

      {ready && tab === "balance" && (
        <>
          <ControllerHardwarePanel
            key="balance"
            sections={["fanSteps", "autoBalance", "pressure"]}
            controller={controller}
            csrf={csrf}
            onUpdated={onUpdated}
          />
          <FanCommissioningRow
            controller={controller}
            allowed={canCommission(auth)}
            onOpen={() => window.dispatchEvent(new Event(OPEN_EVENT))}
          />
          <BalancingPanel controller={controller} csrf={csrf} />
        </>
      )}

      {tab === "rooms" && <RoomsEditorPanel csrf={csrf} onUpdated={onUpdated} />}
    </section>
  );
}
