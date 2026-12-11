// Eftervarmeflade og frostlås (1.14.0-beta.33)
import { test } from "node:test";
import assert from "node:assert/strict";
import { coilInfo } from "../src/types.ts";

test("auto uden vand: elflade og ærlig tekst", () => {
  const info = coilInfo({ afterheat_coil: "electric", afterheat_coil_choice: "auto" });
  assert.equal(info.choice, "auto");
  assert.equal(info.water, false);
  assert.match(info.autoLabel, /elflade/);
});

test("auto med fundet HAC 1: vandflade med grund", () => {
  const info = coilInfo({ afterheat_coil: "water", afterheat_coil_choice: "auto", hw_water_coil_evidence: "HAC 1" });
  assert.equal(info.water, true);
  assert.match(info.autoLabel, /fundet: HAC 1/);
});

test("brugerens valg vinder, også i kladden", () => {
  assert.equal(coilInfo({ afterheat_coil: "water", afterheat_coil_choice: "water" }).water, true);
  assert.equal(coilInfo({ afterheat_coil: "water", afterheat_coil_choice: "water" }, "electric").water, false);
  assert.equal(coilInfo({ afterheat_coil: "electric", afterheat_coil_choice: "auto" }, "water").water, true);
  assert.equal(coilInfo({}, "gas").choice, "auto");
});
