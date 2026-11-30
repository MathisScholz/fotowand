// "Polaroid-Stapel": Karten fallen leicht verdreht auf den Tisch, neue erst groß in der Mitte.
import { el, finished, picture } from "./common.js";

const MAX_CARDS = 12;
const COLUMNS = 4;
const LINES = 3;
const BORDER = 18;
const CAPTION = 54;
const FILL_EVERY = 1.2; // Sekunden, bis der Tisch voll ist

const between = (value, low, high) => Math.min(Math.max(value, low), high);

export function createLayout({ layer, queue, settings, urls }) {
  let cards = [];
  let busy = null;
  let alive = false;
  let next = 0;
  let landed = 0; // wann die letzte Karte lag
  let slots = [];

  function slot() {
    if (!slots.length) {
      slots = Array.from({ length: COLUMNS * LINES }, (_, i) => i).sort(() => Math.random() - 0.5);
    }
    return slots.pop();
  }

  function place(width, height) {
    const index = slot();
    const W = layer.clientWidth, H = layer.clientHeight;
    const x = ((index % COLUMNS) + 0.5) * (W / COLUMNS) + (Math.random() - 0.5) * 120;
    const y = (Math.floor(index / COLUMNS) + 0.5) * (H / LINES) + (Math.random() - 0.5) * 80;
    return {
      x: between(x, width / 2 + 30, W - width / 2 - 30),
      y: between(y, height / 2 + 30, H - height / 2 - 30),
      turn: (Math.random() - 0.5) * 14,
    };
  }

  async function drop(photo, isNew, wished, fromQueue = false) {
    const job = (busy = { photo, fromQueue, shown: false });
    queue.mark(photo.id, performance.now());
    try {
      const image = await picture(urls(photo.id).klein);
      if (!alive || busy !== job || !queue.has(photo.id)) return;
      const ratio = photo.w / photo.h;
      const imageWidth = Math.min(560, 440 * ratio), imageHeight = imageWidth / ratio;
      const width = imageWidth + 2 * BORDER, height = imageHeight + BORDER + CAPTION;
      const { x, y, turn } = place(width, height);
      const card = el("div", "card");
      card.dataset.id = photo.id;
      Object.assign(card.style, {
        left: `${x - width / 2}px`, top: `${y - height / 2}px`, width: `${width}px`, transform: `rotate(${turn}deg)`,
      });
      image.style.height = `${imageHeight}px`;
      const caption = el("div", "caption");
      if (isNew && settings().hinweis) caption.textContent = "Gerade aufgenommen";
      card.append(image, caption);

      // Dasselbe Foto liegt nie zweimal auf dem Tisch
      cards.filter((c) => c.dataset.id === photo.id).forEach((c) => c.remove());
      cards = [...cards.filter((c) => c.dataset.id !== photo.id), card];
      // "Gerade aufgenommen" trägt immer nur die oberste Karte
      layer.querySelectorAll(".card .caption").forEach((c) => (c.textContent = ""));
      layer.append(card);
      job.shown = true;

      const end = { opacity: 1, transform: `rotate(${turn}deg)` };
      let frames = [{ opacity: 0, transform: `translate(0px, -70px) rotate(${turn * 2}deg) scale(1.3)` }, end];
      let duration = 900;
      if (isNew || wished) {
        const big = Math.min(1.7, (layer.clientHeight * 0.85) / height);
        const middle = `translate(${layer.clientWidth / 2 - x}px, ${layer.clientHeight / 2 - y}px) scale(${big})`;
        frames = [
          { opacity: 0, transform: middle, offset: 0 },
          { opacity: 1, transform: middle, offset: 0.18 },
          { opacity: 1, transform: middle, offset: 0.72 },
          { ...end, offset: 1 },
        ];
        duration = (queue.waiting > 4 ? 2 : Math.max(2, settings().hero_zeit)) * 1000;
      }
      await finished(card.animate(frames, { duration, easing: "ease-in-out" }));
      if (!alive || busy !== job) return;
      while (cards.length > MAX_CARDS) {
        const old = cards.shift();
        finished(old.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 700, fill: "forwards" }))
          .then(() => old.remove());
      }
    } catch (error) {
      console.warn("Karte kann nicht gezeigt werden", error);
    } finally {
      if (busy === job) {
        busy = null;
        const filling = !queue.waiting && cards.length < Math.min(queue.size, MAX_CARDS);
        landed = performance.now();
        next = landed + (filling ? FILL_EVERY : settings().standzeit) * 1000;
      }
    }
  }

  return {
    start() {
      alive = true;
      cards = [];
      slots = [];
      busy = null;
      next = 0;
      landed = 0;
      layer.replaceChildren();
    },
    tick(now) {
      if (!alive || busy || !queue.size) return;
      if (queue.waiting && now >= landed + 600) {
        const photo = queue.nextNew();
        drop(photo, !photo.requested, photo.requested, true);
      } else if (now >= next && (queue.size > 1 || !cards.length)) {
        drop(queue.pickOld(cards.map((c) => c.dataset.id), now), false, false);
      }
    },
    add() {},
    remove(id) {
      cards.filter((c) => c.dataset.id === id).forEach((c) => c.remove());
      cards = cards.filter((c) => c.dataset.id !== id);
      layer.querySelectorAll(`[data-id="${CSS.escape(id)}"]`).forEach((e) => e.remove());
    },
    stop() {
      alive = false;
      if (busy?.fromQueue && !busy.shown) queue.requeue(busy.photo);
      busy = null;
      cards = [];
      layer.replaceChildren();
    },
  };
}
