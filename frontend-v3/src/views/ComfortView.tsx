import { type Dict } from "../types";
import { hardwareProfile } from "../hardware";
import { ControllerFormPage, useControllerConfigForm } from "../components/ControllerFormHelpers";
import {
  AfterheatComfortCard,
  AirQualityCard,
  BathroomDryingCard,
  CoolingCard,
  DryAirCard,
  FireplaceCard,
} from "../components/ComfortCards";

/** Komfort: luft, varme og fugt på én side med én gem-bjælke. */
export function ComfortView({
  controller,
  csrf,
  onUpdated,
}: {
  controller: Dict;
  csrf?: string | null;
  onUpdated: (next?: Dict) => void;
}) {
  const form = useControllerConfigForm({ controller, csrf, onUpdated });
  const hw = hardwareProfile(controller);

  return (
    <ControllerFormPage form={form}>
      <AirQualityCard form={form} />
      {hw.afterheat && <AfterheatComfortCard form={form} />}
      <DryAirCard form={form} controller={controller} />
      <BathroomDryingCard form={form} controller={controller} />
      <CoolingCard form={form} controller={controller} afterheat={hw.afterheat} />
      <FireplaceCard form={form} controller={controller} />
    </ControllerFormPage>
  );
}
