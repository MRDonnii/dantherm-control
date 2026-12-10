// node --test tests/  (Node 22.18+/24 fjerner TypeScript-typerne selv)
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  valveInfo,
  valveTakeoverOf,
  valveDetailRows,
  valveOverviewLine,
  valveDetailsOpenNext,
  fmtSeconds,
} from "../src/types.ts";
import { pullDistance, pullProgress, classifyGesture, canStartPull, PTR_THRESHOLD, PTR_MAX } from "../src/pullToRefresh.ts";

const pulse = {
  afterheat_actuator: "shelly", afterheat_valve_state: "shelly", afterheat_valve_active: true,
  afterheat_valve_percent: 16, afterheat_valve_command: 16, afterheat_valve_pulse_active: true,
  afterheat_valve_pulse_duty: 22.5, afterheat_valve_pulse_low_percent: 11, afterheat_valve_pulse_high_percent: 16,
  afterheat_valve_equivalent_percent: 12.1, afterheat_valve_pulse_period_s: 120, afterheat_valve_reason: "Korte varmestød",
  afterheat_valve_relay_ok: true, afterheat_shelly_online: true,
};

test("Shelly styrer: ingen advarsel, detaljer med varmestød", () => {
  const v = valveInfo(pulse);
  assert.equal(v.controller, "shelly");
  assert.equal(v.shellyConfigured, true);
  assert.equal(v.takeover, null);
  const rows = Object.fromEntries(valveDetailRows(v, pulse).map(r => [r.label, r.value]));
  assert.equal(rows["Virker som"], "12,1 %");
  assert.equal(rows["Varmestød"], "skifter 11–16 %");
  assert.equal(rows["Lige nu"], "16 %");
  assert.equal(rows["Stødets længde"], "27 sek. hver 2 min");
  assert.equal(rows["Åben (høj) i"], "23 % af tiden");
  assert.equal(rows["Hvorfor"], "Korte varmestød");
  assert.equal(rows["Relæet trækker"], "Ja");
  assert.equal(rows["Shelly'en svarer"], "Ja");
  assert.equal(valveOverviewLine(v, pulse), "Varmestød 11–16 % · 27 sek. hver 2 min · Shelly'en svarer");
});

test("HAC1 efter fejl (cooldown): advarsel med grund", () => {
  const c = { ...pulse, afterheat_valve_state: "cooldown", afterheat_valve_active: false, afterheat_valve_pulse_active: null,
    afterheat_valve_handback_reason: "Shellyen svarer ikke.", afterheat_valve_retry_seconds: 240, afterheat_shelly_online: false,
    afterheat_shelly_error: "timeout" };
  const v = valveInfo(c);
  assert.equal(v.controller, "hac1");
  assert.deepEqual(v.takeover, { state: "cooldown", reason: "Shellyen svarer ikke", headline: "HAC1 har overtaget: Shellyen svarer ikke", hint: "Shelly'en prøver igen om lidt" });
  const rows = valveDetailRows(v, c);
  assert.ok(rows.some(r => r.label === "Prøver igen om" && r.value === "4 min"));
  assert.ok(rows.some(r => r.label === "Shelly'en svarer" && r.value === "Nej" && r.bad));
  assert.ok(rows.some(r => r.label === "Seneste fejl" && r.value === "timeout"));
  assert.equal(valveOverviewLine(v, c), null);
});

test("Låst (latched): bruger valve_reason uden halen, når handback-grunden mangler", () => {
  const t = valveTakeoverOf({ afterheat_valve_reason: "Relæet trækker ikke · slået fra til næste gem" }, "latched");
  assert.equal(t.headline, "HAC1 har overtaget: Relæet trækker ikke");
  assert.equal(t.hint, "Slået fra indtil indstillingerne gemmes igen");
  assert.equal(valveTakeoverOf({}, "hac1").headline, "HAC1 har overtaget ventilen");
});

test("HAC1 uden Shelly (eller valgt HAC1): neutral, ingen detaljer", () => {
  for (const c of [
    { afterheat_actuator: "hac1", afterheat_valve_state: "hac1", afterheat_valve_percent: 20, afterheat_valve_handback_reason: "x" },
    { afterheat_valve_percent: 20 }, // gammel gateway
    { afterheat_valve_state: "hac1", afterheat_shelly_host: "" },
  ]) {
    const v = valveInfo(c);
    assert.equal(v.takeover, null);
    assert.equal(v.shellyConfigured, false);
    assert.deepEqual(valveDetailRows(v, c), []);
  }
  // Kun en Shelly-adresse (gateway uden afterheat_actuator): tæller som sat op.
  assert.equal(valveInfo({ afterheat_valve_state: "hac1", afterheat_shelly_host: "10.0.0.5" }).takeover?.state, "hac1");
});

test("Detaljer åbner af sig selv, når Shelly'en begynder at styre", () => {
  assert.equal(valveDetailsOpenNext(false, true, false, false), true);
  assert.equal(valveDetailsOpenNext(false, true, false, true), false); // brugeren lukkede den
  assert.equal(valveDetailsOpenNext(true, true, false, false), false); // bevarer brugerens valg
  assert.equal(valveDetailsOpenNext(true, false, true, false), true);
});

test("fmtSeconds", () => {
  assert.equal(fmtSeconds(27), "27 sek.");
  assert.equal(fmtSeconds(90), "1,5 min");
  assert.equal(fmtSeconds(120), "2 min");
  assert.equal(fmtSeconds(null), "—");
});

test("Træk-for-at-opdatere: afstand og retning", () => {
  assert.equal(pullDistance(-10), 0);
  assert.equal(pullDistance(40), 20);
  assert.equal(pullDistance(PTR_THRESHOLD * 2), PTR_THRESHOLD);
  assert.ok(pullDistance(10000) <= PTR_MAX && pullDistance(10000) > PTR_MAX - 1);
  assert.equal(pullProgress(PTR_THRESHOLD / 2), 0.5);
  assert.equal(classifyGesture(0, 20, 0), "pull");
  assert.equal(classifyGesture(0, 20, 30), "scroll"); // siden er ikke i toppen
  assert.equal(classifyGesture(0, -20, 0), "scroll"); // ruller op
  assert.equal(classifyGesture(30, 20, 0), "scroll"); // sidelæns (faner, karrusel)
  assert.equal(classifyGesture(1, 2, 0), "undecided");
});

test("Træk-for-at-opdatere: ikke i felter, dialoger eller indre rulleflader", () => {
  const el = (extra = {}, parent = null, attrs = {}) => ({ parentElement: parent, getAttribute: n => attrs[n] ?? null, ...extra });
  const page = el();
  assert.equal(canStartPull(el({}, page)), true);
  assert.equal(canStartPull(el({ tagName: "INPUT" }, page)), false);
  assert.equal(canStartPull(el({}, el({}, page, { role: "dialog" }))), false);
  assert.equal(canStartPull(el({}, el({}, page, { "data-no-ptr": "" }))), false);
  const scroller = el({ scrollTop: 40, scrollHeight: 800, clientHeight: 300 }, page);
  assert.equal(canStartPull(el({}, scroller), () => "auto"), false);
  assert.equal(canStartPull(el({}, { ...scroller, scrollTop: 0 }), () => "auto"), true);
});

test("Lille duty er procent, ikke en brøk (0,6 % bliver ikke 60 %)", () => {
  const v = valveInfo({ ...pulse, afterheat_valve_pulse_duty: 0.6 });
  assert.equal(v.pulse.duty, 0.6);
  const rows = Object.fromEntries(valveDetailRows(v, pulse).map(r => [r.label, r.value]));
  assert.equal(rows["Stødets længde"], "1 sek. hver 2 min");
});

test("Forklaringen siger 'hvert 2. minut' (perioden), ikke '2 min ad gangen'", async () => {
  const { valveSubline } = await import("../src/types.ts");
  const line = valveSubline(valveInfo(pulse));
  assert.match(line, /åbner kort til 16 % hvert 2\. minut, ca\. 23 % af tiden\./);
  assert.doesNotMatch(line, /ad gangen/);
});

test("Styring-panelet: kort note under ventilbjælken og hvem der styrer", async () => {
  const { valveDockNote, valveDriverShort } = await import("../src/types.ts");
  const v = valveInfo(pulse);
  assert.equal(valveDriverShort(v), "Shelly styrer");
  assert.equal(valveDockNote(v, pulse), "Stød på 27 sek. hver 2 min · Shelly'en svarer");
  const steady = { ...pulse, afterheat_valve_pulse_active: false, afterheat_valve_reason: "Holder målet", afterheat_shelly_online: false };
  assert.equal(valveDockNote(valveInfo(steady), steady), "Holder målet · Shelly'en svarer ikke");
  const fault = { ...pulse, afterheat_valve_state: "cooldown", afterheat_valve_active: false, afterheat_valve_pulse_active: null };
  const vf = valveInfo(fault);
  assert.equal(valveDriverShort(vf), "HAC1 har overtaget");
  assert.equal(valveDockNote(vf, fault), null);
  const noShelly = { afterheat_actuator: "hac1", afterheat_valve_state: "hac1", afterheat_valve_percent: 20 };
  assert.equal(valveDriverShort(valveInfo(noShelly)), "HAC1 styrer");
  assert.equal(valveDockNote(valveInfo(noShelly), noShelly), null);
});
