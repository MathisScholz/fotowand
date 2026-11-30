import test from "node:test";
import assert from "node:assert/strict";
import { confirmTwice } from "../../fotowand/web/regie/confirm.js";

function fake() {
  const listeners = [];
  const attributes = {};
  return {
    textContent: "",
    attributes,
    addEventListener: (_, listener) => listeners.push(listener),
    setAttribute: (name, value) => (attributes[name] = value),
    removeAttribute: (name) => delete attributes[name],
    click: () => listeners.forEach((listener) => listener()),
  };
}

test("erst der zweite Tipp führt aus", () => {
  const button = fake();
  let done = 0;
  confirmTwice(button, "Alle freigeben", () => done++);
  button.click();
  assert.equal(done, 0);
  assert.equal(button.textContent, "Wirklich?");
  button.click();
  assert.equal(done, 1);
  assert.equal(button.textContent, "Alle freigeben");
  assert.deepEqual(button.attributes, {});
});

test("ohne zweiten Tipp verfällt die Rückfrage", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const button = fake();
  let done = 0;
  confirmTwice(button, "Entfernen", () => done++);
  button.click();
  t.mock.timers.tick(3001);
  assert.equal(button.textContent, "Entfernen");
  button.click();
  assert.equal(done, 0);
});

test("eine veränderliche Beschriftung wird nachgeführt, aber nicht während der Rückfrage", () => {
  const button = fake();
  let count = 3;
  let done = 0;
  const refresh = confirmTwice(button, () => `${count} zeigen`, () => done++);
  assert.equal(button.textContent, "3 zeigen");
  count = 5;
  refresh();
  assert.equal(button.textContent, "5 zeigen");
  button.click();
  refresh();
  assert.equal(button.textContent, "Wirklich?");
  button.click();
  assert.deepEqual([done, button.textContent], [1, "5 zeigen"]);
});
