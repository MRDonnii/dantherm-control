// node --test tests/  (Node 22.18+/24 fjerner TypeScript-typerne selv)
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  SNOOZE_KEY,
  canCommission,
  commissioningInfo,
  isSnoozed,
  ladder,
  manualError,
  masterInfo,
  shouldAutoOpen,
  snooze,
  stepAfter,
  GUIDE_STEPS,
  sameSteps,
  sixFromCommissioning,
  storedSix,
} from "../src/fanCommissioning.ts";

function memoryStorage() {
  const data = new Map();
  return { getItem: k => (data.has(k) ? data.get(k) : null), setItem: (k, v) => data.set(k, String(v)) };
}

const pending = { fan_commissioning: { status: "pending", text: "Husets indregulering mangler." } };
const done = { fan_commissioning: { status: "done", source: "manual", supply_gear: 73, extract_gear: 85, offset: 30 } };

test("guiden åbner ved hver indlæsning, så længe tallene mangler", () => {
  const storage = memoryStorage();
  assert.equal(shouldAutoOpen(pending, storage, false), true);
  // Én gang pr. indlæsning: lukket med krydset åbner den ikke igen før næste indlæsning.
  assert.equal(shouldAutoOpen(pending, storage, true), false);
  // En ny indlæsning (ny side, samme session uden "senere") spørger igen.
  assert.equal(shouldAutoOpen(pending, storage, false), true);
});

test("'Jeg skriver tallene ind senere' skjuler guiden resten af browsersessionen", () => {
  const storage = memoryStorage();
  snooze(storage);
  assert.equal(storage.getItem(SNOOZE_KEY), "1");
  assert.equal(isSnoozed(storage), true);
  assert.equal(shouldAutoOpen(pending, storage, false), false);
  // En ny session (ny sessionStorage) spørger igen.
  assert.equal(shouldAutoOpen(pending, memoryStorage(), false), true);
});

test("færdig, ukendt eller uden lov: ingen guide af sig selv", () => {
  assert.equal(shouldAutoOpen(done, memoryStorage(), false), false);
  assert.equal(shouldAutoOpen({}, memoryStorage(), false), false);
  assert.equal(shouldAutoOpen(pending, memoryStorage(), false, false), false);
  assert.equal(shouldAutoOpen(pending, null, false), true);
  const broken = { getItem: () => { throw new Error("blocked"); }, setItem: () => { throw new Error("blocked"); } };
  assert.equal(isSnoozed(broken), false);
  assert.doesNotThrow(() => snooze(broken));
});

test("kun admin og tekniker må gemme, når login er slået til", () => {
  assert.equal(canCommission({ enabled: false }), true);
  assert.equal(canCommission(undefined), true);
  assert.equal(canCommission({ enabled: true, role: "admin" }), true);
  assert.equal(canCommission({ enabled: true, role: "technician" }), true);
  assert.equal(canCommission({ enabled: true, role: "user" }), false);
});

test("status læses fra controllerens svar", () => {
  const info = commissioningInfo({
    fan_commissioning: {
      status: "pending", captured: { step3: { supply: 73, extract: 85, at: 1 }, step9: { supply: 1, extract: 1 } },
      derived_offset: 30, warnings: ["x", 3], bus: { supply: 73, extract: 85, supply_age: 4.2, extract_age: 4.4 },
    },
  });
  assert.equal(info.pending, true);
  assert.deepEqual(info.captured.step3, { supply: 73, extract: 85, at: 1 });
  assert.equal(info.captured.step9, undefined);
  assert.equal(info.derivedOffset, 30);
  assert.deepEqual(info.warnings, ["x"]);
  assert.deepEqual(info.bus, { supply: 73, extract: 85, age: 4.4 });
  assert.equal(commissioningInfo(done).pending, false);
  assert.equal(commissioningInfo(done).offset, 30);
});

test("de fire trin regnes som på HCP 4", () => {
  assert.deepEqual(ladder(73, 85, 30), [
    { level: 1, supply: 13, extract: 25 },
    { level: 2, supply: 43, extract: 55 },
    { level: 3, supply: 73, extract: 85 },
    { level: 4, supply: 100, extract: 100 },
  ]);
  assert.equal(ladder(46, 50, 30)[0].supply, 1);
});

test("indtastede tal kontrolleres", () => {
  assert.equal(manualError(73, 85, 30), null);
  assert.equal(manualError(73, 85, null), null);
  assert.match(manualError(45, 85, 25), /Indblæsning/);
  assert.match(manualError(73, 92, 25), /Udsugning/);
  assert.match(manualError(73, 85, 31), /Afstanden/);
  assert.match(manualError(73.5, 85, 25), /Indblæsning/);
  assert.match(manualError(null, 85, 25), /Indblæsning/);
  assert.match(manualError(80, 70, 25), /højere end udsugningen/);
});

test("hvem styrer bussen, med almindelige ord", () => {
  assert.equal(masterInfo({ active_master: "pi" }).who, "pi");
  assert.equal(masterInfo({ active_master: "hcp4" }).who, "hcp4");
  assert.equal(masterInfo({ active_master: "unknown" }).who, "unknown");
});

test("trinene i guiden: frem, tilbage og tilbage til start", () => {
  assert.equal(GUIDE_STEPS.bus.length, 6);
  assert.deepEqual(stepAfter("bus", 0, 1), { path: "bus", index: 1 });
  assert.deepEqual(stepAfter("bus", 5, 1), { path: "bus", index: 5 });
  assert.deepEqual(stepAfter("bus", 0, -1), { path: "start", index: 0 });
  assert.deepEqual(stepAfter("manual", 2, -1), { path: "manual", index: 1 });
});

test("6 trin bygges af indreguleringen som i gatewayen", () => {
  // Samme tal som tests/test_fan_commissioning.py.
  assert.deepEqual(sixFromCommissioning(73, 85, 30).map(r => [r.extract, r.supply]),
    [[25, 13], [55, 43], [70, 58], [85, 73], [93, 87], [100, 100]]);
  assert.deepEqual(sixFromCommissioning(64, 64, 25).map(r => r.extract), [14, 39, 52, 64, 82, 100]);
  for (const row of sixFromCommissioning(70, 70, 25, 100, 90)) assert.ok(row.supply <= row.extract);
});

test("gemt 6-trins-tabel læses og sammenlignes", () => {
  const table = Object.fromEntries(sixFromCommissioning(73, 85, 30).map(r => [String(r.level), { supply: r.supply, extract: r.extract }]));
  const stored = storedSix({ six_step_profiles: table });
  assert.equal(stored.length, 6);
  assert.equal(sameSteps(stored, sixFromCommissioning(73, 85, 30)), true);
  assert.equal(sameSteps(stored, sixFromCommissioning(64, 64, 25)), false);
  assert.equal(storedSix({}), null);
  assert.equal(storedSix({ six_step_profiles: { "1": { supply: 1, extract: 2 } } }), null);
});
