"""Probe mit nachgestellter Karte: kopieren, mittendrin "herausziehen", wieder einstecken.

Unter Windows mit echtem Laufwerksbuchstaben (subst), sonst mit umbenanntem Ordner. Fasst keine echten Laufwerke an.
"""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from fotowand.cards import CardImporter, list_cards
from fotowand.filter.photo import find_photos

LETTER = "K:"


def main() -> int:
    sys.stdout.reconfigure(errors="replace")
    folder = Path(tempfile.mkdtemp(prefix="fotowand-karte-"))
    card, data = folder / "karte", folder / "data"
    pictures = card / "DCIM" / "100TEST"
    pictures.mkdir(parents=True)
    for number in range(120):
        (pictures / f"IMG_{number:04}.JPG").write_bytes(number.to_bytes(4, "big") * 250_000)
    windows = sys.platform == "win32"
    root = Path(LETTER + "\\") if windows else folder / "eingesteckt"

    def insert():
        if windows:
            subprocess.run(["subst", LETTER, str(card)], check=True)
        else:
            card.rename(root)

    def pull():
        if windows:
            subprocess.run(["subst", LETTER, "/D"], check=True)
        else:
            root.rename(card)

    importer = CardImporter(data, lambda: [root] if (root / "DCIM").is_dir() else [], report=print)
    inserted = False
    try:
        print("Erkannte echte Karten auf diesem Rechner:", len(list_cards(data)))
        insert()
        inserted = True
        for _ in range(40):
            importer.step()
        copied = len(find_photos(data / "eingang"))
        pull()
        inserted = False
        importer.step()
        status = json.loads((data / "logs" / "karte.json").read_text(encoding="utf-8"))
        assert 0 < copied < 120 and status["zustand"] == "fehler" and "zu früh" in status["text"], (copied, status)
        print(f"OK  nach {copied} Fotos herausgezogen: {status['text']}")
        insert()
        inserted = True
        while importer.step():
            pass
        arrived = find_photos(data / "eingang")
        status = json.loads((data / "logs" / "karte.json").read_text(encoding="utf-8"))
        sizes = {path.stat().st_size for path in arrived}
        assert len(arrived) == 120 and sizes == {1_000_000} and status["zustand"] == "fertig", (len(arrived), sizes, status)
        assert not list((data / "eingang" / ".laufend").glob("*"))
        print(f"OK  wieder eingesteckt: {status['neu']} fehlende nachgeholt, alle {len(arrived)} vollständig")
        return 0
    finally:
        if inserted:
            pull()
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
