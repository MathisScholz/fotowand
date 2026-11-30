// "Klassische Diashow": ein Bild ganz sichtbar, sanft überblendet, der Reihe nach. Neue zuerst.
import { el, finished, newTag, picture } from "./common.js";

const FADE_MS = 1000;

export function createLayout({ layer, queue, settings, urls }) {
  let current = null; // { id, element }
  let loading = null;
  let cursor = 0; // laufende Nummer des letzten Bildes in der Reihe
  let next = 0;
  let alive = false;

  async function show(photo, fromQueue, now) {
    const job = (loading = { id: photo.id, photo, fromQueue });
    queue.mark(photo.id, now);
    try {
      const image = await picture(urls(photo.id).gross);
      if (!alive || loading !== job) return;
      const slide = el("div", "show");
      slide.dataset.id = photo.id;
      slide.append(image);
      if (fromQueue && !photo.requested && settings().hinweis) newTag(slide);
      layer.append(slide);
      const old = current?.element;
      current = { id: photo.id, element: slide };
      if (!fromQueue) cursor = photo.seq;
      const hold = queue.waiting > 4 ? Math.max(3, settings().standzeit / 2) : settings().standzeit;
      next = performance.now() + hold * 1000;
      finished(slide.animate([{ opacity: 0 }, { opacity: 1 }], { duration: FADE_MS })).then(() => old?.remove());
    } catch (error) {
      console.warn("Bild kann nicht gezeigt werden", error);
      if (!fromQueue) cursor = photo.seq; // nicht an einem kaputten Bild hängen bleiben
    } finally {
      if (loading === job) loading = null;
    }
  }

  return {
    start() {
      alive = true;
      current = loading = null;
      cursor = next = 0;
      layer.replaceChildren();
    },
    tick(now) {
      if (!alive || loading || !queue.size || now < next) return;
      if (queue.waiting) {
        show(queue.nextNew(), true, now);
        return;
      }
      const photo = queue.after(cursor);
      if (photo.id === current?.id) {
        cursor = photo.seq;
        next = queue.size < 2 ? now + 1000 : 0; // dasselbe Bild nicht noch einmal einblenden
      } else {
        show(photo, false, now);
      }
    },
    add() {},
    remove(id) {
      if (loading?.id === id) loading = null;
      layer.querySelectorAll(`[data-id="${CSS.escape(id)}"]`).forEach((e) => e.remove());
      if (current?.id === id) {
        current = null;
        next = 0;
      }
    },
    stop() {
      alive = false;
      if (loading?.fromQueue) queue.requeue(loading.photo);
      current = loading = null;
      layer.replaceChildren();
    },
  };
}
