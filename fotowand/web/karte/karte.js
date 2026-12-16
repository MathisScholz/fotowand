// Statusseite für die Fotografen: nur Anzeige, keine Knöpfe.
const $ = (id) => document.getElementById(id);
const TITLES = {
  warten: "Bitte Karte einstecken",
  kopiert: "Karte wird kopiert",
  fertig: "Fertig",
  fehler: "Achtung",
  steht: "Kartenteil steht",
};

const count = (n, one, many) => `${n} ${n === 1 ? one : many}`;

const older = (n) => (n ? ` ${count(n, "älteres Foto", "ältere Fotos")} übersprungen.` : "");

function render(status) {
  const state = status.zustand in TITLES ? status.zustand : "steht";
  document.body.dataset.zustand = state;
  $("title").textContent = TITLES[state];
  $("count").textContent = state === "kopiert" ? (status.zu_kopieren ? `${status.fertig} von ${status.zu_kopieren}` : "Karte wird gelesen")
    : state === "fertig" ? count(status.neu, "neues Foto", "neue Fotos") : "";
  $("bar").hidden = state !== "kopiert";
  $("bar").max = status.zu_kopieren || 1;
  $("bar").value = status.fertig || 0;
  $("text").textContent = state === "warten" ? ""
    : state === "kopiert" ? "NICHT ENTNEHMEN"
    : state === "fertig" ? (status.ausgeworfen ? "Die Karte wurde ausgeworfen und kann entnommen werden." : "Die Karte kann entnommen werden.") + older(status.uebersprungen)
    : state === "steht" ? "Bitte dem Veranstalter Bescheid geben." : status.text;
  $("autoplay").hidden = status.autoplay !== true;
  transfer(status.uebertragung);
  $("today").textContent = status.karten_heute === undefined ? ""
    : `heute: ${count(status.karten_heute, "Karte", "Karten")} · ${count(status.fotos_heute, "Foto", "Fotos")} · freier Speicher: ${status.frei_gb} GB`;
}

// Nur an der Einlese-Station: Wie steht es mit dem Weg zur Fotowand?
function transfer(info) {
  const line = $("transfer");
  line.hidden = !info;
  if (!info) return;
  const ok = info.verbindung === "ok";
  const waiting = info.warten ? `${count(info.warten, "Foto wartet", "Fotos warten")} auf Übertragung` : "alles übertragen";
  line.dataset.ok = ok || !info.warten ? "ja" : "nein";
  line.textContent = ok ? `Fotowand verbunden · ${waiting}`
    : info.verbindung === "steht" ? "Übertragung steht. Bitte dem Veranstalter Bescheid geben."
    : `Fotowand gerade nicht erreichbar · ${waiting}. Die Fotos sind hier sicher gespeichert und kommen nach.`;
}

async function poll() {
  try {
    const response = await fetch("/api/karte", { signal: AbortSignal.timeout(5000) });
    render(await response.json());
  } catch {
    render({ zustand: "steht" });
  }
  setTimeout(poll, 1000);
}
poll();
