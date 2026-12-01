"""Kleine Eigenheiten von Windows. Auf anderen Systemen tun diese Funktionen nichts."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

WINDOWS = sys.platform == "win32"


def silence_drive_dialogs() -> None:
    """Kein "Es befindet sich kein Datenträger im Laufwerk"-Fenster beim Prüfen leerer Kartenfächer."""
    if WINDOWS:
        import ctypes

        ctypes.windll.kernel32.SetErrorMode(0x0001)  # SEM_FAILCRITICALERRORS


def quiet_console(minimize: bool) -> None:
    """Ein Mausklick ins Fenster hält das Programm nicht mehr an; auf Wunsch wird es minimiert."""
    if not WINDOWS:
        return
    try:
        import ctypes

        kernel = ctypes.windll.kernel32
        handle = kernel.GetStdHandle(-10)  # Eingabe
        mode = ctypes.c_uint32()
        if kernel.GetConsoleMode(handle, ctypes.byref(mode)):
            # QuickEdit (0x40) aus; 0x80 sagt Windows, dass die Angabe gilt
            kernel.SetConsoleMode(handle, (mode.value & ~0x40) | 0x80)
        window = kernel.GetConsoleWindow()
        if minimize and window:
            ctypes.windll.user32.ShowWindow(window, 6)
    except (OSError, AttributeError):
        pass


def autoplay_enabled() -> bool | None:
    """Öffnet Windows beim Einstecken selbst Fenster? Nur lesen; None, wenn unbekannt."""
    if not WINDOWS:
        return None
    try:
        import winreg

        key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\AutoplayHandlers"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            return winreg.QueryValueEx(handle, "DisableAutoplay")[0] != 1
    except FileNotFoundError:
        return True  # Voreinstellung von Windows
    except OSError:
        return None


def find_edge() -> str | None:
    found = shutil.which("msedge")
    if found:
        return found
    for variable in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData"):
        base = os.environ.get(variable)
        if base:
            path = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if path.is_file():
                return str(path)
    return None


def kiosk_command(url: str, profile: Path) -> list[str] | None:
    edge = find_edge()
    if not edge:
        return None
    # Eigenes Profil: Läuft Edge schon, würde der Vollbildmodus sonst ignoriert
    return [
        edge, "--kiosk", url, "--edge-kiosk-type=fullscreen", "--no-first-run", f"--user-data-dir={profile}",
    ]


def open_status_page(url: str, profile: Path) -> bool:
    command = kiosk_command(url, profile) if WINDOWS else None
    if not command:
        return False
    try:
        subprocess.Popen(command)
    except OSError:
        return False
    return True
