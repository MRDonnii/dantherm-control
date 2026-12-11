// node --test tests/  (Node 22.18+/24 fjerner TypeScript-typerne selv)
import { test } from "node:test";
import assert from "node:assert/strict";
import { crackTestInfo, pulseOnSeconds, relearnInfo } from "../src/types.ts";

test("ingen måling endnu: ingen tekst og intet forslag", () => {
  const info = crackTestInfo({});
  assert.equal(info.status, "idle");
  assert.equal(info.running, false);
  assert.equal(info.text, null);
  assert.equal(info.canApply, false);
  assert.equal(crackTestInfo({ afterheat_valve_crack_test: null }).text, null);
});

test("målingen kører: trinnet vises", () => {
  const info = crackTestInfo({ afterheat_valve_crack_test: { status: "running", step: "Trin 2 af 5: 13 % · venter på at luften falder til ro" } });
  assert.equal(info.running, true);
  assert.equal(info.text, "Måler nu: Trin 2 af 5: 13 % · venter på at luften falder til ro. Det tager op til en halv time.");
  assert.equal(info.canApply, false);
});

test("stoppet og afvist: årsagen vises på almindeligt dansk", () => {
  assert.equal(crackTestInfo({ afterheat_valve_crack_test: { status: "aborted", reason: "Luften blev for varm" } }).text,
    "Målingen blev stoppet: Luften blev for varm.");
  assert.equal(crackTestInfo({ afterheat_valve_crack_test: { status: "aborted" } }).text,
    "Målingen blev stoppet: ukendt årsag.");
  assert.equal(crackTestInfo({ afterheat_valve_crack_test: { status: "refused", reason: "Anlægget kører ikke" } }).text,
    "Målingen kunne ikke starte: Anlægget kører ikke.");
});

test("færdig: forslaget kan bruges kun med åbnepunkt og et par til varmestødene", () => {
  const done = crackTestInfo({ afterheat_valve_crack_test: { status: "done", suggestion: {
    crack_percent: 12.5, gain_k_per_percent: 0.8, pulse_low_percent: 11, pulse_high_percent: 17,
    text: "Vandet begynder at løbe ved ca. 12,5 %. Sikkerhed: høj." } } });
  assert.equal(done.text, "Vandet begynder at løbe ved ca. 12,5 %. Sikkerhed: høj.");
  assert.deepEqual([done.crackPercent, done.gainKPerPercent, done.pulseLow, done.pulseHigh, done.canApply],
    [12.5, 0.8, 11, 17, true]);
  const none = crackTestInfo({ afterheat_valve_crack_test: { status: "done", suggestion: {
    crack_percent: null, pulse_low_percent: null, pulse_high_percent: null, text: "Vandet begyndte ikke at løbe." } } });
  assert.equal(none.canApply, false);
  assert.equal(crackTestInfo({ afterheat_valve_crack_test: { status: "done" } }).text, "Målingen er færdig.");
});

test("lær forfra: tiden vises kun, mens modellen lærer", () => {
  const at = new Date(2026, 11, 10, 9, 5).getTime() / 1000;
  assert.equal(relearnInfo({ state: "learning", relearn_at: at, relearn_reason: "owner" }).text,
    "Lærer forfra siden 09:05");
  assert.equal(relearnInfo({ state: "learning", relearn_at: at, relearn_reason: "basis changed" }).text,
    "Lærer forfra siden 09:05 (målingen af luften er ændret)");
  assert.equal(relearnInfo({ state: "ready", relearn_at: at }).text, null);
  assert.equal(relearnInfo({ state: "learning" }).text, null);
  assert.equal(relearnInfo(null).learning, false);
});

test("stødets længde: Pi'ens egen, ellers andelen af perioden", () => {
  const p = { low: 11, high: 16, duty: 25, periodMin: 1, periodS: 60, onS: null };
  assert.equal(pulseOnSeconds(p), 15);
  assert.equal(pulseOnSeconds({ ...p, onS: 22.4 }), 22.4);
  assert.equal(pulseOnSeconds({ ...p, duty: null }), null);
  assert.equal(pulseOnSeconds({ ...p, onS: 0 }), 0);
});

test("blokeringsårsag og blæserhold fra gatewayen", async () => {
  const { unitFrostInfo } = await import("../src/types.ts");
  const info = crackTestInfo({ afterheat_valve_crack_test: { blocked_reason: "Det fryser", fan_hold_level: 3, fan_hold_text: "Blæseren holdes på trin 3 under målingen" } });
  assert.equal(info.blockedReason, "Det fryser");
  assert.equal(info.fanHoldText, "Blæseren holdes på trin 3 under målingen");
  assert.equal(info.fanHoldLevel, 3);
  assert.equal(crackTestInfo({}).blockedReason, null);
  assert.equal(unitFrostInfo({ actual_unit_frost_protection: true, actual_unit_frost_source: "rpm" }).sourceText, "ud fra blæserens omdrejninger");
  assert.equal(unitFrostInfo({ actual_unit_frost_protection: true, actual_unit_frost_source: "status" }).sourceText, "anlæggets egen melding");
  assert.equal(unitFrostInfo({ actual_unit_frost_source: "rpm" }).sourceText, null);
  assert.equal(unitFrostInfo({ actual_unit_frost_fan_fault: true }).fanFault, true);
  assert.equal(unitFrostInfo({}).fanFault, false);
});
