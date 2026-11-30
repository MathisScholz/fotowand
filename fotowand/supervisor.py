"""Startet Filter und Server und startet sie nach einem Absturz neu."""

import os
import subprocess
import sys
import time
from pathlib import Path

QUICK_CRASH_S = 30
MAX_PAUSE_S = 30
NOISE = ("W0000", "I0000", "E0000", "INFO:", "[ WARN", "WARNING: All log messages")


class Supervisor:
    def __init__(self, commands, log_dir: Path, env=None, clock=time.monotonic, report=print):
        self.commands = commands
        self.log_dir = log_dir
        self.env = {**os.environ, **(env or {}), "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
        self.clock = clock
        self.report = report
        self.processes: dict[str, subprocess.Popen] = {}
        self.not_before: dict[str, float] = {}
        self._started: dict[str, float] = {}
        self._pause: dict[str, float] = {}
        self._log_start: dict[str, int] = {}
        self._told: dict[str, str] = {}
        log_dir.mkdir(parents=True, exist_ok=True)

    def step(self) -> None:
        for name, command in self.commands.items():
            process = self.processes.get(name)
            if process is not None:
                if process.poll() is None:
                    continue
                self._ended(name, f"Code {process.returncode}")
                del self.processes[name]
            elif self.clock() >= self.not_before.get(name, 0):
                self._start(name, command)

    def _start(self, name: str, command) -> None:
        try:
            with (self.log_dir / f"{name}.log").open("ab") as log:
                self._log_start[name] = log.tell()
                self.processes[name] = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, env=self.env)
        except OSError as error:
            self._started[name] = self.clock()
            self._ended(name, str(error))
            return
        self._started[name] = self.clock()

    def _reason(self, name: str) -> str:
        """Letzte aussagekräftige Zeile, die der Prozess seit seinem Start geschrieben hat."""
        try:
            with (self.log_dir / f"{name}.log").open("rb") as log:
                start = self._log_start.get(name, 0)
                log.seek(max(start, log.seek(0, 2) - 8000))
                text = log.read().decode("utf-8", "replace")
        except OSError:
            return ""
        lines = [line.strip() for line in text.splitlines()]
        return next((line[:300] for line in reversed(lines) if line and not line.startswith(NOISE)), "")

    def _ended(self, name: str, why: str) -> None:
        if self.clock() - self._started[name] >= QUICK_CRASH_S:
            self._told.pop(name, None)
            pause = 1
        else:
            pause = min(self._pause.get(name, 0) * 2 or 1, MAX_PAUSE_S)
        self._pause[name] = pause
        self.not_before[name] = self.clock() + pause
        reason = self._reason(name)
        message = f"{why}: {reason}" if reason else why
        if self._told.get(name) == message:
            return  # denselben Grund nicht alle 30 Sekunden wiederholen
        self._told[name] = message
        self.report(
            f"{name} wurde beendet ({message}). Neuer Start in {pause} s, danach laufend. "
            f"Details: {self.log_dir / name}.log"
        )

    def stop(self) -> None:
        for process in self.processes.values():
            process.terminate()
        for process in self.processes.values():
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        self.processes.clear()


def keep_awake() -> None:
    """Verhindert den Ruhezustand, solange dieses Programm läuft."""
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["caffeinate", "-dimsu", "-w", str(os.getpid())])
        elif sys.platform == "win32":
            import ctypes

            # ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000003)
    except OSError as error:
        print(f"Ruhezustand bitte von Hand abschalten: {error}")
