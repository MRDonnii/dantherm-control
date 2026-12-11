// Kalibrér balance (1.14.0-beta.34): kortet vises kun når det er koldt nok, under en kørsel, eller med et ubrugt resultat.
import { test } from "node:test";
import assert from "node:assert/strict";
import { balanceCalibrationInfo, ONEWIRE_ROLE_OPTIONS, ONEWIRE_UNIQUE_ROLES } from "../src/types.ts";

test("skjult når det ikke er koldt nok og intet resultat venter", () => {
  const info = balanceCalibrationInfo({ balance_calibration: { state: "idle", available: false } });
  assert.equal(info.visible, false);
  assert.equal(info.canStart, false);
  assert.equal(balanceCalibrationInfo({}).visible, false);
});

test("kan startes når det er koldt nok, med varighed og trin", () => {
  const info = balanceCalibrationInfo({ balance_calibration: { state: "idle", available: true, normal_level: 3 } });
  assert.equal(info.visible, true);
  assert.equal(info.canStart, true);
  assert.match(info.durationText, /1–1½ time/);
  assert.match(info.durationText, /trin 3/);
});

test("kørsel viser skridt, tid tilbage og live ε", () => {
  const info = balanceCalibrationInfo({ balance_calibration: {
    state: "running", available: false, step: 2, steps: 5, level: 4, remaining_seconds: 2700,
    live: { eps_in: 88.2, eps_out: 92.1, condensing: true }, points: [{ x: 0.67, d: 3.9, steady: true }],
  } });
  assert.equal(info.visible, true);
  assert.equal(info.running, true);
  assert.equal(info.canStart, false);
  assert.equal(info.statusText, "Skridt 2 af ca. 5 · ca. 45 min tilbage");
  assert.equal(info.epsIn, 88.2);
  assert.equal(info.condensing, true);
  assert.equal(info.points.length, 1);
  assert.ok(info.progress > 0 && info.progress < 1);
});

test("et ubrugt resultat vises også når det er blevet varmt", () => {
  const info = balanceCalibrationInfo({ balance_calibration: {
    state: "done", available: false, usable: true,
    result: { status: "ok", ratio: 1.32, confidence: "medium", slope: 120, intercept: -90, zero_x: 0.75, text: "Kanalforholdet er målt til 1,32." },
  } });
  assert.equal(info.visible, true);
  assert.equal(info.canApply, true);
  assert.equal(info.canStart, false);
  assert.equal(info.confidence, "middel");
  assert.equal(info.ratio, 1.32);
  assert.deepEqual(info.line, { slope: 120, intercept: -90 });
  const used = balanceCalibrationInfo({ balance_calibration: { state: "done", available: false, usable: false, result: { status: "ok", ratio: 1.32 } } });
  assert.equal(used.visible, false);
});

test("1-Wire-roller for udeluft ind og afkast", () => {
  const roles = ONEWIRE_ROLE_OPTIONS.map(option => option.role);
  assert.ok(roles.includes("intake"));
  assert.ok(roles.includes("exhaust"));
  assert.ok(ONEWIRE_UNIQUE_ROLES.includes("intake"));
  assert.ok(ONEWIRE_UNIQUE_ROLES.includes("exhaust"));
});

test("rapporten: kun justering med Ret det, mulig fejl med mulige årsager og advarsel", () => {
  const base = { state: "done", available: false, usable: true, result: { status: "ok", ratio: 1.3, confidence: "high" } };
  const ok = balanceCalibrationInfo({ balance_calibration: { ...base, report: {
    kind: "adjustment", title: "Kun justering", conclusion: "Anlægget ser ud til at virke.", findings: [], notes: [],
    fix_allowed: true, fix_warning: null, created_at: 1796990000, ratio_old: 1.5, ratio_measured: 1.3,
    airflow: { level: 4, supply_percent_now: 36, supply_real_m3h: 240, supply_percent_new: 40, supply_new_m3h: 255 },
    method_note: "Kalibreringen finder balancen gennem veksleren.",
  } } });
  assert.equal(ok.visible, true);
  assert.equal(ok.canApply, true);
  assert.equal(ok.report.kind, "adjustment");
  assert.deepEqual(ok.report.before, { supplyPercent: 36, supplyM3h: 240 });
  assert.deepEqual(ok.report.after, { supplyPercent: 40, supplyM3h: 255 });
  const fault = balanceCalibrationInfo({ balance_calibration: { ...base, usable: true, report: {
    kind: "possible_fault", title: "Mulig fejl", conclusion: "Noget ser forkert ud.", notes: [],
    findings: [{ seen: "Udsugningen får loftluft.", causes: ["en utæt samling", "en dårligt isoleret kanal"], check: "Papir ved ventilerne." }],
    fix_allowed: false, fix_warning: null, method_note: "x",
  } } });
  assert.equal(fault.canApply, false);
  assert.equal(fault.report.findings[0].causes.length, 2);
  const undo = balanceCalibrationInfo({ balance_calibration: { state: "done", available: false, usable: false, can_undo: true, applied_at: 5 } });
  assert.equal(undo.visible, true);
  assert.equal(undo.canUndo, true);
});
