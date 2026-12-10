// node --test tests/  (Node 22.18+/24 fjerner TypeScript-typerne selv)
import { test } from "node:test";
import assert from "node:assert/strict";
import { airSourceInfo, afterCoilCandidates, withAfterCoilRole, airSourceLine } from "../src/types.ts";

const sensors = [
  { id: "28-aa", temperature: 12.1, role: "t2", name: "" },
  { id: "28-bb", temperature: 21.4, role: "none", name: "" },
  { id: "28-cc", temperature: 30.2, role: "water_flow", name: "" },
];

test("forslag vises kun, når ingen føler har rollen", () => {
  const info = airSourceInfo({ onewire_sensors: sensors, onewire_after_coil_suggestion: "28-bb" });
  assert.equal(info.suggestionId, "28-bb");
  assert.deepEqual(afterCoilCandidates(info).map(s => s.id), ["28-bb"]);
  const assigned = airSourceInfo({
    onewire_sensors: [...sensors.slice(0, 1), { ...sensors[1], role: "after_coil" }],
    onewire_after_coil_suggestion: "28-bb",
  });
  assert.equal(assigned.assignedId, "28-bb");
  assert.equal(assigned.suggestionId, null);
});

test("kun én føler efter fladen, andre roller røres ikke", () => {
  const roles = { "28-aa": { role: "t2", name: "" }, "28-dd": { role: "after_coil", name: "Gammel" } };
  const next = withAfterCoilRole(roles, "28-bb");
  assert.deepEqual(next["28-aa"], { role: "t2", name: "" });
  assert.equal(next["28-dd"].role, "none");
  assert.deepEqual(next["28-bb"], { role: "after_coil", name: "" });
  assert.equal(withAfterCoilRole(next, "")["28-bb"].role, "none");
});

test("linjen siger hvilken føler der styrer, og hvorfor", () => {
  assert.equal(airSourceLine(airSourceInfo({})), "Pi'en styrer efter HAC1's føler");
  assert.equal(airSourceLine(airSourceInfo({ afterheat_air_source: "onewire", afterheat_air_source_active: "onewire" })),
    "Pi'en styrer efter din egen føler");
  const back = airSourceInfo({ afterheat_air_source: "onewire", afterheat_air_source_active: "hac1",
    afterheat_air_source_reason: "Egen føler efter fladen svarer ikke: HAC1's føler bruges" });
  assert.match(airSourceLine(back), /svarer ikke/);
});
