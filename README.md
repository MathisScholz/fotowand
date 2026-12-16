# Live-Fotowand

Fotos von der Speicherkarte erscheinen nach kurzer Zeit animiert auf einer oder mehreren Leinwänden. Gedacht für Veranstaltungen: Ein Laptop nimmt die Fotos entgegen (direkt von der Karte oder von einer eigenen [Einlese-Station](#einlese-station-karten-an-einem-eigenen-rechner)), prüft sie mit einer Gesichts- und Schärfeerkennung und zeigt sie auf Displays im selben Netz. Gesteuert wird per Browser in der „Regie“.

Alles läuft **lokal und ohne Internet**. Das Programm ist nicht für das offene Internet gedacht: Die Anzeige braucht keinen Login, nur die Regie ist per PIN geschützt. Ohne weitere Einrichtung ist die Verbindung unverschlüsselt (HTTP), auch PIN und Stations-Schlüssel; siehe [Verschlüsselung](#verschlüsselung). Es sollte nur in einem eigenen Netz laufen, das du kontrollierst. Fotos und Berichte bleiben auf euren Rechnern; das Repository enthält keine Fotos.

## Einmalig einrichten (mit Internet)

**Windows:** ausführliche Anleitung in [WINDOWS.md](WINDOWS.md), auch für den Aufbau mit drei Laptops (Regie, Station, Beamer).

1. `uv` installieren: <https://docs.astral.sh/uv/getting-started/installation/>
2. Im Projektordner: `uv sync`

Danach wird kein Internet mehr gebraucht.

Prüfen, ob alles funktioniert: `uv run --offline fotowand selbsttest`

## Starten

Doppelklick auf `start.command` (Mac) oder `start.bat` (Windows). Das Fenster zeigt Adressen und PIN und muss offen bleiben. Beenden mit Strg+C.

- Der Mac fragt beim ersten Mal, ob eingehende Verbindungen erlaubt sind: **erlauben** (unter Windows: private Netzwerke zulassen).
- Fotos in den Ordner `data/eingang` **kopieren** (nicht verschieben). Ganze Kartenordner sind in Ordnung, RAW-Dateien werden ignoriert.
- Dieselbe Karte darf erneut komplett kopiert werden, es erscheinen nur neue Fotos.
- **Jede Karte in einen eigenen Unterordner** kopieren (z. B. `eingang/Karte 3`). Sonst fragt der Finder oder Explorer bei gleichen Namen „Ersetzen?“, und ein noch nicht geprüftes Foto ginge dabei verloren.
- Windows: **nicht in das Startfenster klicken.** Das hält das Programm an (mit Esc geht es weiter).

## Speicherkarten

Karte einstecken genügt: Die Fotowand erkennt Laufwerke mit Ordner `DCIM`, kopiert nur neue JPEGs und **schreibt nie auf die Karte**. Die Statusseite `http://localhost:8000/karte` zeigt „Bitte Karte einstecken“, den Fortschritt und „Fertig. Die Karte kann entnommen werden“.

- Immer eine Karte nach der anderen.
- Erkennung echter Laufwerke nur unter Windows.
- Mit `[karte] ab = "JJJJ-MM-TT"` bleiben ältere Fotos auf der Karte. **Ohne diese Angabe wird alles von der Karte kopiert**, auch Privates.
- Nur JPEGs (RAW wird ignoriert). Kameras oder Handys ohne Laufwerksbuchstaben werden nicht erkannt.
- Dieselbe Karte darf erneut eingesteckt werden, es kommen nur neue Fotos.
- Wurde sie zu früh gezogen, noch einmal einstecken.
- Prüfen, was von eurem Leser erkannt wird: `uv run --offline fotowand kartentest` (kopiert nichts).
- Abschalten: `[karte] aktiv = false` in `config.toml`. Dann wie bisher von Hand nach `data/eingang` kopieren.

## Einlese-Station (Karten an einem eigenen Rechner)

Steht der Kartenleser an einem Rechner, den andere bedienen (z. B. Back Office der Fotografen), läuft dort nur die **Einlese-Station**. Die Fotowand mit Filter und Regie läuft auf einem anderen Rechner, etwa dem Regie-Laptop.

- Die Station kopiert eine eingesteckte Karte zuerst auf ihre eigene Platte, **wirft sie aus** (Windows) und zeigt „Fertig“. Dann schickt sie die Fotos im Hintergrund an die Fotowand. Ist die Fotowand nicht erreichbar, bleiben die Fotos auf der Station und kommen nach.
- Auf der Station laufen **kein Server und keine Regie**. Ihre Statusseite ist nur am Rechner selbst erreichbar.
- Die Station kann mit ihrem Schlüssel **nur Fotos abliefern**. Diese laufen wie alle anderen durch den Filter (im Halbautomatik-Modus erst nach Freigabe in der Regie).
- Das Auswerfen ist noch nicht auf einem echten Windows-Rechner erprobt: vorher mit dem eigenen Kartenleser testen.
- Übertragene Fotos bleiben als Sicherung in `data-station/uebertragen` auf der Station. Nach der Veranstaltung löschen.

Einrichten:

1. In `config.toml` **an beiden Rechnern** denselben Schlüssel eintragen (mindestens 16 Zeichen, z. B. vier zufällige Wörter):
   ```toml
   [station]
   schluessel = "…"
   ```
2. **Rechner mit der Fotowand:** feste IP-Adresse, `[karte] aktiv = false`, Start mit `start.bat` bzw. `start.command` wie gewohnt.
3. **Station:** zusätzlich `server = "http://<Adresse der Fotowand>:8000"` unter `[station]`, `[karte] ab` setzen, Start mit `start-station.bat` (Mac: `start-station.command`, dort ohne Kartenerkennung, nur Ordner `data-station/eingang`).
4. Die Statusseite der Station zeigt unten „Fotowand verbunden“. Die Regie meldet, wenn sich eine Station länger als eine Minute nicht meldet.

Den Schlüssel bei Verdacht in beiden `config.toml` ändern. Die Fotowand übernimmt ihn sofort, die Station nach einem Neustart.

## Verschlüsselung

Für Netze, die nicht nur euch gehören. Danach laufen Regie, Anzeigen und Station nur noch über `https://`.

1. Am Rechner mit der Fotowand: `uv run --offline fotowand zertifikat`, dann in `config.toml` unter `[server]` `verschluesselt = true`.
2. Den Inhalt von `zertifikate/usb-stick` auf einen USB-Stick kopieren und das Zertifikat an jedem Gerät installieren, das Seiten der Fotowand öffnet (Windows: `zertifikat-installieren.bat`).
3. An der Station `fotowand-ca.crt` in den Ordner `zertifikate` legen und `server = "https://…"` eintragen. Sie vertraut nur diesem Zertifikat.

Auf dem Stick liegen keine geheimen Schlüssel; `*.key` nie weitergeben. Schritt für Schritt: [WINDOWS.md](WINDOWS.md). Die Anzeige-Adresse bleibt auch verschlüsselt ohne Login erreichbar.

## Anzeigen

- Beide Displays sind auch über die **IP-Adresse** des Laptops erreichbar, von jedem Rechner im selben Netz. Das Startfenster zeigt die Adressen: `http://<Adresse>:8000/display` und `…/display?ort=2`.
- **Display 1** am Laptop: `http://localhost:8000/display`, dann Taste **F** (Vollbild).
- **Display 2** (zweiter Standort): Rechner mit Browser per Netzwerkkabel ins selbe Netz, Adresse wie im Startfenster angezeigt (bei mehreren Netzwerken die des Kabels), z. B. `http://192.168.1.10:8000/display?ort=2`.
- Dem Laptop im Router eine **feste IP-Adresse** geben, sonst ändert sich die Adresse.
- Energiesparen und Bildschirmschoner am Anzeige-Rechner abschalten.
- `?sim=1` an der Adresse zeigt Testbilder ohne Fotos (Taste 1: ein Bild, C: zwölf).

## Regie

`http://<Adresse des Laptops>:8000/regie` auf Tablet oder Laptop, PIN aus dem Startfenster. Mit `pin = "…"` in `config.toml` bleibt sie fest.

- **Automatisch:** alles Freigegebene geht direkt auf die Leinwand.
- **Halbautomatisch:** Bild antippen gibt es frei.
- **Entfernen/Verwerfen** und **Alle freigeben:** zweimal tippen. Ein entferntes Bild kommt nie wieder.
- **Pause** und **Nur Logo** wirken auf alle Anzeigen.
- **Neuer Tag** (Reiter „Gezeigt“, zweimal tippen): nimmt alle bisherigen Fotos von den Anzeigen und aus den Listen, auch im Reiter „Filter“. Gelöscht wird nichts, bereits verarbeitete Karten erscheinen nicht erneut. Der letzte „Neuer Tag“ lässt sich rückgängig machen.
- Wie viele der neuesten Fotos rotieren, stellst du im Reiter **Anzeige** je Display ein (20 bis 500, Standard 200). Mehr Fotos brauchen mehr Speicher auf dem Anzeige-Rechner.
- Die Regie zeigt die neuesten 200; **Ältere laden** holt weitere.
- Reiter **Filter:** Regler für Helligkeit, Schärfe, Augen und mehr, dazu die Voreinstellungen Tag, Abend, Bühne. Die Zahl zeigt vorab, wie viele aussortierte Fotos mit diesen Werten durchkämen. **Werte übernehmen** gilt für neue Fotos, **Zeigen** (zweimal tippen) bringt ein einzelnes auf die Leinwand. **Aussortierte neu prüfen** (zweimal tippen) holt alle, die mit den übernommenen Werten durchkommen: je Serie nur das beste, ohne den Hinweis „Gerade aufgenommen“, im Halbautomatik-Modus zuerst in die Freigabe. **Zurücksetzen** stellt die Werte aus `config.toml` wieder her. Solange Werte aus der Regie aktiv sind, gehen sie `config.toml` vor (gespeichert in `data/filter-einstellungen.json`).
- **Als Nächstes** (im Reiter „Gezeigt“) holt ein Bild auf allen Anzeigen nach vorn.
- Reiter **Anzeige:** je Ort Darstellung, Zeiten, Texte, Farben, Titelzeile und Logo. Änderungen wirken sofort. Einstellungen lassen sich unter einem Namen speichern und auf jeden Ort laden. Sie liegen in `data/anzeige-einstellungen.json` und gehen `config.toml` vor, bis du den Ort zurücksetzt.
- Darstellungen: „Hero + Raster“, „Einzelbild mit Bewegung“, „Bildreihen“, „Polaroid-Stapel“ und „Klassische Diashow“ (ruhig, bildfüllend ohne Beschnitt, der Reihe nach; neue Bilder zuerst).
- Oben steht, ob der **Filter** läuft. Steht er, erscheint ein gelber Hinweis.

Wer die Anzeige-Adresse im selben Netz kennt, kann die gezeigten Fotos sehen. Am besten ein eigenes Netz oder WLAN mit Passwort verwenden.

## Einstellen

Alles steht kommentiert in `config.toml`. Änderungen wirken sofort, ohne Neustart (außer `port`, `pin`, `daten`). Bei einem Tippfehler gelten die bisherigen Werte weiter, die Regie zeigt einen Hinweis.

- Aussehen je Display: Abschnitt `[orte.2]` (bzw. `[orte.1]`) (Layout `hero`, `einzel`, `reihen`, `polaroid` oder `diashow`, Titel, Farben, Logo als Dateipfad), oder bequemer in der Regie.
- Filter zu streng oder zu locker: `[filter]`.
- **Notfall, Filter taugt nicht:** `vorauswahl = false` und in der Regie auf „Halbautomatisch“.

## Ordner in `data`

| Ordner | Inhalt |
|---|---|
| `eingang` | hier kopieren |
| `freigegeben` | gefilterte Fotos; von Hand hineinkopierte werden auch gezeigt |
| `aussortiert` | Originale, die nicht gezeigt werden (zum Trotzdem-Zeigen nach `freigegeben` kopieren) |
| `original` | Originale der gezeigten Fotos |
| `doppelt` | erneut kopierte Dateien |
| `logs` | `filter.csv` (Gründe je Foto), `server.log`, `filter.log` |

Originale werden nie gelöscht. **Vor einer neuen Veranstaltung** bei beendeter Fotowand den Ordner `data` umbenennen, z. B. in `data-fest-juni` (Namen mit `data-` davor werden nie eingecheckt).

## Grenzwerte testen

`uv run fotowand test <Ordner>` prüft einen Ordner und erzeugt einen Bericht in `data/berichte`, ohne etwas zu verändern.

## Wenn etwas hakt

- „Anschluss ist belegt“: Die Fotowand läuft schon in einem anderen Fenster.
- Zweiter Standort lädt nicht: gleiches Netz? Firewall erlaubt? Adresse mit `http://`?
- Foto erscheint nicht: `data/logs/filter.csv` nennt den Grund.
- Filter oder Server abgestürzt: wird automatisch neu gestartet. Nach einem Server-Neustart in der Regie neu anmelden.
