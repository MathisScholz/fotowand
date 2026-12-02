# Einrichten unter Windows

Das Programm läuft nur auf dem **Upload-Laptop** (dort kommen die Fotos an). Alle anderen Geräte brauchen nur einen aktuellen Browser.

## Upload-Laptop, einmalig (mit Internet)

1. **uv installieren.** Startmenü → „PowerShell“ öffnen, einfügen, Eingabetaste:
   ```
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   ```
   Danach das Fenster schließen.
2. **Programm holen.** Auf GitHub im Repository **Code → Download ZIP** (ist das Repository privat, vorher anmelden). Entpacken nach `C:\Fotowand`. Nicht in einen Ordner, den OneDrive oder ein anderes Programm synchronisiert (auch nicht „Desktop“ oder „Dokumente“, wenn OneDrive dort sichert).
3. **Einrichten.** Im Explorer den Ordner `C:\Fotowand` öffnen, in die Adresszeile `powershell` tippen, Eingabetaste, dann:
   ```
   uv sync
   ```
4. **Selbsttest:**
   ```
   uv run --offline fotowand selbsttest
   ```
   Am Ende muss **„Alles in Ordnung.“** stehen. Sonst die komplette Ausgabe aufheben. Bei einer Meldung zu fehlenden `DLL`-Dateien zuerst „Microsoft Visual C++ Redistributable (x64)“ von Microsoft installieren und den Test wiederholen.
5. In `config.toml` eine feste PIN setzen: `pin = "…"` (sonst bei jedem Start eine neue).

## Speicherkarten (Upload-Laptop)

- **Automatische Wiedergabe abschalten:** Einstellungen → Bluetooth und Geräte → Automatische Wiedergabe → **Aus**. Sonst öffnet Windows beim Einstecken Fenster, und die Foto-App bietet an, nach dem Import zu **löschen**.
- Fragt Windows, ob eine Karte **formatiert** werden soll: immer **Abbrechen**.
- **Datum setzen:** in `config.toml` unter `[karte]` `ab = "JJJJ-MM-TT"` auf den ersten Veranstaltungstag. Ältere Fotos auf den Karten bleiben dann liegen und landen nicht auf der Leinwand. Die Uhren der Kameras müssen stimmen.
- Keine externen Festplatten mit einem Ordner `DCIM` anschließen: Sie werden wie Karten behandelt.
- Kartenleser prüfen: im Programmordner `uv run --offline fotowand kartentest`, dann eine Karte einstecken. Es wird nichts kopiert.
- Beim Start öffnet sich die **Statusseite** im Vollbild (Edge). Verlassen mit **Alt+F4**; neu öffnen: `http://localhost:8000/karte`.
- Ist eine feste PIN gesetzt, wird das Startfenster minimiert. Wer Zugriff auf den Laptop hat, kann es trotzdem schließen: Gerät beaufsichtigen oder für Fotografen ein eigenes Windows-Konto verwenden.
- Weil die Statusseite den Bildschirm belegt, läuft die **Regie** am besten auf einem anderen Gerät.

## Netzwerk

- Alle Geräte ins selbe Netz (am besten per Kabel, ein eigener Router).
- Dem Upload-Laptop im Router eine **feste IP-Adresse** geben.
- Das Netzwerk in Windows auf **Privat** stellen (Einstellungen → Netzwerk und Internet → Eigenschaften).
- Beim ersten Start fragt die Windows-Firewall: **Zugriff zulassen** für private Netzwerke. Wurde versehentlich abgelehnt: Windows-Sicherheit → Firewall → „App durch Firewall zulassen“ → bei „Python“ den Haken für „Privat“ setzen.

## Vor der Veranstaltung auf allen Geräten

- Netzteil anschließen. Einstellungen → System → Strom: Bildschirm und Energiesparmodus auf **Nie**; Bildschirmschoner aus.
- Zuklappen soll nichts auslösen (Systemsteuerung → Energieoptionen → „Beim Zuklappen“: **Nichts unternehmen**).
- **Windows Update anhalten**, damit kein Neustart dazwischenkommt.
- Benachrichtigungen aus („Nicht stören“), besonders an den Anzeige-Geräten.

## Starten

- Upload-Laptop: Doppelklick auf `start.bat`. Das Fenster zeigt Adressen und PIN und bleibt offen. Stehen dort mehrere Netzwerke (etwa auch virtuelle wie „vEthernet“), gilt die Adresse des Kabels bzw. des Veranstaltungsnetzes.
- Das Fenster nach der Veranstaltung erst mit Strg+C beenden, dann schließen.
- **Nicht in das Startfenster klicken** (hält das Programm an; mit Esc geht es weiter).
- Anzeige-Laptops: `http://<IP>:8000/display` bzw. `http://<IP>:8000/display?ort=2` in Edge oder Chrome öffnen, dann Taste **F**.
- Regie: `http://<IP>:8000/regie`.
- Speicherkarte einstecken genügt (siehe oben). Von Hand geht weiterhin: nach `C:\Fotowand\data\eingang` **kopieren**, je Karte in einen eigenen Unterordner.

## Wenn etwas hakt

| Problem | Prüfen |
|---|---|
| Anderes Gerät erreicht die Seite nicht | gleiches Netz? Netzwerk „Privat“? Firewall erlaubt? Adresse mit `http://`? Gäste-WLAN trennt Geräte oft |
| Fotos kommen nicht an | Steht in der Regie „Filter läuft“? `data\logs\filter.log` |
| Fotos brauchen lange | Virenscanner prüft den Ordner mit: bei Bedarf `C:\Fotowand\data` ausnehmen |
| „Anschluss ist belegt“ | Die Fotowand läuft schon in einem anderen Fenster; sonst Laptop neu starten |
