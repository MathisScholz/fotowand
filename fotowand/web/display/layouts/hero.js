// "Hero + Raster": Ein neues Bild erscheint groß über der Collage und fliegt dann in eine Zelle.
import { flipFrames } from "../flip.js";
import { el, finished, newTag, picture } from "./common.js";

const CELLS = 24;
const SWAP_EVERY = 2600;

export function createLayout({ layer, queue, settings, urls }) {
  let cells = [];
  let dim = null;
  let job = null; // das gerade große Bild
  let alive = false;
  let lastHero = 0;
  let lastSwap = 0;
  const lastCells = [];

  const visible = () => cells.map((c) => c.dataset.id).filter(Boolean);

  function clearCell(cell) {
    cell.dataset.id = "";
    cell.replaceChildren();
  }

  async function setCell(cell, photo, fade) {
    cell.dataset.id = photo.id;
    let image;
    try {
      image = await picture(urls(photo.id).klein);
    } catch {
      if (cell.dataset.id === photo.id) clearCell(cell);
      return;
    }
    if (cell.dataset.id !== photo.id) return;
    if (!fade) {
      cell.replaceChildren(image);
      return;
    }
    cell.append(image);
    await finished(image.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 900 }));
    while (image.isConnected && cell.firstChild !== image) cell.firstChild.remove();
  }

  function freeCell() {
    const empty = cells.find((c) => !c.dataset.id);
    if (empty) return empty;
    const choices = cells.filter((c) => !lastCells.includes(c));
    const cell = choices[Math.floor(Math.random() * choices.length)];
    lastCells.push(cell);
    if (lastCells.length > 8) lastCells.shift();
    return cell;
  }

  function endJob(current) {
    current.cancelled = true;
    clearTimeout(current.timer);
    current.wake?.();
    current.element?.remove();
    if (job !== current) return;
    job = null;
    dim.classList.remove("on");
    lastHero = lastSwap = performance.now();
  }

  async function hero(photo, isNew, fromQueue = false) {
    const current = (job = { id: photo.id, cancelled: false, photo, fromQueue, shown: false });
    queue.mark(photo.id, performance.now());
    try {
      const image = await picture(urls(photo.id).gross);
      if (current.cancelled) return;
      const W = layer.clientWidth, H = layer.clientHeight, ratio = photo.w / photo.h;
      const w = Math.min(W * 0.8, H * 0.88 * ratio), h = w / ratio;
      const from = { x: (W - w) / 2, y: (H - h) / 2, w, h };

      const box = (current.element = el("div", "hero"));
      Object.assign(box.style, { left: `${from.x}px`, top: `${from.y}px`, width: `${w}px`, height: `${h}px` });
      const shade = el("div", "shade");
      const clip = el("div", "clip");
      clip.append(image);
      box.append(shade, clip);
      const tag = isNew && settings().hinweis ? newTag(box) : null;
      layer.append(box);
      current.shown = true;
      dim.classList.add("on");

      await finished(box.animate(
        [{ opacity: 0, transform: `translate(${w * 0.05}px, ${h * 0.05}px) scale(.9)` }, { opacity: 1, transform: "none" }],
        { duration: 850, easing: "cubic-bezier(.2,.7,.2,1)" },
      ));
      if (current.cancelled) return;

      const hold = queue.waiting > 4 ? Math.min(settings().hero_zeit, 2.5) : settings().hero_zeit;
      await new Promise((resolve) => {
        current.wake = resolve;
        current.timer = setTimeout(resolve, hold * 1000);
      });
      if (current.cancelled) return;

      const cell = freeCell();
      const to = { x: cell.offsetLeft, y: cell.offsetTop, w: cell.offsetWidth, h: cell.offsetHeight };
      const options = { duration: 1150, easing: "linear", fill: "forwards" };
      tag?.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 300, fill: "forwards" });
      shade.animate([{ opacity: 1 }, { opacity: 0 }], options);
      dim.classList.remove("on");
      const frames = flipFrames(from, to);
      image.animate(frames.img, options);
      await finished(box.animate(frames.box, options));
      if (current.cancelled) return;
      await setCell(cell, photo, false);
    } catch (error) {
      console.warn("Bild kann nicht gezeigt werden", error);
    } finally {
      endJob(current);
    }
  }

  return {
    start() {
      alive = true;
      const grid = el("div", "grid");
      cells = Array.from({ length: CELLS }, () => {
        const cell = el("div", "cell");
        cell.dataset.id = "";
        grid.append(cell);
        return cell;
      });
      dim = el("div", "dim");
      layer.replaceChildren(grid, dim);
      lastHero = performance.now();
      lastSwap = 0;
      queue.all().slice(-CELLS).forEach((photo, i) => setCell(cells[i], photo, false));
    },
    tick(now) {
      if (!alive || job || !queue.size) return;
      if (queue.waiting) {
        const photo = queue.nextNew();
        hero(photo, !photo.requested, true);
      } else if (queue.size >= 3 && now - lastHero > settings().standzeit * 2000) {
        hero(queue.pickOld([], now), false);
      } else if (queue.size > 1 && now - lastSwap > SWAP_EVERY) {
        lastSwap = now;
        setCell(freeCell(), queue.pickOld(visible(), now), true);
      }
    },
    add(photo, isNew) {
      const empty = cells.find((c) => !c.dataset.id);
      if (!isNew && empty) setCell(empty, photo, false);
    },
    remove(id) {
      cells.filter((c) => c.dataset.id === id).forEach(clearCell);
      if (job?.id === id) endJob(job);
    },
    stop() {
      alive = false;
      if (job?.fromQueue && !job.shown) queue.requeue(job.photo);
      if (job) endJob(job);
      cells.forEach(clearCell);
    },
  };
}
