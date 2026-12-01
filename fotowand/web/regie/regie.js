import { connect } from "/static/display/connection.js";
import { createDisplayPanel } from "/static/regie/anzeige.js";
import { confirmTwice } from "/static/regie/confirm.js";
import { createFilterPanel } from "/static/regie/filter.js";

const $ = (id) => document.getElementById(id);
let connection = null;
let state = null;
let tab = "wartet";
const PAGE = 200; // so viele gezeigte Fotos kommen auf einmal
let wantedShown = PAGE;
const cards = { wartet: new Map(), frei: new Map() };

function showLogin(message = "") {
  connection?.stop();
  connection = null;
  $("app").hidden = true;
  $("login").hidden = false;
  $("loginError").textContent = message;
  $("pin").focus();
}

async function post(url, body) {
  return fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}

async function act(aktion, extra = {}) {
  $("error").textContent = "";
  try {
    const response = await post("/api/aktion", { aktion, ...extra });
    if (response.status === 401) showLogin("Bitte neu anmelden.");
    else if (!response.ok) $("error").textContent = "Die Aktion hat nicht geklappt.";
    else return (await response.json()).ok !== false;
  } catch {
    $("error").textContent = "Keine Verbindung, die Aktion wurde nicht ausgeführt.";
  }
  return false;
}

function button(text, className) {
  const element = document.createElement("button");
  element.type = "button";
  element.className = className;
  element.textContent = text;
  return element;
}

function removeButton(label, id) {
  const element = button(label, "weg");
  confirmTwice(element, label, () => act("entfernen", { id }));
  return element;
}

function nextButton(id) {
  const element = button("Als Nächstes", "naechstes");
  element.addEventListener("click", async () => {
    const done = await act("naechstes", { id });
    element.textContent = done ? "Gewählt ✓" : "Ging nicht";
    setTimeout(() => (element.textContent = "Als Nächstes"), 2000);
  });
  return element;
}

function card(kind, photo) {
  const figure = document.createElement("figure");
  const image = new Image();
  image.loading = "lazy";
  image.alt = photo.name;
  image.src = `/bild/${photo.id}/klein`;
  const frame = kind === "wartet" ? button("", "bild") : document.createElement("div");
  frame.className = "bild";
  frame.append(image);
  if (kind === "wartet") {
    frame.title = "Antippen gibt das Bild frei";
    frame.addEventListener("click", () => act("freigeben", { id: photo.id }));
  }
  const caption = document.createElement("figcaption");
  caption.textContent = photo.name;
  figure.append(frame, caption);
  if (kind === "frei") figure.append(nextButton(photo.id));
  figure.append(removeButton(kind === "wartet" ? "Verwerfen" : "Entfernen", photo.id));
  return figure;
}

// Vorhandene Karten bleiben stehen: kein Flackern, kein verlorener erster Tipp.
function update(kind, photos) {
  const grid = document.querySelector(`#${kind} .karten`);
  const known = cards[kind];
  const wanted = new Set(photos.map((p) => p.id));
  for (const [id, element] of known) {
    if (!wanted.has(id)) {
      element.remove();
      known.delete(id);
    }
  }
  photos.forEach((photo, index) => {
    let element = known.get(photo.id);
    if (!element) known.set(photo.id, (element = card(kind, photo)));
    if (grid.children[index] !== element) grid.insertBefore(element, grid.children[index] ?? null);
  });
}

const filterPanel = createFilterPanel({ root: $("filter"), onLogin: () => showLogin("Bitte neu anmelden.") });

const displayPanel = createDisplayPanel({ root: $("anzeige"), onLogin: () => showLogin("Bitte neu anmelden.") });

function selectTab(name) {
  tab = name;
  for (const element of document.querySelectorAll("[data-tab]")) {
    element.setAttribute("aria-pressed", element.dataset.tab === name);
    $(element.dataset.tab).hidden = element.dataset.tab !== name;
  }
  if (name === "filter") filterPanel.open();
  if (name === "anzeige") displayPanel.open();
}

function render(next) {
  state = next;
  for (const element of document.querySelectorAll("[data-mode]")) {
    element.setAttribute("aria-pressed", element.dataset.mode === state.modus);
  }
  $("pause").setAttribute("aria-pressed", state.pause);
  $("logo").setAttribute("aria-pressed", state.nur_logo);
  const s = state.status;
  const displays = s.anzeigen.length ? s.anzeigen.map((a) => a.name).join(", ") : "keine";
  $("status").textContent =
    `Filter ${s.filter} · ${s.bilder} gezeigt · ${s.warten} warten · ${s.aussortiert} aussortiert · ` +
    `Warteschlange ${s.warteschlange} · Anzeigen: ${displays}`;
  $("hints").replaceChildren(...s.hinweise.map((text) => {
    const item = document.createElement("li");
    item.textContent = text;
    return item;
  }));
  $("nWait").textContent = state.wartet.length;
  $("nShown").textContent = state.frei.length;
  $("nRejected").textContent = s.aussortiert;
  filterPanel.rejectedCount(s.aussortiert);
  filterPanel.progress(s.pruefung);
  $("all").hidden = !state.wartet.length;
  update("wartet", state.wartet);
  update("frei", state.frei);
  $("nWait").textContent = s.warten;
  $("nShown").textContent = s.bilder;
  $("all").hidden = !s.warten;
  $("mehr").hidden = s.bilder <= state.frei.length;
  $("weitere").hidden = s.warten <= state.wartet.length;
  $("weitere").textContent = `Weitere ${s.warten - state.wartet.length} warten. „Alle freigeben“ gilt auch für sie.`;
  $("undoDay").hidden = !state.tag_rueckgaengig;
}

function start() {
  connection?.stop();
  connection = connect("/ws/regie", (next) => {
    $("login").hidden = true;
    $("app").hidden = false;
    // nach einem Neuverbinden wieder so viele Fotos anfordern wie zuvor
    if (wantedShown > PAGE && next.frei.length < Math.min(wantedShown, next.status.bilder)) {
      connection?.send({ gezeigt: wantedShown });
    }
    render(next);
  }, (status) => {
    if (status === "login") showLogin();
    $("offline").hidden = status !== "offline";
    if (status === "offline" && !state) $("app").hidden = false;
  });
}

$("login").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const response = await post("/api/login", { pin: $("pin").value.trim() });
    if (response.ok) {
      $("pin").value = "";
      start();
    } else {
      $("loginError").textContent = response.status === 429
        ? "Zu viele Versuche, bitte eine Minute warten." : "Falsche PIN.";
    }
  } catch {
    $("loginError").textContent = "Keine Verbindung zum Laptop.";
  }
});

for (const element of document.querySelectorAll("[data-mode]")) {
  element.addEventListener("click", () => act("modus", { wert: element.dataset.mode }));
}
for (const element of document.querySelectorAll("[data-tab]")) {
  element.addEventListener("click", () => selectTab(element.dataset.tab));
}
$("pause").addEventListener("click", () => act("pause", { wert: !state.pause }));
$("logo").addEventListener("click", () => act("nur_logo", { wert: !state.nur_logo }));
confirmTwice($("all"), "Alle freigeben", () => act("alle_freigeben"));

$("mehr").addEventListener("click", () => {
  wantedShown += PAGE;
  connection?.send({ gezeigt: wantedShown });
});
confirmTwice($("newDay"), "Neuer Tag beginnen", () => {
  wantedShown = PAGE;
  act("neuer_tag");
});
$("undoDay").addEventListener("click", () => act("tag_zurueck"));

selectTab(tab);
start();
