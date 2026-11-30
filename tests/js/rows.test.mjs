import test from "node:test";
import assert from "node:assert/strict";
import { fitRow } from "../../fotowand/web/display/layouts/rows-math.js";

const total = (widths, gap) => widths.reduce((a, b) => a + b, 0) + gap * (widths.length - 1);

test("eine volle Reihe füllt die Breite genau", () => {
  const { count, widths } = fitRow([1.5, 0.66, 1.78, 1.5, 1, 1.5, 1.5], 1900, 300, 8);
  assert.ok(count >= 3 && count < 7);
  assert.ok(Math.abs(total(widths, 8) - 1900) < 0.01);
});

test("die Bilder werden dabei nur wenig beschnitten", () => {
  const ratios = [1.5, 1.5, 0.66, 1.5, 1.5, 1.5, 0.66, 1.5];
  const { count, widths } = fitRow(ratios, 1900, 300, 8);
  widths.forEach((w, i) => assert.ok(Math.abs(w / (ratios[i] * 300) - 1) < 0.25, `${count} ${w}`));
});

test("zu wenige Bilder werden nicht gestreckt", () => {
  const { count, widths } = fitRow([1.5], 1900, 300, 8);
  assert.equal(count, 1);
  assert.equal(widths[0], 450);
  assert.deepEqual(fitRow([], 1900, 300, 8), { count: 0, widths: [] });
});
