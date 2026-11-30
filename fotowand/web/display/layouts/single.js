// "Einzelbild mit Bewegung": Überblendungen, langsames Zoomen, weicher Hintergrund.
import { el, newTag, picture } from "./common.js";

export function createLayout({ layer, queue, settings, urls }) {
  let current = null; // { id, element }
  let loading = null;
  let next = 0;
  let alive = false;

  async function show(photo, isNew, now, fromQueue = false) {
    const job = (loading = { id: photo.id, photo, fromQueue });
    queue.mark(photo.id, now);
    try {
      const source = urls(photo.id);
      const [back, front] = await Promise.all([picture(source.grund, "bgi"), picture(source.gross)]);
      if (!alive || loading !== job) return;
      const slide = el("div", "slide");
      slide.dataset.id = photo.id;
      const foreground = el("div", "fg");
      foreground.append(front);
      slide.append(back, foreground);
      if (isNew && settings().hinweis) newTag(slide);
      layer.append(slide);
      slide.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 1200, easing: "ease-out" });
      const hold = queue.waiting > 4 ? Math.max(3, settings().standzeit / 2) : settings().standzeit;
      if (settings().zoomen) {
        const dx = (Math.random() - 0.5) * 50, dy = (Math.random() - 0.5) * 30;
        foreground.animate(
          [{ transform: "scale(1)" }, { transform: `scale(1.07) translate(${dx}px, ${dy}px)` }],
          { duration: (hold + 1.5) * 1000, fill: "forwards" },
        );
      }
      const old = current?.element;
      if (old) setTimeout(() => old.remove(), 1300);
      current = { id: photo.id, element: slide };
      next = performance.now() + hold * 1000;
    } catch (error) {
      console.warn("Bild kann nicht gezeigt werden", error);
    } finally {
      if (loading === job) loading = null;
    }
  }

  return {
    start() {
      alive = true;
      layer.replaceChildren();
      current = loading = null;
      next = 0;
    },
    tick(now) {
      if (!alive || loading || !queue.size || now < next) return;
      if (queue.waiting) {
        const photo = queue.nextNew();
        show(photo, !photo.requested, now, true);
      } else if (current && queue.size < 2) {
        next = now + 1000;
      } else {
        show(queue.pickOld(current ? [current.id] : [], now), false, now);
      }
    },
    add() {},
    remove(id) {
      if (loading?.id === id) loading = null;
      // Auch ein gerade ausblendendes Bild muss sofort weg
      for (const slide of [...layer.children]) {
        if (slide.dataset.id === id) slide.remove();
      }
      if (current?.id === id) {
        current = null;
        next = 0;
      }
    },
    stop() {
      alive = false;
      if (loading?.fromQueue) queue.requeue(loading.photo);
      loading = null;
      layer.replaceChildren();
    },
  };
}
