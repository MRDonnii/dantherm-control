// node --test tests/  (Node 22.18+/24 fjerner TypeScript-typerne selv)
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  AFTERHEAT_INSTALLED_CHOICES,
  afterheatDriverMode,
  afterheatKpiTitle,
  hardwareProfile,
  normalizeTechniqueTab,
  plantSubtitle,
  studioSubtitle,
  techniqueTabs,
} from "../src/hardware.ts";

const full = { hw_afterheat: "yes", hw_hac1: "yes", hw_water_sensors: "yes", hw_afterheat_valve: "shelly" };
const none = { hw_afterheat: "no", hw_hac1: "no", hw_water_sensors: "no", hw_afterheat_valve: "no" };

test("felter mangler (ældre gateway): alt vises", () => {
  for (const c of [{}, null, undefined]) {
    const hw = hardwareProfile(c);
    assert.equal(hw.afterheat, true);
    assert.equal(hw.hac1, true);
    assert.equal(hw.waterSensors, true);
    assert.equal(hw.valve, true);
    assert.equal(hw.known, false);
    assert.equal(hw.afterheatInstalled, "auto");
  }
  assert.equal(studioSubtitle(hardwareProfile({})), "HCH 5 · HAC 1 Studio");
});

test("ingen eftervarme: alt eftervarme skjules", () => {
  const hw = hardwareProfile(none);
  assert.deepEqual([hw.afterheat, hw.hac1, hw.waterSensors, hw.valve], [false, false, false, false]);
  assert.equal(hw.known, true);
  assert.equal(studioSubtitle(hw), "HCH 5 Studio");
  assert.equal(afterheatKpiTitle(hw), "Filter");
  assert.equal(plantSubtitle(hw), "Live-snit af HCH 5 MK1 og bypass");
});

test("hw_afterheat no skjuler også dele, der ikke er sat til no", () => {
  const hw = hardwareProfile({ hw_afterheat: "no" });
  assert.deepEqual([hw.afterheat, hw.hac1, hw.waterSensors, hw.valve], [false, false, false, false]);
});

test("leder stadig: vises", () => {
  const hw = hardwareProfile({ hw_afterheat: "detecting", hw_hac1: "detecting" });
  assert.equal(hw.afterheat, true);
  assert.equal(hw.hac1, true);
  assert.equal(hw.detecting, true);
});

test("HAC 1 med fejl skjules aldrig", () => {
  const hw = hardwareProfile({ ...full, hw_hac1: "fault", hw_water_sensors: "fault" });
  assert.equal(hw.hac1, true);
  assert.equal(hw.hac1Fault, true);
  assert.equal(hw.waterSensors, true);
  assert.equal(studioSubtitle(hw), "HCH 5 · HAC 1 Studio");
});

test("Shelly + 1-Wire uden HAC 1: eftervarme vises, HAC 1-målinger skjules", () => {
  const hw = hardwareProfile({ ...full, hw_hac1: "no" });
  assert.equal(hw.afterheat, true);
  assert.equal(hw.hac1, false);
  assert.equal(hw.waterSensors, true);
  assert.equal(hw.valve, true);
  assert.equal(studioSubtitle(hw), "HCH 5 Studio");
  assert.equal(afterheatKpiTitle(hw), "Eftervarme & Filter");
  assert.equal(plantSubtitle(hw), "Live-snit af HCH 5 MK1, bypass, varmeflade og 1-Wire vandkreds");
});

test("ingen vandfølere skjuler kun vandrækkerne", () => {
  const hw = hardwareProfile({ ...full, hw_water_sensors: "no" });
  assert.equal(hw.waterSensors, false);
  assert.equal(hw.afterheat, true);
  assert.equal(hw.valve, true);
  assert.equal(plantSubtitle(hw), "Live-snit af HCH 5 MK1, bypass og HAC 1 varmeflade");
});

test("ingen ventil skjuler kun ventilmåleren", () => {
  const hw = hardwareProfile({ ...full, hw_afterheat_valve: "no" });
  assert.equal(hw.valve, false);
  assert.equal(hw.afterheat, true);
  assert.equal(hw.waterSensors, true);
  assert.equal(hardwareProfile({ ...full, hw_afterheat_valve: "hac1" }).valve, true);
});

test("fuldt anlæg: alt vises med den gamle tekst", () => {
  const hw = hardwareProfile(full);
  assert.equal(plantSubtitle(hw), "Live-snit af HCH 5 MK1, bypass, HAC 1 varmeflade og 1-Wire vandkreds");
  assert.equal(afterheatKpiTitle(hw), "Eftervarme & Filter");
});

test("tekster og installatørvalg læses", () => {
  const hw = hardwareProfile({ ...none, hw_profile_text: " HCH 5 uden eftervarme ", hw_hac1_text: "Ingen HAC 1", afterheat_installed: "no", hac1_ever_seen: true });
  assert.equal(hw.texts.summary, "HCH 5 uden eftervarme");
  assert.equal(hw.texts.hac1, "Ingen HAC 1");
  assert.equal(hw.texts.valve, "");
  assert.equal(hw.afterheatInstalled, "no");
  assert.equal(hw.hac1EverSeen, true);
  assert.equal(hardwareProfile({ afterheat_installed: "måske" }).afterheatInstalled, "auto");
  assert.deepEqual(AFTERHEAT_INSTALLED_CHOICES.map(c => c.id), ["auto", "yes", "no"]);
});

test("Teknik-faner: eftervarme-fanen falder bort uden eftervarme", () => {
  const hwNone = hardwareProfile(none);
  assert.deepEqual(techniqueTabs(hwNone), ["hardware", "diagnostics"]);
  assert.equal(normalizeTechniqueTab("afterheat", hwNone), "hardware");
  assert.equal(normalizeTechniqueTab(undefined, hwNone), "hardware");
  assert.equal(normalizeTechniqueTab("diagnostics", hwNone), "diagnostics");
  const hwFull = hardwareProfile(full);
  assert.equal(normalizeTechniqueTab(undefined, hwFull), "afterheat");
  assert.equal(normalizeTechniqueTab("afterheat", hwFull), "afterheat");
  assert.equal(normalizeTechniqueTab("noget", hwFull), "afterheat");
});

test("aktiv eftervarmestyring skifter teksterne mellem 0–10 V Shelly og HAC 1", () => {
  const hwFull = hardwareProfile(full);
  assert.equal(afterheatDriverMode({ controller: "shelly" }), "shelly");
  assert.equal(afterheatDriverMode({ controller: "starting" }), "starting");
  assert.equal(afterheatDriverMode({ controller: "hac1", takeover: { state: "cooldown" } }), "takeover");
  assert.equal(afterheatDriverMode({ controller: "hac1", takeover: null }), "hac1");
  assert.equal(studioSubtitle(hwFull, "shelly"), "HCH 5 · 0–10 V Shelly");
  assert.equal(studioSubtitle(hwFull, "takeover"), "HCH 5 · HAC 1 (reserve)");
  assert.equal(studioSubtitle(hwFull, "hac1"), "HCH 5 · HAC 1 Studio");
  assert.equal(
    plantSubtitle(hwFull, "shelly"),
    "Live-snit af HCH 5 MK1, bypass, 0–10 V Shelly-varmeflade og 1-Wire vandkreds",
  );
  assert.equal(
    plantSubtitle(hwFull, "takeover"),
    "Live-snit af HCH 5 MK1, bypass, HAC 1 (reserve) og 1-Wire vandkreds",
  );
});
