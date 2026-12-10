// node --test tests/  (Node 22.18+/24 fjerner TypeScript-typerne selv)
import { test } from "node:test";
import assert from "node:assert/strict";
import { modelProgress, modelProgressDetail } from "../src/types.ts";

test("lærer: ord, procent og linjen uden gentagelse", () => {
  const info = modelProgress({
    afterheat_model_state: "learning",
    afterheat_model_progress_percent: 40,
    afterheat_model_pace_limited: true,
    afterheat_model_text: "Lærer anlægget at kende: 40 % · skruer forsigtigt op imens · rammer luften inden for 0,4 °C",
  });
  assert.equal(info.word, "Lærer");
  assert.equal(info.percent, 40);
  assert.equal(info.tone, "blue");
  assert.ok(info.paceLimited);
  assert.equal(modelProgressDetail(info), "skruer forsigtigt op imens · rammer luften inden for 0,4 °C");
});

test("klar og usikker viser 100 og ingen dobbelt-ord", () => {
  const ready = modelProgress({ afterheat_model_state: "ready", afterheat_model_progress_percent: 100,
    afterheat_model_text: "Klar · rammer luften inden for 0,3 °C" });
  assert.equal(ready.tone, "teal");
  assert.equal(modelProgressDetail(ready), "rammer luften inden for 0,3 °C");
  const unsure = modelProgress({ afterheat_model_state: "uncertain",
    afterheat_model_text: "Usikker: rammer luften inden for 1,2 °C – lærer videre" });
  assert.equal(unsure.tone, "amber");
  assert.equal(unsure.percent, 100);
  assert.equal(modelProgressDetail(unsure), "rammer luften inden for 1,2 °C – lærer videre");
  assert.equal(modelProgressDetail(modelProgress({ afterheat_model_state: "ready", afterheat_model_text: "Klar" })), "");
});

test("næsten klar beholder hele linjen; ældre Pi uden felterne skjuler linjen", () => {
  const near = modelProgress({ afterheat_model_state: "learning", afterheat_model_progress_percent: 100,
    afterheat_model_text: "Næsten klar: styrer nu i normalt tempo · venter på at kunne tjekke sine gæt" });
  assert.equal(modelProgressDetail(near), "Næsten klar: styrer nu i normalt tempo · venter på at kunne tjekke sine gæt");
  assert.equal(modelProgress({}).state, null);
  assert.equal(modelProgress({ afterheat_model: { state: "learning" } }).percent, null);
  assert.equal(modelProgress({ afterheat_model_state: "learning", afterheat_model_progress_percent: 140 }).percent, 100);
});
