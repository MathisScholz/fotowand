import math
import re
import tomllib
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from pathlib import Path


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class FilterConfig:
    analyse_kante: int = 2560
    variante: str = "ausschnitt"
    min_gesicht: float = 0.04
    min_schaerfe: float = 60.0
    min_schaerfe_gesicht: float = 20.0
    max_blinzeln: float = 0.5
    max_anteil_augen_zu: float = 0.0
    max_anteil_dunkel: float = 0.6
    max_anteil_hell: float = 0.4
    min_punktzahl: int = 45
    min_helligkeit: float = 35.0
    vorauswahl: bool = True
    ruhe_s: float = 2.0
    defekt_nach_s: float = 30.0
    serien_warten_s: float = 4.0
    ausgabe_kante: int = 2560
    serien_fenster_s: float = 5.0
    serien_abstand: int = 10
    gewicht_schaerfe: float = 40
    gewicht_augen: float = 25
    gewicht_laecheln: float = 15
    gewicht_gesichter: float = 5
    gewicht_belichtung: float = 15


@dataclass(frozen=True)
class ServerConfig:
    port: int = 8000
    pin: str = ""
    daten: str = "data"
    modus: str = "automatisch"
    verschluesselt: bool = False  # nur noch https; braucht "fotowand zertifikat"


@dataclass(frozen=True)
class AnzeigeConfig:
    layout: str = "hero"
    standzeit: float = 6.0
    hero_zeit: float = 5.0
    zoomen: bool = True
    hinweis: bool = True
    titelzeile: bool = True
    titel: str = "Jahresempfang 2026"
    untertitel: str = "Die ersten Fotos erscheinen gleich hier"
    akzent: str = "#e4002b"
    hintergrund: str = "#101114"
    logo: str = ""
    max_gross: int = 12
    rotation: int = 200
    rueckblick: bool = False


@dataclass(frozen=True)
class KarteConfig:
    aktiv: bool = True
    statusseite_oeffnen: bool = True
    ab: str = ""  # "JJJJ-MM-TT": ältere Fotos bleiben auf der Karte
    quellen: str = ""  # nur für Proben: Ordner statt Laufwerke, mit ";" getrennt


@dataclass(frozen=True)
class StationConfig:
    schluessel: str = ""  # gemeinsames Geheimnis von Einlese-Station und Server; leer = keine Einlieferung
    server: str = ""  # nur an der Station: Adresse der Fotowand, z. B. "http://192.168.1.10:8000"
    auswerfen: bool = True  # nur an der Station: Karte nach dem Kopieren abmelden (Windows)


MIN_SCHLUESSEL = 16


@dataclass(frozen=True)
class AppConfig:
    filter: FilterConfig
    server: ServerConfig
    anzeige: AnzeigeConfig
    orte: dict[str, AnzeigeConfig]
    karte: KarteConfig = KarteConfig()
    station: StationConfig = StationConfig()

    def ort(self, name: str) -> AnzeigeConfig:
        return self.orte.get(ort_id(name), self.anzeige)


STANDARD_ORT = "1"
ALTE_NAMEN = {"haupt": "1", "foyer": "2"}  # frühere Bezeichnungen bleiben gültig


def ort_id(name: str) -> str:
    """Kennung eines Displays, wie sie in der Adresse steht: "1", "2" oder ein eigener Name."""
    numbered = re.fullmatch(r"Display (\d+)", name)
    return numbered.group(1) if numbered else ALTE_NAMEN.get(name, name) or STANDARD_ORT


def ort_name(id: str) -> str:
    return f"Display {id}" if id.isdigit() else id


VARIANTEN = ("ganz", "ausschnitt")
MODI = ("automatisch", "halbautomatisch")
ABSCHNITTE = ("filter", "server", "anzeige", "orte", "karte", "station")
AUSWAHL = {"variante": VARIANTEN, "modus": MODI, "layout": ("hero", "einzel", "reihen", "polaroid", "diashow")}
FARBEN = ("akzent", "hintergrund")

_ANTEIL = (0, 1)
_GEWICHT = (0, math.inf)
GRENZEN = {
    "analyse_kante": (320, 20000),
    "ausgabe_kante": (640, 20000),
    "ruhe_s": (0.5, 600),
    "defekt_nach_s": (1, 3600),
    "serien_warten_s": (0, 600),
    "min_gesicht": _ANTEIL,
    "min_schaerfe": (0, math.inf),
    "min_schaerfe_gesicht": (0, math.inf),
    "max_blinzeln": _ANTEIL,
    "max_anteil_augen_zu": _ANTEIL,
    "max_anteil_dunkel": _ANTEIL,
    "max_anteil_hell": _ANTEIL,
    "min_punktzahl": (0, 100),
    "min_helligkeit": (0, 255),
    "serien_fenster_s": (0, math.inf),
    "serien_abstand": (0, 64),
    "gewicht_schaerfe": _GEWICHT,
    "gewicht_augen": _GEWICHT,
    "gewicht_laecheln": _GEWICHT,
    "gewicht_gesichter": _GEWICHT,
    "gewicht_belichtung": _GEWICHT,
    "port": (1, 65535),
    "standzeit": (3, 30),
    "hero_zeit": (2, 20),
    "max_gross": (1, 200),
    "rotation": (20, 500),
}
TYPEN = {int: "eine ganze Zahl", float: "eine Zahl", str: "ein Text", bool: "true oder false"}


def check_section(cls, section, name: str, base=None):
    if not isinstance(section, dict):
        raise ConfigError(f"[{name}] muss ein Abschnitt sein, kein einzelner Wert")
    known = {f.name: f.type for f in fields(cls)}
    values = asdict(base) if base is not None else {}
    for key, value in section.items():
        if key not in known:
            raise ConfigError(f"Unbekannter Schlüssel in [{name}]: {key}")
        expected = known[key]
        allowed = (int, float) if expected is float else expected
        if (isinstance(value, bool) and expected is not bool) or not isinstance(value, allowed):
            raise ConfigError(f"[{name}] {key} muss {TYPEN[expected]} sein, ist aber: {value!r}")
        if key in GRENZEN:
            low, high = GRENZEN[key]
            if not (math.isfinite(value) and low <= value <= high):
                span = f"mindestens {low}" if high == math.inf else f"zwischen {low} und {high}"
                raise ConfigError(f"[{name}] {key} muss {span} liegen, ist aber: {value!r}")
        if key in AUSWAHL and value not in AUSWAHL[key]:
            choices = " oder ".join(f'"{choice}"' for choice in AUSWAHL[key])
            raise ConfigError(f"[{name}] {key} muss {choices} sein, ist aber: {value!r}")
        if key in FARBEN and not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            raise ConfigError(f'[{name}] {key} muss eine Farbe wie "#e4002b" sein, ist aber: {value!r}')
        values[key] = expected(value)
    return cls(**values)


def _is_date(text: str) -> bool:
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return False
    return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", text))


def load_config(path: Path) -> AppConfig:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as error:
        raise ConfigError(f"{path.name} kann nicht gelesen werden: {error}") from error
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise ConfigError(f"Fehler in der config-Datei {path.name}: {error}") from error

    for name in data:
        if name not in ABSCHNITTE:
            expected = ", ".join(f"[{section}]" for section in ABSCHNITTE)
            raise ConfigError(f"Unbekannt oder außerhalb eines Abschnitts in {path.name}: {name} (erwartet: {expected})")

    karte = check_section(KarteConfig, data.get("karte", {}), "karte")
    if karte.ab and not _is_date(karte.ab):
        raise ConfigError(f'[karte] ab muss ein Datum wie "2026-12-05" sein, ist aber: {karte.ab!r}')
    station = check_section(StationConfig, data.get("station", {}), "station")
    if station.schluessel and (len(station.schluessel) < MIN_SCHLUESSEL or not station.schluessel.isprintable()):
        raise ConfigError(f"[station] schluessel muss mindestens {MIN_SCHLUESSEL} Zeichen lang sein (ohne Zeilenumbruch)")
    if station.server and not re.fullmatch(r"https?://[^\s/]+(:\d+)?/?", station.server):
        raise ConfigError(f'[station] server muss eine Adresse wie "http://192.168.1.10:8000" sein, ist aber: {station.server!r}')
    anzeige = check_section(AnzeigeConfig, data.get("anzeige", {}), "anzeige")
    places = data.get("orte", {})
    if not isinstance(places, dict):
        raise ConfigError("orte muss aus Abschnitten wie [orte.2] bestehen")
    displays: dict[str, AnzeigeConfig] = {}
    for name, value in places.items():
        if ort_id(name) in displays:
            raise ConfigError(f"[orte.{name}]: {ort_name(ort_id(name))} ist doppelt eingetragen")
        displays[ort_id(name)] = check_section(AnzeigeConfig, value, f"orte.{name}", anzeige)
    return AppConfig(
        check_section(FilterConfig, data.get("filter", {}), "filter"),
        check_section(ServerConfig, data.get("server", {}), "server"),
        anzeige,
        displays,
        karte,
        station,
    )


def data_folder(config_path: Path, config: AppConfig) -> Path:
    return config_path.resolve().parent / config.server.daten


def station_folder(config_path: Path) -> Path:
    """Puffer der Einlese-Station: eigener Ordner, damit nie ein Filter auf demselben Rechner ihn leert."""
    return config_path.resolve().parent / "data-station"


def load_filter_config(path: Path) -> FilterConfig:
    return load_config(path).filter
