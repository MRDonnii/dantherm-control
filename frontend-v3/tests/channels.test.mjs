// node --test tests/  (Node 22.18+/24 fjerner TypeScript-typerne selv)
import { test } from "node:test";
import assert from "node:assert/strict";
import { httpsStep, mailChannel, pushChannel, pushStep, twoFactorStep } from "../src/channels.ts";

const prefs = { enabled: true, min_severity: "warning", resolved: true };
const push = (devices, total, extra = {}) => ({
  available: true, public_key: "k", devices: Array.from({ length: devices }, (_, i) => ({ id: `d${i}`, label: "iPhone", host: "web.push.apple.com" })),
  total_devices: total, preferences: prefs, ...extra,
});

test("① HTTPS: klar kun når Tailscale kører med HTTPS", () => {
  assert.equal(httpsStep(null).state, "missing");
  assert.equal(httpsStep({ enabled: false, available: true, state: "off" }).state, "off");
  assert.equal(httpsStep({ enabled: false, available: false, state: "missing" }).state, "missing");
  assert.equal(httpsStep({ enabled: true, available: true, state: "needs_login", message: "Log ind" }).text, "Log ind");
  assert.equal(httpsStep({ enabled: true, available: true, state: "running", https_ok: false }).state, "missing");
  const ok = httpsStep({ enabled: true, available: true, state: "running", https_ok: true, url: "https://dantherm.x.ts.net" });
  assert.equal(ok.state, "ready");
  assert.match(ok.text, /dantherm\.x\.ts\.net/);
});

test("② to-trins-login: slået fra uden login, ellers efter kontoen", () => {
  assert.equal(twoFactorStep(null, false).state, "off");
  assert.equal(twoFactorStep({ enabled: false, mode: "external" }, true).state, "missing");
  assert.equal(twoFactorStep({ enabled: true, mode: "external" }, true).state, "ready");
  assert.match(twoFactorStep({ enabled: true, mode: "always" }, true).text, /hvert login/);
});

test("③ push og kanalen Push", () => {
  assert.equal(pushStep(push(0, 2)).state, "missing");
  assert.equal(pushStep(push(1, 2)).state, "ready");
  assert.equal(pushStep(push(1, 1, { available: false })).state, "missing");
  assert.equal(pushStep(push(1, 1, { preferences: { ...prefs, enabled: false } })).state, "off");
  const ch = pushChannel(push(1, 3));
  assert.equal(ch.state, "ready");
  assert.deepEqual(ch.rows.map(r => r.value), ["3 (1 er dine)", "Advarsel og kritisk", "Ja"]);
  assert.equal(pushChannel(push(0, 0)).label, "Ingen telefoner");
});

test("kanalen E-mail", () => {
  const base = { enabled: true, configured: true, alerts_enabled: true, recipients: ["a@b.dk"], alert_min_severity: "critical", alert_resolved: false };
  assert.equal(mailChannel(base).state, "ready");
  assert.deepEqual(mailChannel(base).rows.map(r => r.value), ["1", "Kun kritiske", "Nej"]);
  assert.equal(mailChannel({ ...base, enabled: false }).label, "Slået fra");
  assert.equal(mailChannel({ ...base, configured: false }).label, "Mangler opsætning");
  assert.equal(mailChannel({ ...base, recipients: [] }).label, "Ingen modtagere");
  assert.equal(mailChannel({ ...base, alerts_enabled: false }).state, "off");
});

test("status der ikke kunne hentes, bliver ikke ved med at stå på Henter", () => {
  assert.equal(pushChannel(null).label, "Henter…");
  assert.equal(pushChannel(null, true).label, "Kunne ikke hente");
  assert.equal(mailChannel(null).label, "Henter…");
  assert.equal(mailChannel(null, true).label, "Kunne ikke hente");
  assert.equal(pushChannel(push(1, 1), true).label, "Til");
  assert.match(pushStep(null, true).text, /Kunne ikke hente/);
  assert.match(twoFactorStep(null, true, true).text, /Kunne ikke hente/);
  assert.equal(twoFactorStep(null, false, true).state, "off");
});
