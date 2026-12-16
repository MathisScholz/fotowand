"""Kleine Eigenheiten von Windows. Auf anderen Systemen tun diese Funktionen nichts."""

import os
import shutil
import subprocess
import sys
import time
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


def eject_drive(card: Path) -> bool:
    """Speicherkarte abmelden wie "Auswerfen" im Explorer. Schreibt nichts auf die Karte.

    Sperren, Abhängen, Entnahme erlauben, Auswerfen (Microsoft KB165721). False, wenn es nicht geht,
    etwa weil ein anderes Programm die Karte offen hat oder der Kartenleser kein Auswerfen kennt.
    """
    if not WINDOWS:
        return False
    import ctypes
    from ctypes import wintypes

    drive = str(card)[:2]
    if len(drive) != 2 or drive[1] != ":":
        return False
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel.DeviceIoControl.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID,
    ]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    generic_read, generic_write = 0x80000000, 0x40000000
    share = 0x1 | 0x2  # FILE_SHARE_READ | FILE_SHARE_WRITE
    open_existing = 3
    lock, dismount = 0x00090018, 0x00090020  # FSCTL_LOCK_VOLUME, FSCTL_DISMOUNT_VOLUME
    removal, eject = 0x002D4804, 0x002D4808  # IOCTL_STORAGE_MEDIA_REMOVAL, IOCTL_STORAGE_EJECT_MEDIA
    handle = kernel.CreateFileW(f"\\\\.\\{drive}", generic_read | generic_write, share, None, open_existing, 0, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        return False
    returned = wintypes.DWORD()

    def control(code, buffer=None, size=0) -> bool:
        return bool(kernel.DeviceIoControl(handle, code, buffer, size, None, 0, ctypes.byref(returned), None))

    try:
        for _ in range(10):  # der Virenscanner hält die Karte manchmal noch kurz
            if control(lock):
                break
            time.sleep(0.3)
        else:
            return False
        if not control(dismount):
            return False
        allow = ctypes.c_ubyte(0)  # PREVENT_MEDIA_REMOVAL.PreventMediaRemoval = FALSE
        control(removal, ctypes.byref(allow), 1)
        return control(eject)
    finally:
        kernel.CloseHandle(handle)
