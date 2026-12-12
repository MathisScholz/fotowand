// Reiter "Anzeige": Einstellungen je Ort, Logo und Voreinstellungen. Änderungen wirken sofort.
import { confirmTwice } from "/static/regie/confirm.js";

export function createDisplayPanel({ root, onLogin }) {
  const find = (selector) => root.querySelector(selector);
  const form = find(".felder");
  const places = find("[data-ort]");
  let place = "1";
  let latest = 0;
  let sending = Promise.resolve(); // Änderungen nacheinander, damit keine die andere überholt

  const message = (text = "") => (find("[data-meldung]").textContent = text);
  const query = () => `?ort=${encodeURIComponent(place)}`;

  async function call(url, options = {}) {
    let response;
    try {
      response = await fetch(url, options);
    } catch {
      message("Keine Verbindung zum Laptop.");
      return null;
    }
    if (response.status === 401) {
      onLogin();
      return null;
    }
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      message(typeof body.detail === "string" ? body.detail : "Das hat nicht geklappt.");
      return null;
    }
    return body;
  }

  const post = (url, body) =>
    call(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

  function option(value, label) {
    const element = document.createElement("option");
    element.value = value;
    element.textContent = label;
    return element;
  }

  function presetRow(name) {
    const row = document.createElement("li");
    const label = document.createElement("span");
    label.textContent = name;
    const load = document.createElement("button");
    const remove = document.createElement("button");
    load.type = remove.type = "button";
    confirmTwice(load, "Laden", () => preset("laden", name));
    confirmTwice(remove, "Löschen", () => preset("loeschen", name));
    row.append(label, load, remove);
    return row;
  }

  async function load() {
    const mine = ++latest;
    const info = await call(`/api/anzeige${query()}`);
    if (!info || mine !== latest) return;
    places.replaceChildren(...info.orte.map((id) => option(id, info.namen[id])));
    place = info.ort;
    places.value = place;
    for (const [key, value] of Object.entries(info.werte)) {
      const field = form.elements[key];
      if (field.type === "checkbox") field.checked = value;
      else field.value = value;
    }
    // Ein verbundenes Display folgt Display 1: Hier lässt sich dann nichts ändern
    const linked = !!info.verbunden;
    find("[data-verbinden]").hidden = place === "1";
    find("[data-verbunden]").checked = linked;
    find("[data-verbunden-hinweis]").hidden = !linked;
    const logo = find("[data-logo]");
    logo.hidden = !info.logo;
    find("[data-kein-logo]").hidden = !!info.logo;
    if (info.logo) logo.src = info.logo;
    find("[data-vorlagen]").replaceChildren(...info.vorlagen.map(presetRow));
    // erst jetzt sperren, damit auch die neu angelegten Knöpfe der Voreinstellungen erfasst sind;
    // "Zurücksetzen" würde sonst die Verbindung und die eigenen Werte löschen
    for (const control of root.querySelectorAll(".felder input, .felder select, [data-datei], [data-logo-weg], [data-vorlagen] button, [data-speichern] button, [data-zuruecksetzen]")) {
      control.disabled = linked;
    }
    if (info.fehler) message(info.fehler);
  }

  async function preset(aktion, name) {
    message();
    if (await post("/api/anzeige/vorlage", { aktion, name, ort: place })) await load();
  }

  const read = (field) =>
    field.type === "checkbox" ? field.checked : field.type === "number" ? Number(field.value) : field.value;

  // Nur das geänderte Feld senden: so bleibt alles andere, wie es in config.toml steht
  form.addEventListener("change", (event) => {
    const field = event.target;
    const ort = place;
    message();
    if (field.type === "number" && (field.value === "" || !field.checkValidity())) {
      message(`Bitte eine Zahl zwischen ${field.min} und ${field.max}.`);
      return;
    }
    const whole = field.name === "max_gross" || field.name === "rotation";
    const value = whole ? Math.round(read(field)) : read(field);
    sending = sending
      .then(async () => {
        if (!(await post("/api/anzeige", { ort, werte: { [field.name]: value } }))) await load();
      })
      // ein Fehler darf die Kette nicht für immer anhalten
      .catch(() => message("Das hat nicht geklappt."));
  });
  form.addEventListener("submit", (event) => event.preventDefault());

  places.addEventListener("change", () => {
    place = places.value;
    message();
    load();
  });
  find("[data-verbunden]").addEventListener("change", async (event) => {
    message();
    const wanted = event.target.checked;
    await sending; // eine eben geänderte Einstellung kommt zuerst an
    if (!(await post("/api/anzeige/verbinden", { ort: place, verbunden: wanted }))) event.target.checked = !wanted;
    await load();
  });
  find("[data-datei]").addEventListener("change", async (event) => {
    const file = event.target.files[0];
    event.target.value = "";
    if (!file) return;
    message("Logo wird hochgeladen …");
    if (await call(`/api/anzeige/logo${query()}`, { method: "PUT", body: file })) {
      message();
      await load();
    }
  });
  confirmTwice(find("[data-logo-weg]"), "Logo entfernen", async () => {
    if (await call(`/api/anzeige/logo${query()}`, { method: "DELETE" })) await load();
  });
  find("[data-speichern]").addEventListener("submit", async (event) => {
    event.preventDefault();
    const input = find("[data-name]");
    await sending;
    await preset("speichern", input.value.trim());
    input.value = "";
  });
  confirmTwice(find("[data-zuruecksetzen]"), "Dieses Display auf config.toml zurücksetzen", async () => {
    message();
    if (await post("/api/anzeige", { ort: place, werte: null })) await load();
  });

  return { open: load };
}
