import { connect } from "./connection.js";
import { createLayout as heroLayout } from "./layouts/hero.js";
import { createLayout as polaroidLayout } from "./layouts/polaroid.js";
import { createLayout as rowsLayout } from "./layouts/rows.js";
import { createLayout as slideshowLayout } from "./layouts/slideshow.js";
import { createLayout as singleLayout } from "./layouts/single.js";
import { Loader } from "./loader.js";
import { createNextTracker } from "./next.js";
import { Queue } from "./queue.js";
import { startSimulator } from "./sim.js";

const SIM_LIMIT = 200; // nur für die Testbilder ohne Server
const NEW_SECONDS = 120;
const LAYOUTS = { hero: heroLayout, einzel: singleLayout, reihen: rowsLayout, polaroid: polaroidLayout, diashow: slideshowLayout };

const $ = (id) => document.getElementById(id);
const stage = $("stage"), wrap = $("wrap"), layer = $("layer"), cover = $("cover");
const params = new URLSearchParams(location.search);
const place = params.get("ort") || "1";
const queue = new Queue();
const loader = new Loader();

let settings = {
  layout: "hero", standzeit: 6, hero_zeit: 5, zoomen: true, hinweis: true, titelzeile: true,
  titel: "Fotowand", untertitel: "Die ersten Fotos erscheinen gleich hier",
  akzent: "#e4002b", hintergrund: "#101114", logo: "", max_gross: 12,
};
let paused = false;
let logoOnly = false;
let total = 0;
let wanted = new Map(); // id -> Foto laut letztem Stand
let pumping = false;
let layout = null;
let layoutName = "";
let reported = -1;
let connection = null;
const nextTracker = createNextTracker();
let promoteWhenLoaded = "";

function fit() {
  const w = wrap.clientWidth, h = wrap.clientHeight, s = Math.min(w / 1920, h / 1080);
  stage.style.transform = `translate(${(w - 1920 * s) / 2}px, ${(h - 1080 * s) / 2}px) scale(${s})`;
}
new ResizeObserver(fit).observe(wrap);

function refresh() {
  $("cnt").textContent = total;
  cover.classList.toggle("on", logoOnly || !queue.size);
  $("csub").textContent = logoOnly ? "" : settings.untertitel;
}

function setLogo(url) {
  for (const id of ["logo", "clogo"]) {
    const image = $(id);
    if ((image.getAttribute("src") ?? "") === url) continue;
    image.classList.remove("on");
    if (!url) {
      image.removeAttribute("src");
      continue;
    }
    image.onload = () => image.classList.add("on");
    image.onerror = () => image.removeAttribute("src");
    image.src = url;
  }
}

function applySettings(next) {
  settings = next;
  stage.style.setProperty("--acc", settings.akzent);
  stage.style.setProperty("--sbg", settings.hintergrund);
  stage.classList.toggle("nobar", !settings.titelzeile);
  $("ttl").textContent = $("ctitle").textContent = settings.titel;
  setLogo(settings.logo);
  queue.maxBig = settings.max_gross;
  if (layoutName !== settings.layout) {
    layout?.stop();
    layoutName = settings.layout;
    layout = (LAYOUTS[layoutName] ?? heroLayout)({ layer, queue, settings: () => settings, urls: (id) => loader.urls(id) });
    layout.start();
  }
  refresh();
}

function show(photo, isNew) {
  queue.add(photo, isNew, performance.now());
  layout.add(photo, isNew);
  refresh();
}

function forget(id) {
  queue.remove(id);
  layout.remove(id);
  loader.drop(id);
}

// Lädt fehlende Bilder nacheinander, damit sie in der Reihenfolge der Freigabe ankommen.
async function pump() {
  if (pumping) return;
  pumping = true;
  const failed = new Set();
  try {
    for (;;) {
      const photo = [...wanted.values()].find((p) => !queue.has(p.id) && !failed.has(p.id));
      if (!photo) break;
      try {
        await loader.load(photo.id);
      } catch (error) {
        console.warn("Bild noch nicht ladbar, neuer Versuch beim nächsten Stand", error);
        failed.add(photo.id);
        continue;
      }
      const latest = wanted.get(photo.id);
      if (!latest) {
        loader.drop(photo.id);
        continue;
      }
      show(latest, latest.alter <= NEW_SECONDS);
      if (promoteWhenLoaded === photo.id) {
        queue.promote(photo.id);
        promoteWhenLoaded = "";
      }
    }
  } finally {
    pumping = false; // sonst käme nach einem Fehler nie wieder ein Bild
  }
}

function onState(state) {
  applySettings(state.einstellungen);
  paused = state.pause;
  logoOnly = state.nur_logo;
  total = state.gesamt; // der Server schickt nur die, die rotieren
  const wish = nextTracker.check(state.naechstes);
  // Gewünschte Fotos bleiben, auch wenn sie älter als die neuesten sind, und stehen vorn
  const held = nextTracker.kept().reverse();
  const chosen = held.flatMap((id) => state.fotos.filter((p) => p.id === id));
  wanted = new Map([...chosen, ...state.fotos].map((p) => [p.id, p]));
  // Im Rückblick meldet der Server die gerade herausgerutschten Fotos: Sie bleiben noch im Umlauf, damit nichts
  // mitten im Bild verschwindet. Entfernte Fotos stehen nirgends mehr und verschwinden sofort.
  const trailing = new Set(state.nachlauf ?? []);
  for (const photo of queue.all()) if (!wanted.has(photo.id) && !trailing.has(photo.id)) forget(photo.id);
  if (wish) {
    if (queue.has(wish.id)) queue.promote(wish.id);
    else promoteWhenLoaded = wish.id;
  }
  refresh();
  pump();
}

setInterval(() => {
  if (layout && !paused && !logoOnly) layout.tick(performance.now());
  if (connection && queue.waiting !== reported) {
    reported = queue.waiting;
    connection.send({ warteschlange: reported });
  }
}, 200);

function fullscreen() {
  if (document.fullscreenElement) document.exitFullscreen();
  else document.documentElement.requestFullscreen?.().catch(() => {});
  keepAwake();
}
function keepAwake() {
  navigator.wakeLock?.request("screen").catch(() => {});
}
document.addEventListener("keydown", (event) => { if (event.key.toLowerCase() === "f") fullscreen(); });
document.addEventListener("dblclick", fullscreen);
document.addEventListener("visibilitychange", () => { if (!document.hidden) keepAwake(); });
let idle = 0;
document.addEventListener("mousemove", () => {
  document.body.classList.remove("idle");
  clearTimeout(idle);
  idle = setTimeout(() => document.body.classList.add("idle"), 3000);
});
keepAwake();

applySettings(settings);
if (params.has("sim")) {
  startSimulator(({ photo, urls }) => {
    loader.put(photo.id, urls);
    total++;
    show(photo, true);
    for (const old of queue.all().slice(0, -SIM_LIMIT)) forget(old.id);
  });
} else {
  connection = connect(`/ws/display?ort=${encodeURIComponent(place)}`, onState, (status) => {
    stage.classList.toggle("offline", status !== "online");
    if (status !== "online") reported = -1;
  });
}
