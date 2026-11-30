"""Sorgt dafür, dass jeder Teil der Fotowand je Datenordner nur einmal läuft."""

import errno
import sys
from pathlib import Path

# Nur diese Fehler heißen "jemand anderes hält die Sperre" (36: EDEADLK unter Windows)
TAKEN = {errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES, errno.EDEADLK, 36}


class AlreadyRunning(Exception):
    pass


def hold(data_dir: Path, role: str):
    """Sperre bis zum Schließen der Datei; das Betriebssystem löst sie auch nach einem Absturz."""
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        handle = (data_dir / f"{role}.lock").open("a+b")
    except OSError as error:
        raise AlreadyRunning(f"Im Datenordner kann nicht geschrieben werden: {data_dir} ({error})") from error
    try:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        if error.errno in TAKEN:
            handle.close()
            raise AlreadyRunning(f"Auf diesem Datenordner läuft schon eine Fotowand ({role}): {data_dir}") from error
        # Manche Laufwerke können nicht sperren: lieber ohne Sperre laufen als gar nicht
        print(f"Hinweis: Sperre in {data_dir} nicht möglich ({error}). Bitte nur eine Fotowand starten.", flush=True)
    return handle
