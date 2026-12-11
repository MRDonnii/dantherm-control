// node --test tests/  (Node 22.18+/24 fjerner TypeScript-typerne selv)
import { test } from "node:test";
import assert from "node:assert/strict";
import { extractDuctInfo, fmtSignedK, ONEWIRE_ROLE_OPTIONS, withOneWireRole } from "../src/types.ts";

const sensors = [
  { id: "28-aa", role: "t2" },
  { id: "28-bb", role: "none" },
  { id: "28-cc", role: "water_flow" },
];

test("udsugningskanal er en rolle, der kan vælges", () => {
  assert.ok(ONEWIRE_ROLE_OPTIONS.some(o => o.role === "extract_duct" && o.label === "Udsugningskanal"));
});

test("en rolle kun én føler må have flyttes, andre roller røres ikke", () => {
  const roles = { "28-aa": { role: "t2", name: "" }, "28-dd": { role: "extract_duct", name: "Gammel" } };
  const next = withOneWireRole(roles, sensors, "28-bb", "extract_duct");
  assert.deepEqual(next["28-bb"], { role: "extract_duct", name: "" });
  assert.deepEqual(next["28-dd"], { role: "none", name: "Gammel" });
  assert.deepEqual(next["28-aa"], { role: "t2", name: "" });
  assert.equal(next["28-cc"], undefined);
});

test("rollen tages også fra en føler, der kun havde den fra tjenestens parring", () => {
  const next = withOneWireRole({}, sensors, "28-bb", "water_flow");
  assert.equal(next["28-cc"].role, "none");
  assert.equal(next["28-bb"].role, "water_flow");
  const loft = withOneWireRole({}, [...sensors, { id: "28-ee", role: "attic" }], "28-bb", "attic");
  assert.equal(loft["28-ee"], undefined); // loftrum må have flere følere
});

test("kanalføler, kilde og forslag", () => {
  const info = extractDuctInfo({
    onewire_sensors: [{ id: "28-bb", role: "extract_duct", temperature: 21.1 }],
    extract_duct_onewire_temperature: 21.1, extract_duct_onewire_status: "ok",
    extract_air_temperature_source: "onewire_extract_duct", extract_temp_raw: 20.3,
    duct_t3_offset_k: 0.7, duct_t3_offset_suggested_k: 0.8, duct_t3_offset_learning: "ready",
  });
  assert.equal(info.assigned, true);
  assert.equal(info.usedSource, "onewire");
  assert.equal(info.suggested, 0.8);
  assert.equal(fmtSignedK(info.suggested), "+0,80 K");
  assert.equal(fmtSignedK(-0.6), "−0,60 K");
  const waiting = extractDuctInfo({ extract_air_temperature_source: "t3", duct_t3_offset_learning: "learning",
    duct_t3_offset_samples: 12, duct_t3_offset_samples_needed: 120 });
  assert.equal(waiting.assigned, false);
  assert.equal(waiting.usedSource, "t3");
  assert.equal(waiting.suggested, null);
  assert.equal(waiting.learningText, "Lærer: 12 af 120 målinger");
});
