// Bevægelse i Studio v3 (1.14.0-beta.33)
import { test } from "node:test";
import assert from "node:assert/strict";
import { easeOutCubic, fanSpinDuration, tweenAt } from "../src/motion.ts";

test("tal glider blødt og lander præcist", () => {
  assert.equal(tweenAt(10, 20, 0, 600), 10);
  assert.equal(tweenAt(10, 20, 600, 600), 20);
  assert.equal(tweenAt(10, 20, 9999, 600), 20);
  const mid = tweenAt(10, 20, 300, 600);
  assert.ok(mid > 15 && mid < 20, "hurtig start, rolig landing");
  assert.equal(tweenAt(5, 7, 10, 0), 7);
  assert.equal(easeOutCubic(-1), 0);
  assert.equal(easeOutCubic(2), 1);
});

test("blæserne drejer efter de målte omdrejninger", () => {
  assert.equal(fanSpinDuration(64, false, 1500), "1.60s");
  assert.equal(fanSpinDuration(64, false, 3000), "0.80s");
  assert.ok(parseFloat(fanSpinDuration(64, false, 3000)) < parseFloat(fanSpinDuration(64, false, 1500)));
  assert.equal(fanSpinDuration(64, false, 100000), "0.55s");
  assert.equal(fanSpinDuration(64, true, 1500), "0s");
  // Uden omdrejninger: procent som før
  assert.equal(fanSpinDuration(100, false, null), "0.60s");
  assert.equal(fanSpinDuration(0, false, null), "0s");
});
