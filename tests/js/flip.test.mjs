import test from "node:test";
import assert from "node:assert/strict";
import { flipFrames } from "../../fotowand/web/display/flip.js";

const numbers = (text) => text.match(/-?\d+(\.\d+)?(e-?\d+)?/g).map(Number);
const from = { x: 400, y: 100, w: 600, h: 800 };
const to = { x: 8, y: 700, w: 312, h: 238 };

test("Anfang unverändert, Ende genau auf der Zielzelle", () => {
  const { box } = flipFrames(from, to);
  assert.deepEqual(numbers(box[0].transform), [0, 0, 1, 1]);
  const [dx, dy, sx, sy] = numbers(box.at(-1).transform);
  assert.ok(Math.abs(from.x + dx - to.x) < 0.01 && Math.abs(from.y + dy - to.y) < 0.01);
  assert.ok(Math.abs(from.w * sx - to.w) < 0.01 && Math.abs(from.h * sy - to.h) < 0.01);
});

test("das Bild bleibt in jedem Schritt unverzerrt und deckt den Rahmen", () => {
  const { box, img } = flipFrames(from, to, 20);
  assert.equal(box.length, 21);
  assert.equal(img.length, 21);
  box.forEach((frame, i) => {
    const [, , sx, sy] = numbers(frame.transform);
    const [ix, iy] = numbers(img[i].transform);
    assert.ok(Math.abs(sx * ix - sy * iy) < 1e-4);
    assert.ok(ix >= 1 - 1e-6 && iy >= 1 - 1e-6);
  });
});
