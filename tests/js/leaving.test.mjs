import test from "node:test";
import assert from "node:assert/strict";
import { createLeaving } from "../../fotowand/web/display/leaving.js";

function setup(grace = 1000) {
  let clock = 0;
  const leaving = createLeaving(grace, () => clock);
  return { leaving, advance: (ms) => (clock += ms) };
}

test("ohne Rückblick wird sofort vergessen", () => {
  const { leaving } = setup();
  assert.deepEqual(leaving.expired(["a", "b"], new Set(["a"]), false), ["b"]);
});

test("im Rückblick bleibt ein herausgerutschtes Foto noch eine Weile", () => {
  const { leaving, advance } = setup();
  const wanted = new Set(["a"]);
  assert.deepEqual(leaving.expired(["a", "b"], wanted, true), []);
  advance(999);
  assert.deepEqual(leaving.expired(["a", "b"], wanted, true), []);
  advance(1);
  assert.deepEqual(leaving.expired(["a", "b"], wanted, true), ["b"]);
});

test("kommt das Foto zurück ins Fenster, beginnt die Frist neu", () => {
  const { leaving, advance } = setup();
  leaving.expired(["b"], new Set(), true);
  advance(900);
  leaving.expired(["b"], new Set(["b"]), true);
  advance(900);
  assert.deepEqual(leaving.expired(["b"], new Set(), true), []);
  advance(1000);
  assert.deepEqual(leaving.expired(["b"], new Set(), true), ["b"]);
});

test("schaltet man den Rückblick aus, verschwinden die Wartenden sofort", () => {
  const { leaving } = setup();
  leaving.expired(["b"], new Set(), true);
  assert.deepEqual(leaving.expired(["b"], new Set(), false), ["b"]);
});
