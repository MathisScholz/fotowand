import test from "node:test";
import assert from "node:assert/strict";
import { createSliderState } from "../../fotowand/web/regie/filter-state.js";

test("unberührte Werte bleiben genau wie geliefert", () => {
  const state = createSliderState({ a: 37.5, b: 2 });
  assert.equal(state.dirty, false);
  state.change("b", 3);
  assert.deepEqual(state.values(), { a: 37.5, b: 3 });
  assert.equal(state.dirty, true);
});

test("Voreinstellung ersetzt alles und gilt als Änderung", () => {
  const state = createSliderState({ a: 1 });
  state.replace({ a: 9 });
  assert.deepEqual(state.values(), { a: 9 });
  assert.equal(state.dirty, true);
  state.values().a = 100;
  assert.equal(state.values().a, 9);
});
