# Einrichten unter Windows

Aufbau mit drei Laptops in einem gemeinsamen Netz:

| Laptop | Aufgabe | Programm nötig? | Start |
|---|---|---|---|
| **Regie** (Konferenzraum) | Fotowand mit Server und Filter, Bedienung, LED-Wand über HDMI | ja | `start.bat` |
| **Station** (Back Office) | Karten einlesen, auswerfen, Fotos an die Regie schicken | ja | `start-station.bat` |
| **Beamer** | zeigt Display 1 | nein, nur Edge | Verknüpfung im Autostart |

`<IP>` steht überall für die Adresse des **Regie-Laptops**, z. B. `192.168.1.10`.

Mit nur einem Laptop geht es auch: siehe „Ohne eigene Station“ weiter unten.

## 1. Netzwerk

- Alle drei Laptops ins selbe Netz, am besten per Kabel an einen eigenen Router. Öffentliche Netze und Gäste-WLANs trennen Geräte oft voneinander, dann erreichen sich die Laptops gar nicht.
- **Ist das Netz nicht euer eigenes:** Verschlüsselung einschalten (Abschnitt 4). Sie verhindert das Mitlesen. Die Seite `/display` hat aber keinen Login: Wer im selben Netz ist und die Adresse kennt, kann die gezeigten Fotos trotzdem öffnen. Dagegen hilft ein eigener Router.
- Dem **Regie-Laptop** im Router eine **feste IP-Adresse** geben.
- Das Netzwerk in Windows auf **Privat** stellen (Einstellungen → Netzwerk und Internet → Eigenschaften).

## 2. Programm installieren: Regie und Station (mit Internet)

Auf **beiden** Laptops:

1. **uv installieren.** Startmenü → „PowerShell“ öffnen, einfügen, Eingabetaste:
   ```
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   ```
   Danach das Fenster schließen.
2. **Programm holen.** Den Projektordner nach `C:\Fotowand` kopieren, **ohne** `.venv`, `data`, `data-station` und `zertifikate`.
   - Beide Laptops brauchen dieselbe Fassung. Liegt darin `start-station.bat`, ist die Station enthalten. Fehlt die Datei (etwa bei einem älteren ZIP von GitHub), ist es die falsche Fassung.
   - Nicht in einen Ordner legen, den OneDrive oder ein anderes Programm synchronisiert (auch nicht „Desktop“ oder „Dokumente“, wenn OneDrive dort sichert).
3. **Einrichten.** Im Explorer den Ordner `C:\Fotowand` öffnen, in die Adresszeile `powershell` tippen, Eingabetaste, dann:
   ```
   uv sync
   ```
4. **Selbsttest:**
   ```
   uv run --offline fotowand selbsttest
   ```
   Am Ende muss **„Alles in Ordnung.“** stehen. Sonst die komplette Ausgabe aufheben. Bei einer Meldung zu fehlenden `DLL`-Dateien zuerst „Microsoft Visual C++ Redistributable (x64)“ von Microsoft installieren und den Test wiederholen.

Danach wird kein Internet mehr gebraucht.

## 3. Regie-Laptop

In `config.toml` die vorhandenen Zeilen ändern (Abschnitte nicht doppelt anlegen):

```toml
[server]
pin = "…"             # feste PIN, sonst bei jedem Start eine neue
verschluesselt = true # erst nach Abschnitt 4 starten

[karte]
aktiv = false         # Karten liest die Station

[station]
schluessel = "…"      # mindestens 16 Zeichen, nicht die PIN
```

- **Starten** (erst das Zertifikat aus Abschnitt 4 erstellen): Doppelklick auf `start.bat`. Beim ersten Mal fragt die Windows-Firewall: **Zugriff zulassen** für private Netzwerke. Wurde versehentlich abgelehnt: Windows-Sicherheit → Firewall → „App durch Firewall zulassen“ → bei „Python“ den Haken für „Privat“ setzen.
- Das Startfenster zeigt Adressen und PIN und muss offen bleiben. Stehen dort mehrere Netzwerke (etwa auch virtuelle wie „vEthernet“), gilt die Adresse des Kabels bzw. des Veranstaltungsnetzes.
- **Nicht in das Startfenster klicken** (kann das Programm anhalten; mit Esc geht es weiter).
- **Bedienung:** `https://localhost:8000/regie` im Browser öffnen, PIN eingeben.
- Dieser Laptop muss die ganze Veranstaltung laufen. Ohne ihn kommen keine neuen Fotos auf die Displays.

### LED-Wand über HDMI

1. Windows-Taste + P → **Erweitern** (nicht „Duplizieren“).
2. Einstellungen → System → Bildschirm: die LED-Wand auswählen und die Auflösung einstellen, die der Techniker der Wand nennt.
3. Ein **zweites Browserfenster** mit `https://localhost:8000/display?ort=2` öffnen, auf die LED-Wand ziehen, hineinklicken und **F** drücken.
4. Titel, Layout und Logo für den Einlass: in der Regie im Reiter **Anzeige** bei Display 2. Für sehr breite Wände das Layout „Bildreihen“ ausprobieren.

- Testbilder ohne Fotos: `https://localhost:8000/display?ort=2&sim=1`, dann Taste **C**.
- Zwei Ausgänge statt einem: ein weiteres Fenster mit `?ort=3` auf den zweiten Ausgang. Die beiden Fenster zeigen **verschiedene Bilder**, kein durchgehendes.
- **Pause** und **Nur Logo** wirken immer auf alle Displays, auch auf den Beamer.

## 4. Verschlüsselung: Zertifikat per USB-Stick

**Am Regie-Laptop**, einmalig, wenn er schon im Veranstaltungsnetz ist. Im Programmordner:

```
uv run --offline fotowand zertifikat
```

Den **Inhalt** des Ordners `C:\Fotowand\zertifikate\usb-stick` auf den USB-Stick kopieren, sonst nichts aus `zertifikate`. Die Dateien `fotowand-ca.key` und `server.key` sind geheim und bleiben auf dem Regie-Laptop. Den angezeigten **Fingerabdruck** auf Papier notieren.

| Laptop | Was tun |
|---|---|
| Regie | `zertifikat-installieren.bat` doppelklicken |
| Beamer | `zertifikat-installieren.bat` doppelklicken, unter demselben Windows-Benutzer, der später die Anzeige startet |
| Station | `fotowand-ca.crt` nach `C:\Fotowand\zertifikate` kopieren (Ordner anlegen), **nicht** installieren |

- Windows fragt beim Installieren nach. Nur bestätigen, wenn der Fingerabdruck (sha1) mit dem **notierten** übereinstimmt.
- Danach alle Browserfenster schließen. Alle Adressen beginnen nun mit **`https://`**, mit `http://` kommt keine Seite mehr. Ausnahme: die Statusseite der Station, sie ist nur am Gerät selbst erreichbar.
- **Neue IP-Adresse?** Fotowand neu starten und die Adresse an Station und Beamer ändern. Der Stick bleibt gültig. Meldet das Startfenster „Das Zertifikat gilt nicht für …“, mit `uv run --offline fotowand zertifikat --neu` neu erstellen und an allen Geräten neu installieren.
- Das Zertifikat gilt nur für lokale Netzadressen und den Regie-Laptop, nicht für Webseiten.
- Warnt der Browser trotzdem: **nicht** auf „Trotzdem fortfahren“ klicken, sondern Zertifikat und Uhrzeit des Laptops prüfen.

## 5. Station (Back Office)

In `config.toml` die vorhandenen Zeilen ändern:

```toml
[karte]
aktiv = true
ab = "JJJJ-MM-TT"     # erster Veranstaltungstag

[station]
schluessel = "…"      # derselbe wie am Regie-Laptop
server = "https://<IP>:8000"
```

- **`ab` unbedingt setzen:** Ohne Datum wird alles von der Karte kopiert, auch Privates. Die Uhren der Kameras müssen stimmen.
- **Automatische Wiedergabe abschalten:** Einstellungen → Bluetooth und Geräte → Automatische Wiedergabe → **Aus**. Sonst öffnet Windows beim Einstecken Fenster, und die Foto-App bietet an, nach dem Import zu **löschen**.
- **Kartenleser prüfen:** im Programmordner `uv run --offline fotowand kartentest`, dann eine Karte einstecken. Es wird nichts kopiert.
- **Starten:** Doppelklick auf `start-station.bat`. Die Statusseite öffnet sich im Vollbild (Edge). Verlassen mit **Alt+F4**; neu öffnen: `http://localhost:8000/karte`.
- Unten auf der Statusseite muss **„Fotowand verbunden“** stehen.

### Ablauf für die Fotografen

1. Karte einstecken, immer eine nach der anderen. Solange „NICHT ENTNEHMEN“ dasteht, stecken lassen.
2. Die Station kopiert die Karte auf ihre eigene Platte, wirft sie aus und zeigt **„Fertig“**. Jetzt die Karte ziehen.
3. Die Übertragung zur Fotowand läuft im Hintergrund. Ist die Fotowand nicht erreichbar, bleiben die Fotos auf der Station und kommen nach.

- Fragt Windows, ob eine Karte **formatiert** werden soll: immer **Abbrechen**.
- Nur JPEGs werden kopiert, RAW-Dateien nicht.
- Keine externen Festplatten mit einem Ordner `DCIM` anschließen: Sie werden wie Karten behandelt.
- **Das Auswerfen wurde noch nicht auf einem echten Windows-Laptop erprobt.** Vorher mit eurem Kartenleser testen. Klappt es nicht, steht trotzdem „Die Karte kann entnommen werden“; sie wird nur gelesen. Abschalten mit `auswerfen = false` unter `[station]`.

### Gut zu wissen

- Die Station kann mit ihrem Schlüssel nur Fotos abliefern, nicht die Regie bedienen. Der Schlüssel steht lesbar in `config.toml`: nicht auch anderswo verwenden.
- Wer am Laptop sitzt, kann das Programm schließen: Gerät beaufsichtigen oder für Fotografen ein eigenes Windows-Konto verwenden. Schweigt die Station länger als eine Minute, meldet es die Regie.
- Änderungen unter `[station]` wirken an der Station erst nach einem Neustart.

## 6. Beamer-Laptop (zugeklappt)

1. Beamer anschließen, Windows-Taste + P → **Nur zweiter Bildschirm**.
2. Rechtsklick auf den Desktop → Neu → Verknüpfung, als Ziel (`<IP>` ersetzen):
   ```
   "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --kiosk "https://<IP>:8000/display" --edge-kiosk-type=fullscreen --no-first-run
   ```
   Alle Edge-Fenster schließen und die Verknüpfung testen. Verlassen mit **Alt+F4**.
3. Für den automatischen Start: Windows-Taste + R, `shell:startup`, und die Verknüpfung in diesen Ordner legen. Sie startet nach der Windows-Anmeldung.
4. Zuklappen und prüfen, ob das Bild stehen bleibt (Energieoptionen siehe nächster Abschnitt).

- **Erst die Fotowand starten, dann den Beamer-Laptop.** Ist die Fotowand beim Öffnen der Seite noch aus, zeigt Edge eine Fehlerseite: Dann F5 drücken oder den Laptop neu starten. War die Seite einmal geladen, verbindet sie sich nach Unterbrechungen selbst wieder.
- Maus oder Tastatur griffbereit halten, falls doch etwas zu klicken ist.

## 7. Vor der Veranstaltung auf allen Laptops

- Netzteil anschließen. Einstellungen → System → Strom: Bildschirm und Energiesparmodus auf **Nie**; Bildschirmschoner aus.
- Zuklappen soll nichts auslösen (Systemsteuerung → Energieoptionen → „Beim Zuklappen“: **Nichts unternehmen**).
- **Windows Update anhalten**, damit kein Neustart dazwischenkommt.
- Benachrichtigungen aus („Nicht stören“), besonders an Beamer und LED-Wand.

**Probe mit allen Geräten:**

1. Regie-Laptop starten, dann Station, dann Beamer.
2. Testkarte in die Station stecken (Fotos neuer als `ab`). Kommt „Fertig“? Wird die Karte ausgeworfen?
3. Erscheinen die Fotos in der Regie, auf dem Beamer und auf der LED-Wand?
4. Netzwerkkabel der Station ziehen, Karte mit neuen Fotos einstecken, Kabel wieder anschließen: Die Fotos müssen nachkommen.

## 8. Nach der Veranstaltung

- An Regie und Station das Startfenster erst mit Strg+C beenden, dann schließen.
- Auf der Station liegen Kopien aller Fotos in `C:\Fotowand\data-station\uebertragen`. Erst löschen, wenn `eingang` daneben leer ist und ihr die Fotos gesichert habt.
- An Regie und Beamer `zertifikat-entfernen.bat` vom Stick ausführen.
- Vor der nächsten Veranstaltung am Regie-Laptop den Ordner `data` umbenennen, z. B. in `data-fest-juni`.

## Ohne eigene Station

Kartenleser und Fotowand können auch an **einem** Laptop laufen: `[karte] aktiv = true` und `ab` setzen, nur `start.bat` starten. Die Statusseite öffnet sich dort von selbst. Die Karte wird dabei nicht ausgeworfen. Weil die Statusseite den Bildschirm belegt, läuft die Regie am besten auf einem anderen Gerät: `https://<IP>:8000/regie`. Die Hinweise zu Wiedergabe, Kartenleser und Formatieren aus Abschnitt 5 gelten genauso.

## Wenn etwas hakt

| Problem | Prüfen |
|---|---|
| Anderes Gerät erreicht die Seite nicht | gleiches Netz? Netzwerk „Privat“? Firewall am Regie-Laptop erlaubt? Adresse mit `https://` (ohne Verschlüsselung `http://`)? Gäste-WLAN trennt Geräte oft |
| Station: „Fotowand gerade nicht erreichbar“ | Läuft `start.bat` am Regie-Laptop? `server` (mit `https://`) und `schluessel` in `config.toml` richtig? `fotowand-ca.crt` aktuell? Genauer Grund in `data-station\logs\uebertragung.log` |
| Browser warnt vor dem Zertifikat | Auf diesem Gerät und Benutzer installiert? Browser danach geschlossen? Adresse im Startfenster aufgeführt? Uhrzeit richtig? |
| Station: Karte wird nicht erkannt | `[karte] aktiv = true`? Ordner `DCIM` auf der Karte? `uv run --offline fotowand kartentest` |
| Station: „Kartenteil steht“ | `data-station\logs\karte.log`; Station neu starten |
| Kartenleser streikt ganz | JPEGs an der Station nach `C:\Fotowand\data-station\eingang` **kopieren**, je Karte in einen eigenen Unterordner |
| Fotos kommen an, erscheinen aber nicht | Steht in der Regie „Filter läuft“? Ist sie auf „Halbautomatisch“? Grund je Foto in `data\logs\filter.csv` |
| Fotos brauchen lange | Virenscanner prüft den Ordner mit: bei Bedarf `C:\Fotowand\data` ausnehmen |
| „Anschluss ist belegt“ | Das Programm läuft schon in einem anderen Fenster; sonst Laptop neu starten |
