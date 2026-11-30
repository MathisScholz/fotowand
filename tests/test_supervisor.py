import socket
import sys
import time

from fotowand import cli
from fotowand.supervisor import Supervisor


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


def wait_exit(supervisor, name):
    supervisor.processes[name].wait(timeout=20)


def make(tmp_path, code, clock, **kwargs):
    messages = []
    supervisor = Supervisor(
        {"probe": [sys.executable, "-c", code]}, tmp_path, clock=clock, report=messages.append, **kwargs
    )
    return supervisor, messages


def test_crashed_process_is_restarted_and_logged(tmp_path):
    clock = Clock()
    supervisor, messages = make(tmp_path, "print('hallo'); raise SystemExit(3)", clock)
    supervisor.step()
    wait_exit(supervisor, "probe")
    supervisor.step()
    assert "probe" not in supervisor.processes
    clock.now += 1
    supervisor.step()
    wait_exit(supervisor, "probe")
    supervisor.stop()
    assert any("3" in text and "probe" in text for text in messages)
    assert (tmp_path / "probe.log").read_text(encoding="utf-8").count("hallo") == 2


def test_pause_doubles_up_to_thirty_seconds(tmp_path):
    clock = Clock()
    supervisor, _ = make(tmp_path, "raise SystemExit(1)", clock)
    pauses = []
    supervisor.step()
    for _ in range(7):
        wait_exit(supervisor, "probe")
        supervisor.step()  # bemerkt den Absturz
        start = clock.now
        while "probe" not in supervisor.processes:
            clock.now += 1
            supervisor.step()
        pauses.append(clock.now - start)
    supervisor.stop()
    assert pauses == [1, 2, 4, 8, 16, 30, 30]


def test_long_running_process_restarts_quickly_again(tmp_path):
    clock = Clock()
    supervisor, _ = make(tmp_path, "raise SystemExit(1)", clock)
    supervisor.step()
    for run_for, expected in ((0, 1), (0, 2), (60, 1)):
        wait_exit(supervisor, "probe")
        clock.now += run_for
        supervisor.step()
        start = clock.now
        while "probe" not in supervisor.processes:
            clock.now += 1
            supervisor.step()
        assert clock.now - start == expected
    supervisor.stop()


def test_stop_ends_running_processes_and_passes_environment(tmp_path):
    code = "import os, time; print(os.environ['FOTOWAND_PIN'], flush=True); time.sleep(60)"
    supervisor, _ = make(tmp_path, code, time.monotonic, env={"FOTOWAND_PIN": "123456"})
    supervisor.step()
    process = supervisor.processes["probe"]
    log = tmp_path / "probe.log"
    for _ in range(200):
        if "123456" in log.read_text(encoding="utf-8"):
            break
        time.sleep(0.05)
    assert "123456" in log.read_text(encoding="utf-8")
    supervisor.stop()
    assert process.poll() is not None and supervisor.processes == {}


def config(tmp_path, port):
    path = tmp_path / "config.toml"
    path.write_text(f'[server]\nport = {port}\ndaten = "data"\n', encoding="utf-8")
    return path


def test_start_refuses_a_busy_port(tmp_path, capsys):
    with socket.socket() as blocker:
        blocker.bind(("0.0.0.0", 0))
        blocker.listen()
        port = blocker.getsockname()[1]
        assert cli.main(["start", "--config", str(config(tmp_path, port))]) == 2
    assert "Läuft die Fotowand schon" in capsys.readouterr().err


def test_start_refuses_a_broken_config(tmp_path, capsys):
    path = tmp_path / "config.toml"
    path.write_text("[server]\nprot = 1", encoding="utf-8")
    assert cli.main(["start", "--config", str(path)]) == 2
    assert "prot" in capsys.readouterr().err


def test_reason_is_shown_once_without_library_noise(tmp_path):
    code = (
        "print('Fehler: Unbekannter Schluessel in [filter]: quatsch');"
        "print('W0000 00:00 noise'); print('[ WARN:0@1] noise'); print('INFO: noise'); raise SystemExit(2)"
    )
    clock = Clock()
    supervisor, messages = make(tmp_path, code, clock)
    for _ in range(3):
        supervisor.step()
        wait_exit(supervisor, "probe")
        supervisor.step()
        clock.now += 40
    supervisor.stop()
    assert len(messages) == 1
    assert "quatsch" in messages[0] and "noise" not in messages[0] and "2" in messages[0]


def test_a_new_reason_is_shown_again(tmp_path):
    marker = tmp_path / "zweiter"
    code = (
        f"from pathlib import Path; p = Path({str(marker)!r}); second = p.exists(); p.touch();"
        "print('Grund B' if second else 'Grund A'); raise SystemExit(1)"
    )
    clock = Clock()
    supervisor, messages = make(tmp_path, code, clock)
    for _ in range(2):
        supervisor.step()
        wait_exit(supervisor, "probe")
        supervisor.step()
        clock.now += 40
    assert ["Grund A" in messages[0], "Grund B" in messages[1]] == [True, True]
