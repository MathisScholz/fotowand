import argparse
import os
import secrets
import signal
import socket
import sys
import time
import traceback
import urllib.request
from datetime import datetime
from html import escape
from pathlib import Path

import numpy as np
import uvicorn

from fotowand import selftest, windows, zertifikat
from fotowand.cards import CardImporter, card_files, list_cards
from fotowand.config import VARIANTEN, ConfigError, data_folder, load_config, load_filter_config, station_folder
from fotowand.filter.faces import FaceAnalyzer
from fotowand.filter.photo import BrokenPhoto, find_photos, load_photo
from fotowand.filter.report import thumbnail, write_csv, write_page, write_report
from fotowand.filter.service import FilterService
from fotowand.filter.testrun import run_test
from fotowand.filter.tuning import SettingsWatcher
from fotowand.locks import AlreadyRunning, hold
from fotowand.network import lan_addresses
from fotowand.server.app import create_app
from fotowand.station import Uploader, status_app
from fotowand.supervisor import Supervisor, keep_awake

ROOT = Path(__file__).resolve().parent.parent


class UsageError(Exception):
    pass


def _photos_in(folder: Path) -> list[Path]:
    if not folder.is_dir():
        raise UsageError(f"Ordner nicht gefunden: {folder}")
    paths = find_photos(folder)
    if not paths:
        raise UsageError(f"Im Ordner liegen keine JPEG-Fotos: {folder}")
    return paths


def _report_path(given: str | None, prefix: str, source: Path) -> Path:
    if not given:
        out = ROOT / "data" / "berichte" / f"{prefix}-{datetime.now():%Y%m%d-%H%M%S}.html"
    else:
        out = Path(given)
    if out.suffix.lower() not in (".html", ".htm"):
        raise UsageError(f"Der Bericht muss auf .html enden: {out}")
    if out.resolve().is_relative_to(source.resolve()):
        raise UsageError("Der Bericht darf nicht im Foto-Ordner liegen, dort wird nichts verändert.")
    return out


def _number(value: float | None) -> str:
    return "–" if value is None else f"{value:.2f}"


def _compare_faces(args) -> None:
    config = load_filter_config(Path(args.config))
    folder = Path(args.ordner)
    paths = _photos_in(folder)
    out = _report_path(args.bericht, "gesichter", folder)
    picked = sorted({int(i) for i in np.linspace(0, len(paths) - 1, min(max(args.anzahl, 1), len(paths)))})

    analyzers = {name: FaceAnalyzer(name, ROOT / "models") for name in VARIANTEN}
    totals = {name: {"faces": 0, "with_blink": 0, "seconds": []} for name in VARIANTEN}
    sections = []
    for done, index in enumerate(picked, 1):
        path = paths[index]
        title = escape(path.relative_to(folder).as_posix())
        print(f"{done}/{len(picked)} {path.name}", flush=True)
        try:
            photo = load_photo(path, config.analyse_kante)
        except BrokenPhoto:
            sections.append(f"<section><h2>{title}</h2><p>defekt</p></section>")
            continue
        columns = []
        for name, analyzer in analyzers.items():
            start = time.perf_counter()
            try:
                faces = analyzer.find(photo.image)
            except Exception as error:
                columns.append(f"<div><h3>{name}</h3><p>Fehler: {escape(str(error))}</p></div>")
                continue
            seconds = time.perf_counter() - start
            totals[name]["faces"] += len(faces)
            totals[name]["with_blink"] += sum(face.blink is not None for face in faces)
            totals[name]["seconds"].append(seconds)
            details = "".join(
                f"<li>Blinzeln {_number(face.blink)}, Lächeln {_number(face.smile)}</li>" for face in faces
            )
            columns.append(
                f"<div><h3>{name}: {len(faces)} Gesichter, {seconds:.2f} s</h3>"
                f'<img src="{thumbnail(photo.image, faces, 960)}" alt=""><ol>{details}</ol></div>'
            )
        sections.append(f'<section><h2>{title}</h2><div class="reihe">{"".join(columns)}</div></section>')
    for analyzer in analyzers.values():
        analyzer.close()

    summary, warnings = [], []
    for name, total in totals.items():
        times = total["seconds"] or [0.0]
        summary.append(
            f"{name}: {total['faces']} Gesichter, davon {total['with_blink']} mit Blinzelwert, "
            f"im Mittel {sum(times) / len(times):.2f} s, längste {max(times):.2f} s"
        )
        if total["faces"] and not total["with_blink"]:
            warnings.append(f"Warnung: Variante {name} liefert keine Blinzelwerte, „Augen zu“ würde nie greifen.")

    head = "".join(f'<p class="warnung">{escape(text)}</p>' for text in warnings)
    head += "<ul>" + "".join(f"<li>{escape(line)}</li>" for line in summary) + "</ul>"
    write_page(out, "Vergleich Gesichtserkennung", head + "".join(sections))
    for line in summary + warnings:
        print(line)
    print(f"Bericht: {out}")


def _test_folder(args) -> None:
    config = load_filter_config(Path(args.config))
    folder = Path(args.ordner)
    _photos_in(folder)
    out = _report_path(args.bericht, "test", folder)
    analyzer = FaceAnalyzer(config.variante, ROOT / "models")
    results = run_test(
        folder, config, analyzer, lambda done, total, name: print(f"{done}/{total} {name}", flush=True)
    )
    analyzer.close()
    write_report(results, config, out)
    write_csv(results, out.with_suffix(".csv"))
    accepted = sum(result.accepted for result in results)
    mean = sum(result.seconds for result in results) / len(results)
    print(f"{len(results)} Fotos: {accepted} freigegeben, {len(results) - accepted} aussortiert")
    print(f"Im Mittel {mean:.2f} s je Bild")
    print(f"Bericht: {out}")


def _filter(args) -> None:
    config_path = Path(args.config)
    config = load_config(config_path)
    data = data_folder(config_path, config)
    lock = hold(data, "filter")  # noqa: F841 - bis zum Programmende gehalten
    watcher = SettingsWatcher(config_path, data)
    cfg, message = watcher.poll()
    cfg = cfg or config.filter
    if message:
        print(message, flush=True)
    analyzer = FaceAnalyzer(cfg.variante, ROOT / "models")
    service = FilterService(data, cfg, analyzer, report=lambda text: print(text, flush=True))
    print(f"Filter läuft. Fotos hier hineinkopieren: {service.inbox}", flush=True)
    while True:
        try:
            cfg, message = watcher.poll()
            if message:
                print(message, flush=True)
            if cfg is not None:
                if cfg.variante != service.cfg.variante:
                    replacement = FaceAnalyzer(cfg.variante, ROOT / "models")
                    service.analyzer.close()
                    service.analyzer = replacement
                service.cfg = cfg
            busy = service.step()
        except Exception:  # der Filter darf während der Veranstaltung nie stehen bleiben
            traceback.print_exc()
            time.sleep(2)
            continue
        if not busy:
            time.sleep(0.5)


def _print_addresses(port: int, scheme: str = "http") -> None:
    print(f"Display 1 (an diesem Laptop): {scheme}://localhost:{port}/display")
    found = lan_addresses()
    if not found:
        print("Kein Netzwerk gefunden: Anzeigen und Regie gehen nur an diesem Laptop.")
    for name, address in found:
        print(f"Netzwerk „{name}“:")
        print(f"  Display 1: {scheme}://{address}:{port}/display")
        print(f"  Display 2: {scheme}://{address}:{port}/display?ort=2")
        print(f"  Regie: {scheme}://{address}:{port}/regie")


def cards_enabled(config) -> bool:
    """Echte Laufwerke nur unter Windows: Anderswo landeten sonst private Kamerakarten auf der Wand."""
    return config.karte.aktiv and (sys.platform == "win32" or bool(config.karte.quellen))


def _card_finder(config, data: Path):
    if config.karte.quellen:  # Proben: vorgegebene Ordner, nie echte Laufwerke
        sources = [Path(part) for part in config.karte.quellen.split(";") if part]
        return lambda: [source for source in sources if (source / "DCIM").is_dir()]
    return lambda: list_cards(data)


def _card(args) -> None:
    config_path = Path(args.config)
    config = load_config(config_path)
    data = station_folder(config_path) if args.station else data_folder(config_path, config)
    lock = hold(data, "karte")  # noqa: F841 - bis zum Programmende gehalten
    windows.silence_drive_dialogs()
    since = datetime.strptime(config.karte.ab, "%Y-%m-%d").timestamp() if config.karte.ab else 0.0
    eject = windows.eject_drive if args.station and config.station.auswerfen and not config.karte.quellen else None
    importer = CardImporter(
        data, _card_finder(config, data), report=lambda text: print(text, flush=True),
        extra_status={"autoplay": windows.autoplay_enabled()}, since=since, eject=eject,
    )
    print("Wartet auf Speicherkarten.", flush=True)
    while True:
        try:
            busy = importer.step()
        except Exception:  # eine seltsame Karte darf den Kartenteil nicht beenden
            traceback.print_exc()
            time.sleep(2)
            continue
        if not busy:
            time.sleep(1)


def _station_config(config_path: Path):
    config = load_config(config_path)
    if not config.station.server or not config.station.schluessel:
        raise UsageError(
            "Für die Einlese-Station fehlen in config.toml unter [station] die Einträge "
            'server = "http://<Adresse der Fotowand>:8000" und schluessel = "…" '
            "(derselbe Schlüssel wie am Rechner mit der Fotowand)."
        )
    encrypted = config.station.server.startswith("https://")
    if zertifikat.root_file(config_path).exists() and not encrypted:
        raise UsageError(
            'Hier liegt ein Zertifikat der Fotowand, aber [station] server beginnt nicht mit "https://". '
            "So gingen Schlüssel und Fotos unverschlüsselt durchs Netz."
        )
    if encrypted:
        zertifikat.client_context(zertifikat.root_file(config_path))  # fehlt es, gleich hier melden
    return config


def _station_context(config_path: Path, config):
    if not config.station.server.startswith("https://"):
        return None
    return zertifikat.client_context(zertifikat.root_file(config_path))


def _transfer(args) -> None:
    config_path = Path(args.config)
    config = _station_config(config_path)
    data = station_folder(config_path)
    lock = hold(data, "uebertragung")  # noqa: F841 - bis zum Programmende gehalten
    uploader = Uploader(data, config.station.server, config.station.schluessel,
                        report=lambda text: print(text, flush=True),
                        context=_station_context(config_path, config))
    print(f"Überträgt Fotos an {config.station.server}", flush=True)
    while True:
        try:
            busy = uploader.step()
            uploader.write()
        except Exception:  # die Übertragung darf nie stehen bleiben
            traceback.print_exc()
            time.sleep(2)
            continue
        if not busy:
            time.sleep(1)


def _status_page(args) -> None:
    config_path = Path(args.config)
    config = load_config(config_path)
    data = station_folder(config_path)
    # nur an diesem Rechner erreichbar: Die Station bietet dem Netz nichts an
    uvicorn.run(status_app(data), host="127.0.0.1", port=config.server.port, log_level="warning")


def _station(args) -> None:
    config_path = Path(args.config).resolve()
    config = _station_config(config_path)
    port = config.server.port
    if not _port_is_free(port):
        raise UsageError(f"Anschluss {port} ist belegt. Läuft hier schon die Station oder die Fotowand?")
    data = station_folder(config_path)
    lock = hold(data, "station")
    (data / "eingang").mkdir(parents=True, exist_ok=True)
    base = [sys.executable, "-m", "fotowand"]
    with_cards = cards_enabled(config)
    parts = {
        "uebertragung": [*base, "uebertragung", "--config", str(config_path)],
        "statusseite": [*base, "statusseite", "--config", str(config_path)],
    }
    if with_cards:
        parts["karte"] = [*base, "karte", "--station", "--config", str(config_path)]
    supervisor = Supervisor(
        parts, data / "logs", report=lambda text: print(f"{datetime.now():%H:%M:%S} {text}", flush=True),
    )

    def stop_signal(*_):
        raise KeyboardInterrupt

    for name in ("SIGTERM", "SIGHUP", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stop_signal)

    page = f"http://localhost:{port}/karte"
    print("Einlese-Station läuft. Beenden mit Strg+C.")
    print(f"Fotos gehen an die Fotowand: {config.station.server}")
    if not config.station.server.startswith("https://"):
        print("Nicht verschlüsselt: nur in einem eigenen Netz verwenden.")
    print(f"Statusseite für Fotografen: {page}")
    print(f"Fotos von Hand hier hineinkopieren: {data / 'eingang'}")
    if with_cards:
        if config.karte.ab:
            print(f"Von Speicherkarten werden nur Fotos ab {config.karte.ab} kopiert.")
    elif config.karte.aktiv:
        print("Speicherkarten werden nur unter Windows erkannt.")
    print("Übertragene Fotos bleiben als Sicherung hier liegen:", data / "uebertragen", flush=True)
    keep_awake()
    windows.quiet_console(minimize=False)
    open_page = config.karte.statusseite_oeffnen
    try:
        while True:
            supervisor.step()
            if open_page and _answers(page):
                open_page = False
                if windows.open_status_page(page, data / "edge-profil"):
                    windows.quiet_console(minimize=True)
                else:
                    print(f"Statusseite bitte selbst im Browser öffnen: {page}", flush=True)
            time.sleep(1)
    finally:
        supervisor.stop()
        lock.close()


def _card_check(args) -> None:
    """Zeigt, was von einer Karte erkannt wird und wie schnell sie liest. Kopiert nichts."""
    config_path = Path(args.config)
    config = load_config(config_path)
    find = _card_finder(config, data_folder(config_path, config))
    windows.silence_drive_dialogs()
    print("Warte auf eine Speicherkarte mit Ordner DCIM … (Strg+C beendet)", flush=True)
    while not (found := find()):
        time.sleep(1)
    for card in found:
        pictures, raw, unreadable = card_files(card)
        size = sum(item[1] for item in pictures)
        print(f"{card}: {len(pictures)} JPEG ({size / 1e9:.2f} GB), {raw} RAW-Dateien, {unreadable} nicht lesbar")
        read, start = 0, time.perf_counter()
        for path, _, _ in pictures[:30]:
            read += len(path.read_bytes())
        if read:
            speed = read / 1e6 / max(time.perf_counter() - start, 1e-6)
            print(f"Lesegeschwindigkeit etwa {speed:.0f} MB/s, ganze Karte rund {size / 1e6 / speed:.0f} s")
    print(f"Automatische Wiedergabe in Windows: {windows.autoplay_enabled()} (False ist richtig)" if windows.WINDOWS else "")


def _port_is_free(port: int) -> bool:
    with socket.socket() as local:  # ein Programm, das nur auf diesem Rechner lauscht
        local.settimeout(0.5)
        if local.connect_ex(("127.0.0.1", port)) == 0:
            return False
    with socket.socket() as probe:
        if sys.platform != "win32":  # sonst gilt ein gerade beendeter Server noch als belegt
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("0.0.0.0", port))
        except OSError:
            return False
    return True


def _answers(url: str, context=None) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=1, context=context):
            return True
    except OSError:
        return False


def _certificate(args) -> None:
    """Stammzertifikat anlegen und den Ordner für den USB-Stick schreiben."""
    config_path = Path(args.config).resolve()
    addresses = [address for _, address in lan_addresses()]
    folder = zertifikat.folder_of(config_path)
    if args.neu or not zertifikat.root_file(config_path).exists():
        zertifikat.create_root(folder, addresses)
        print("Neues Zertifikat erstellt.")
    else:
        print("Das vorhandene Zertifikat wird weiter verwendet (neu erstellen mit --neu).")
    zertifikat.server_files(config_path, addresses)
    stick, mark = zertifikat.export(config_path)
    print(f"Inhalt dieses Ordners auf den USB-Stick kopieren: {stick}")
    print(f"Fingerabdruck (sha1) zum Vergleichen: {mark}")
    print(f"NIE weitergeben: {folder / 'fotowand-ca.key'} und {folder / 'server.key'}")
    if not load_config(config_path).server.verschluesselt:
        print("Zum Einschalten in config.toml unter [server]: verschluesselt = true")


def _tls(config_path: Path, config) -> tuple[Path, Path] | None:
    """Zertifikat und Schlüssel, falls eingeschaltet. Fehlt etwas, startet nichts unverschlüsselt."""
    if not config.server.verschluesselt:
        return None
    addresses = [address for _, address in lan_addresses()]
    files = zertifikat.server_files(config_path, addresses)
    for address in zertifikat.uncovered(config_path, addresses):
        print(f"Achtung: Das Zertifikat gilt nicht für {address}. Wird diese Adresse gebraucht: "
              "fotowand zertifikat --neu und an allen Geräten neu installieren.", flush=True)
    return files


def _start(args) -> None:
    config_path = Path(args.config).resolve()
    config = load_config(config_path)
    port = config.server.port
    tls = _tls(config_path, config)
    scheme = "https" if tls else "http"
    context = zertifikat.client_context(zertifikat.root_file(config_path)) if tls else None
    if not _port_is_free(port):
        raise UsageError(f"Anschluss {port} ist belegt. Läuft die Fotowand schon in einem anderen Fenster?")
    data = data_folder(config_path, config)
    lock = hold(data, "start")  # bis zum Programmende gehalten
    (data / "eingang").mkdir(parents=True, exist_ok=True)
    pin = config.server.pin or f"{secrets.randbelow(1_000_000):06d}"
    base = [sys.executable, "-m", "fotowand"]
    with_cards = cards_enabled(config)
    parts = ["server", "filter", *(["karte"] if with_cards else [])]
    supervisor = Supervisor(
        {name: [*base, name, "--config", str(config_path)] for name in parts},
        data / "logs",
        env={"FOTOWAND_PIN": pin},
        report=lambda text: print(f"{datetime.now():%H:%M:%S} {text}", flush=True),
    )

    def stop_signal(*_):
        raise KeyboardInterrupt

    for name in ("SIGTERM", "SIGHUP", "SIGBREAK"):  # SIGBREAK: Fenster unter Windows
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stop_signal)

    print("Fotowand läuft. Beenden mit Strg+C.")
    print(f"Fotos hier hineinkopieren: {data / 'eingang'}")
    _print_addresses(port, scheme)
    if not tls:
        print("Nicht verschlüsselt: nur in einem eigenen Netz verwenden.")
    page = f"{scheme}://localhost:{port}/karte"
    if with_cards:
        print(f"Statusseite für Fotografen: {page}")
        if config.karte.ab:
            print(f"Von Speicherkarten werden nur Fotos ab {config.karte.ab} kopiert.")
    elif config.karte.aktiv:
        print("Speicherkarten werden nur unter Windows erkannt.")
    print(f"PIN für die Regie: {pin}", flush=True)
    keep_awake()
    windows.quiet_console(minimize=False)
    open_page = with_cards and config.karte.statusseite_oeffnen
    try:
        while True:
            supervisor.step()
            if open_page and _answers(page, context):
                open_page = False
                if windows.open_status_page(page, data / "edge-profil"):
                    # Mit zufälliger PIN muss das Fenster lesbar bleiben
                    windows.quiet_console(minimize=bool(config.server.pin))
                else:
                    print(f"Statusseite bitte selbst im Browser öffnen: {page}", flush=True)
            time.sleep(1)
    finally:
        supervisor.stop()
        lock.close()


def _serve(args) -> None:
    config_path = Path(args.config)
    config = load_config(config_path)
    port = args.port or config.server.port
    lock = hold(data_folder(config_path, config), "server")
    tls = _tls(config_path, config)
    scheme = "https" if tls else "http"
    app = create_app(config_path, pin=os.environ.get("FOTOWAND_PIN"))
    if args.host == "0.0.0.0":
        _print_addresses(port, scheme)
    else:
        print(f"Display 1: {scheme}://{args.host}:{port}/display")
        print(f"Display 2: {scheme}://{args.host}:{port}/display?ort=2")
        print(f"Regie: {scheme}://{args.host}:{port}/regie")
    print(f"PIN für die Regie: {app.state.pin}", flush=True)
    with lock:
        certificate, key = tls or (None, None)
        uvicorn.run(
            app, host=args.host, port=port, log_level="warning", ssl_certfile=certificate, ssl_keyfile=key,
        )


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # Windows-Konsolen mit cp1252 dürfen an Sonderzeichen in Dateinamen nicht scheitern
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(prog="fotowand", description="Live-Fotowand")
    commands = parser.add_subparsers(dest="befehl")

    faces = commands.add_parser("gesichter", help="Beide Varianten der Gesichtserkennung vergleichen")
    faces.add_argument("ordner")
    faces.add_argument("--anzahl", type=int, default=30)
    faces.add_argument("--config", default=str(ROOT / "config.toml"))
    faces.add_argument("--bericht")
    faces.set_defaults(run=_compare_faces)

    test = commands.add_parser("test", help="Ordner prüfen und HTML-Bericht erzeugen (ändert nichts am Ordner)")
    test.add_argument("ordner")
    test.add_argument("--config", default=str(ROOT / "config.toml"))
    test.add_argument("--bericht")
    test.set_defaults(run=_test_folder)

    live = commands.add_parser("filter", help="Eingang laufend prüfen (Dauerbetrieb)")
    live.add_argument("--config", default=str(ROOT / "config.toml"))
    live.set_defaults(run=_filter)

    check = commands.add_parser("selbsttest", help="Prüfen, ob auf diesem Rechner alles funktioniert")
    check.set_defaults(run=lambda args: selftest.run())

    start = commands.add_parser("start", help="Alles starten: Filter und Fotowand")
    start.add_argument("--config", default=str(ROOT / "config.toml"))
    start.set_defaults(run=_start)

    for name, run, text in (
        ("karte", _card, "Speicherkarten erkennen und kopieren"),
        ("kartentest", _card_check, "Kartenleser prüfen, ohne etwas zu kopieren"),
        ("station", _station, "Einlese-Station starten: Karten kopieren und an die Fotowand schicken"),
        ("uebertragung", _transfer, "Teil der Station: Fotos an die Fotowand schicken"),
        ("statusseite", _status_page, "Teil der Station: Statusseite für Fotografen"),
    ):
        command = commands.add_parser(name, help=text)
        command.add_argument("--config", default=str(ROOT / "config.toml"))
        if name == "karte":
            command.add_argument("--station", action="store_true", help="als Teil der Einlese-Station")
        command.set_defaults(run=run)

    certificate = commands.add_parser("zertifikat", help="Zertifikat für die Verschlüsselung und USB-Stick erstellen")
    certificate.add_argument("--config", default=str(ROOT / "config.toml"))
    certificate.add_argument("--neu", action="store_true", help="neu erstellen; alle Geräte brauchen dann den neuen Stick")
    certificate.set_defaults(run=_certificate)

    server = commands.add_parser("server", help="Fotowand starten (Anzeige und Regie)")
    server.add_argument("--config", default=str(ROOT / "config.toml"))
    server.add_argument("--host", default="0.0.0.0")
    server.add_argument("--port", type=int)
    server.set_defaults(run=_serve)

    args = parser.parse_args(argv)
    if args.befehl is None:
        parser.print_help()
        return 0
    try:
        code = args.run(args)
    except KeyboardInterrupt:
        return 0
    except (UsageError, ConfigError, AlreadyRunning, zertifikat.CertificateError) as error:
        print(error, file=sys.stderr)
        return 2
    return code or 0
