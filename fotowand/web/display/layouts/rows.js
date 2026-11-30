// "Bildreihen": drei Reihen gleicher Höhe, immer wieder wird eine ausgetauscht.
import { el, finished, newTag, picture } from "./common.js";
import { fitRow } from "./rows-math.js";

const ROWS = 3;
const GAP = 8;
const CANDIDATES = 12;
const NEW_PER_ROW = 2;
const NEW_EVERY = 3; // Sekunden, solange neue Bilder warten

export function createLayout({ layer, queue, settings, urls }) {
  let rows = [];
  let busy = null;
  let alive = false;
  let lastChange = 0;

  const shownElsewhere = (row) => rows.filter((r) => r !== row).flatMap((r) => r.items.map((i) => i.id));

  function choose(row, now) {
    const chosen = [];
    while (queue.waiting && chosen.length < NEW_PER_ROW) {
      const photo = queue.nextNew();
      chosen.push({ ...photo, fresh: !photo.requested, fromQueue: true });
    }
    const taken = () => chosen.map((p) => p.id);
    while (chosen.length < CANDIDATES) {
      let photo = queue.pickOld([...taken(), ...shownElsewhere(row)], now);
      // Bei wenigen Fotos darf sich eines in einer anderen Reihe wiederholen
      if (photo && taken().includes(photo.id)) photo = queue.pickOld(taken(), now);
      if (!photo || taken().includes(photo.id)) break;
      chosen.push(photo);
    }
    return chosen;
  }

  // Letzte zuerst zurücklegen, damit die Reihenfolge erhalten bleibt
  const giveBack = (photos) => [...photos].reverse().filter((p) => p.fromQueue).forEach((p) => queue.requeue(p));

  async function fill(row, now) {
    const job = (busy = { unshown: [] });
    row.stale = false;
    row.changed = now;
    lastChange = now;
    try {
      const width = layer.clientWidth - 2 * GAP;
      const height = (layer.clientHeight - GAP * (ROWS + 1)) / ROWS;
      const candidates = choose(row, now);
      const { count, widths } = fitRow(candidates.map((p) => p.w / p.h), width, height, GAP);
      const photos = candidates.slice(0, count);
      giveBack(candidates.slice(count)); // passten nicht mehr in die Reihe
      job.unshown = photos;
      photos.forEach((p) => queue.mark(p.id, now));
      const images = await Promise.all(photos.map((p) => picture(urls(p.id).klein)));
      if (!alive || busy !== job) return;
      if (photos.some((p) => !queue.has(p.id))) {
        row.stale = true; // inzwischen entfernt
        giveBack(photos);
        return;
      }
      const element = el("div", "row");
      Object.assign(element.style, { top: `${GAP + rows.indexOf(row) * (height + GAP)}px`, height: `${height}px` });
      const items = photos.map((photo, i) => {
        const frame = el("div", "pic");
        frame.style.width = `${widths[i]}px`;
        frame.append(images[i]);
        frame.dataset.id = photo.id;
        if (photo.fresh && settings().hinweis) newTag(frame);
        element.append(frame);
        return { id: photo.id, element: frame };
      });
      const old = row.element;
      row.element = element;
      row.items = items;
      layer.append(element);
      job.unshown = [];
      const last = items.map((item, i) => finished(item.element.animate(
        [{ opacity: 0, transform: "translateY(24px)" }, { opacity: 1, transform: "none" }],
        { duration: 700, delay: i * 90, easing: "cubic-bezier(.2,.7,.2,1)", fill: "backwards" },
      )));
      old?.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 500, fill: "forwards" });
      await Promise.all(last);
      old?.remove();
    } catch (error) {
      console.warn("Bildreihe kann nicht gezeigt werden", error);
    } finally {
      if (busy === job) busy = null;
    }
  }

  const oldest = () => rows.reduce((a, b) => (b.changed < a.changed ? b : a));

  return {
    start() {
      alive = true;
      busy = null;
      lastChange = 0;
      rows = Array.from({ length: ROWS }, () => ({ element: null, items: [], stale: true, changed: 0 }));
      layer.replaceChildren();
    },
    tick(now) {
      if (!alive || busy || !queue.size) return;
      const stale = rows.find((r) => r.stale);
      const since = now - lastChange;
      if (stale) {
        fill(stale, now);
      } else if (queue.waiting && since >= Math.min(NEW_EVERY, settings().standzeit) * 1000) {
        fill(oldest(), now);
      } else if (since >= settings().standzeit * 1000 && queue.size > rows.flatMap((r) => r.items).length) {
        fill(oldest(), now);
      }
    },
    add() {
      for (const row of rows) if (!row.items.length) row.stale = true;
    },
    remove(id) {
      // auch aus einer gerade ausblendenden Reihe
      layer.querySelectorAll(`[data-id="${CSS.escape(id)}"]`).forEach((e) => e.remove());
      for (const row of rows) {
        const gone = row.items.filter((i) => i.id === id);
        if (!gone.length) continue;
        gone.forEach((i) => i.element.remove());
        row.items = row.items.filter((i) => i.id !== id);
        row.stale = true;
      }
    },
    stop() {
      alive = false;
      if (busy) giveBack(busy.unshown);
      busy = null;
      rows = [];
      layer.replaceChildren();
    },
  };
}
