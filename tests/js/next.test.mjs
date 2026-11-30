import test from "node:test";
import assert from "node:assert/strict";
import { createNextTracker } from "../../fotowand/web/display/next.js";

const wish = (nr, alter = 0) => ({ id: "x", w: 1, h: 1, nr, alter });

test("der erste Stand löst nichts aus, Wiederholungen auch nicht", () => {
  const tracker = createNextTracker();
  assert.equal(tracker.check(wish(1)), null);
  assert.equal(tracker.check(wish(1, 5)), null);
  assert.equal(tracker.check(wish(2)).id, "x");
  assert.equal(tracker.check(wish(2, 5)), null);
  assert.equal(tracker.check(null), null);
  assert.equal(tracker.check(wish(2, 9)), null);
});

test("ohne Wunsch beim Start zählt der nächste", () => {
  const tracker = createNextTracker();
  assert.equal(tracker.check(null), null);
  assert.equal(tracker.check(wish(7)).id, "x");
});

test("ein längst überholter Wunsch nach langer Trennung wird nicht nachgeholt", () => {
  const tracker = createNextTracker();
  tracker.check(null);
  assert.equal(tracker.check(wish(3, 100)), null);
});

test("die letzten Wünsche bleiben vorgemerkt", () => {
  const tracker = createNextTracker();
  tracker.check(null);
  for (let nr = 1; nr <= 8; nr++) tracker.check({ id: `f${nr}`, nr, alter: 0 });
  tracker.check({ id: "f8", nr: 9, alter: 0 });
  assert.deepEqual(tracker.kept(), ["f4", "f5", "f6", "f7", "f8"]);
});
