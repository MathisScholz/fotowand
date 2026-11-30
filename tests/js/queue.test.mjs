import test from "node:test";
import assert from "node:assert/strict";
import { Queue } from "../../fotowand/web/display/queue.js";

const photo = (id) => ({ id, w: 3, h: 2 });
const ids = (list) => list.map((p) => p.id);

test("neue Fotos kommen in Ankunftsreihenfolge", () => {
  const queue = new Queue();
  queue.add(photo("alt"), false, 0);
  queue.add(photo("a"), true, 0);
  queue.add(photo("b"), true, 0);
  queue.add(photo("a"), true, 0);
  assert.equal(queue.waiting, 2);
  assert.deepEqual([queue.nextNew().id, queue.nextNew().id, queue.nextNew()], ["a", "b", null]);
});

test("bei sehr vielen neuen Fotos werden nur die neuesten groß gezeigt", () => {
  const queue = new Queue({ maxBig: 12 });
  for (let i = 0; i < 500; i++) queue.add(photo(`p${i}`), true, 0);
  assert.equal(queue.waiting, 12);
  assert.equal(queue.size, 500);
  assert.equal(queue.nextNew().id, "p488");
  queue.maxBig = 2;
  assert.equal(queue.waiting, 2);
});

test("entfernen wirkt überall", () => {
  const queue = new Queue();
  queue.add(photo("a"), true, 0);
  queue.mark("a", 1);
  queue.remove("a");
  assert.equal(queue.size, 0);
  assert.equal(queue.waiting, 0);
  assert.equal(queue.has("a"), false);
  assert.equal(queue.pickOld([], 2), null);
});

test("alte Fotos wiederholen sich nicht kurz hintereinander", () => {
  const queue = new Queue();
  for (const id of "abcdefgh") queue.add(photo(id), false, 0);
  const shown = [];
  for (let now = 1000; now < 200_000; now += 1000) {
    const next = queue.pickOld([], now);
    queue.mark(next.id, now);
    assert.ok(!shown.slice(-4).includes(next.id), `${next.id} nach ${shown.slice(-4)}`);
    shown.push(next.id);
  }
  assert.equal(new Set(shown).size, 8);
});

test("wartende Fotos werden nicht vorweg als alte gezeigt", () => {
  const queue = new Queue({ random: () => 0 });
  queue.add(photo("neu"), true, 0);
  queue.add(photo("alt"), false, 0);
  assert.equal(queue.pickOld([], 10).id, "alt");
});

test("Ausschlüsse gelten, solange etwas anderes da ist", () => {
  const queue = new Queue();
  queue.add(photo("a"), false, 0);
  assert.equal(queue.pickOld(["a"], 1).id, "a");
  queue.add(photo("b"), false, 0);
  assert.equal(queue.pickOld(["a"], 1).id, "b");
  assert.deepEqual(ids(queue.all()), ["a", "b"]);
});

test("gewünschtes Foto kommt als Nächstes, ohne 'neu' zu sein", () => {
  const queue = new Queue({ maxBig: 2 });
  queue.add(photo("alt"), false, 0);
  queue.add(photo("a"), true, 0);
  queue.add(photo("b"), true, 0);
  queue.promote("alt");
  queue.add(photo("c"), true, 0);
  queue.add(photo("d"), true, 0);
  const first = queue.nextNew();
  assert.deepEqual([first.id, first.requested], ["alt", true]);
  assert.equal(queue.nextNew().requested, false);
  queue.promote("fehlt");
  queue.promote("alt");
  queue.promote("alt");
  assert.equal(queue.nextNew().id, "alt");
  assert.notEqual(queue.nextNew()?.id, "alt");
});

test("ein nicht gezeigtes Foto kommt zurück an den Anfang", () => {
  const queue = new Queue();
  for (const id of ["a", "b", "c"]) queue.add(photo(id), true, 0);
  queue.promote("c");
  const first = queue.nextNew();
  const second = queue.nextNew();
  queue.requeue(second);
  queue.requeue(first);
  assert.equal(queue.waiting, 3);
  const again = queue.nextNew();
  assert.deepEqual([again.id, again.requested], ["c", true]);
  assert.equal(queue.nextNew().id, "a");
  queue.remove("b");
  queue.requeue({ id: "b" });
  assert.equal(queue.waiting, 0);
});

test("Diashow: der Reihe nach, im Kreis, ohne die wartenden", () => {
  const queue = new Queue();
  for (const id of ["a", "b", "c"]) queue.add(photo(id), false, 0);
  queue.add(photo("neu"), true, 0);
  let current = queue.after(0);
  const order = [current.id];
  for (let i = 0; i < 4; i++) order.push((current = queue.after(current.seq)).id);
  assert.deepEqual(order, ["a", "b", "c", "a", "b"]);
  queue.remove("b");
  assert.equal(queue.after(current.seq).id, "c");
  queue.nextNew();
  assert.equal(queue.after(queue.get("c").seq).id, "neu");
  assert.equal(new Queue().after(0), null);
});
