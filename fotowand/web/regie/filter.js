// Reiter "Filter": Werte einstellen, Wirkung sehen, einzelne aussortierte Fotos zeigen.
// Gerechnet wird nur auf dem Laptop, hier wird angezeigt.
import { confirmTwice } from "/static/regie/confirm.js";
import { createSliderState } from "/static/regie/filter-state.js";

const DEBOUNCE_MS = 300;

export function createFilterPanel({ root, onLogin }) {
  const find = (selector) => root.querySelector(selector);
  const inputs = new Map();
  const cards = new Map();
  let info = null;
  let state = createSliderState({});
  let timer = 0;
  let latest = 0;
  let count = null;
  let passing = 0;
  let checking = false;
  let refreshButton = () => {};

  const recheckLabel = () =>
    checking ? "Prüfung läuft …"
      : state.dirty ? "Aussortierte neu prüfen: erst „Werte übernehmen“"
      : passing ? `Aussortierte neu prüfen: ${passing} passende zeigen`
      : "Aussortierte neu prüfen: zurzeit passt keines";

  function updateButton() {
    find("#neupruefen").disabled = checking || state.dirty || !passing;
    refreshButton();
  }

  const message = (text = "") => (find("#filterMeldung").textContent = text);

  async function call(url, body) {
    const options = body === undefined
      ? {}
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
    let response;
    try {
      response = await fetch(url, options);
    } catch {
      message("Keine Verbindung zum Laptop.");
      return null;
    }
    const answer = await response.json().catch(() => null);
    if (response.status === 401) onLogin();
    else if (!response.ok) message(typeof answer?.detail === "string" ? answer.detail : "Das hat nicht geklappt.");
    return response.ok ? answer : null;
  }

  const values = () => state.values();

  // Der Regler läuft immer von streng (links) nach locker (rechts)
  const toPosition = (slider, value) => (slider.locker === "klein" ? slider.max + slider.min - value : value);
  const toValue = (slider, position) => Math.round(toPosition(slider, position) * 100) / 100;

  function label(key) {
    inputs.get(key).output.textContent = String(state.values()[key]).replace(".", ",");
  }

  function set(next) {
    for (const [key, { input, slider }] of inputs) {
      input.value = toPosition(slider, next[key]);
      label(key);
    }
    markPreset();
  }

  function markPreset() {
    const now = values();
    for (const button of find(".vorgaben").children) {
      const preset = info.voreinstellungen[button.textContent];
      button.setAttribute("aria-pressed", Object.keys(now).every((k) => Math.abs(preset[k] - now[k]) < 0.001));
    }
  }

  function build() {
    inputs.clear();
    find(".regler").replaceChildren(...info.regler.map((slider) => {
      const row = document.createElement("label");
      row.innerHTML = "<span><b></b><output></output></span><input type=range><small><i>streng</i><i>locker</i></small>";
      row.querySelector("b").textContent = slider.label;
      const input = row.querySelector("input");
      Object.assign(input, { min: slider.min, max: slider.max, step: slider.step });
      inputs.set(slider.key, { input, slider, output: row.querySelector("output") });
      input.addEventListener("input", () => {
        state.change(slider.key, toValue(slider, +input.value));
        label(slider.key);
        markPreset();
        schedule();
      });
      return row;
    }));
    find(".vorgaben").replaceChildren(...Object.keys(info.voreinstellungen).map((name) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = name;
      button.addEventListener("click", () => {
        // Eine Voreinstellung darf nicht an engen Reglergrenzen hängen bleiben
        state.replace(info.voreinstellungen[name]);
        set(state.values());
        schedule();
      });
      return button;
    }));
  }

  function card(photo) {
    const figure = document.createElement("figure");
    const frame = document.createElement("div");
    frame.className = "bild";
    const image = new Image();
    image.loading = "lazy";
    image.alt = photo.name;
    image.src = `/api/aussortiert/${photo.id}/bild`;
    image.onerror = () => image.replaceWith("keine Vorschau");
    frame.append(image);
    const caption = document.createElement("figcaption");
    caption.textContent = photo.name;
    const reason = document.createElement("div");
    reason.className = "grund";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "weg";
    confirmTwice(button, "Zeigen", async () => {
      button.disabled = true;
      const answer = await call("/api/filter/zeigen", { id: photo.id });
      button.disabled = false;
      if (!answer) return;
      message(answer.meldung);
      preview();
    });
    figure.append(frame, caption, reason, button);
    return figure;
  }

  function render(result) {
    passing = result.kaemen_durch;
    updateButton();
    const unknown = result.ohne_messwerte ? ` (${result.ohne_messwerte} ältere ohne Messwerte)` : "";
    find("#wirkung").textContent = result.gesamt
      ? `Mit diesen Werten kämen ${result.kaemen_durch} von ${result.gesamt} aussortierten Fotos durch.${unknown}`
      : `Noch keine aussortierten Fotos mit Messwerten.${unknown}`;
    const grid = find(".karten");
    const wanted = new Set(result.bilder.map((p) => p.id));
    for (const [id, element] of cards) {
      if (!wanted.has(id)) {
        element.remove();
        cards.delete(id);
      }
    }
    result.bilder.forEach((photo, index) => {
      let element = cards.get(photo.id);
      if (!element) cards.set(photo.id, (element = card(photo)));
      const reason = element.querySelector(".grund");
      reason.classList.toggle("ok", photo.jetzt_ok === true);
      reason.textContent = photo.jetzt_ok === true
        ? "käme jetzt durch"
        : photo.jetzt_ok === null ? "ohne Messwerte" : photo.gruende.join(", ");
      if (grid.children[index] !== element) grid.insertBefore(element, grid.children[index] ?? null);
    });
  }

  // Nur die Antwort auf die neueste Anfrage zählt
  async function preview() {
    if (!info) return;
    const mine = ++latest;
    const result = await call("/api/filter/vorschau", { werte: values() });
    if (result && mine === latest) render(result);
  }

  function schedule() {
    updateButton();
    message();
    clearTimeout(timer);
    timer = setTimeout(preview, DEBOUNCE_MS);
  }

  async function load() {
    const next = await call("/api/filter");
    if (!next) return;
    info = next;
    state = createSliderState(info.werte);
    build();
    set(info.werte);
    message(info.fehler);
    await preview();
  }

  async function store(werte, done) {
    const answer = await call("/api/filter/werte", { werte });
    if (!answer) return;
    await load();
    message(done);
  }

  refreshButton = confirmTwice(find("#neupruefen"), recheckLabel, async () => {
    const answer = await call("/api/filter/neu_pruefen", {});
    if (answer) message(answer.meldung);
  });
  updateButton();

  find("#uebernehmen").addEventListener("click", () => store(values(), "Übernommen. Gilt ab dem nächsten Foto."));
  find("#zuruecksetzen").addEventListener("click", () => store(null, "Es gelten wieder die Werte aus config.toml."));

  return {
    // Noch nicht übernommene Reglerstellungen überstehen den Reiterwechsel
    open: () => (info && state.dirty ? preview() : load()),
    // Stand des Prüflaufs aus dem Laptop
    progress(run) {
      const wasChecking = checking;
      checking = !!run?.laeuft;
      find("#pruefung").textContent = !run ? ""
        : checking && run.gesamt ? `${run.fertig} von ${run.gesamt} Fotos bearbeitet …`
        : run.text;
      updateButton();
      if (wasChecking && !checking && !root.hidden) preview();
    },
    rejectedCount(next) {
      if (count !== null && next !== count && !root.hidden) preview();
      count = next;
    },
  };
}
