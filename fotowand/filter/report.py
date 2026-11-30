import base64
import csv
from dataclasses import asdict
from html import escape
from pathlib import Path

import cv2
import numpy as np

CSS = """
body{font:14px/1.45 system-ui,sans-serif;margin:24px;background:#f3f3f1;color:#16171a}
section,article{background:#fff;border:1px solid #dcdcd8;border-radius:8px;padding:12px;margin:0 0 12px}
.reihe{display:flex;flex-wrap:wrap;gap:16px}
img{max-width:100%;height:auto;border-radius:4px;display:block}
.karten{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:12px}
article{margin:0;overflow-wrap:anywhere}article h2{font-size:15px;margin:8px 0 4px}
.freigegeben{border-top:6px solid #1a8a4a}.aussortiert{border-top:6px solid #c4261d}
button{font:inherit;padding:8px 14px;margin:0 8px 12px 0;cursor:pointer}
body.nur-freigegeben .aussortiert,body.nur-aussortiert .freigegeben{display:none}
.warnung{background:#fff2cc;border:2px solid #d99a00;border-radius:8px;padding:12px;font-weight:700}
"""


def thumbnail(image: np.ndarray, faces=(), size: int = 480) -> str:
    height, width = image.shape[:2]
    scale = min(1.0, size / max(width, height))
    small = cv2.resize(
        cv2.cvtColor(np.ascontiguousarray(image), cv2.COLOR_RGB2BGR),
        (max(1, round(width * scale)), max(1, round(height * scale))),
        interpolation=cv2.INTER_AREA,
    )
    for number, face in enumerate(faces, 1):
        x, y, w, h = (round(value * scale) for value in face.box)
        cv2.rectangle(small, (x, y), (x + w, y + h), (0, 220, 255), 2)
        cv2.putText(small, str(number), (x, max(12, y - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 220, 255), 1)
    _, encoded = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return "data:image/jpeg;base64," + base64.b64encode(encoded.tobytes()).decode("ascii")


def write_page(out: Path, title: str, body: str) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        f'<!doctype html><html lang="de"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{escape(title)}</title><style>{CSS}</style></head>"
        f"<body><h1>{escape(title)}</h1>{body}</body></html>",
        encoding="utf-8",
        errors="replace",
    )


def _status(result) -> str:
    return "freigegeben" if result.accepted else "aussortiert"


VALUE_LABELS = ("Punktzahl", "Schärfe", "Dunkel", "Hell", "Gesichter", "Bewertet", "Blinzeln max", "Lächeln Mittel")


def result_values(result) -> list[tuple[str, str]]:
    a = result.analysis
    if a is None:
        return [(label, "") for label in VALUE_LABELS]
    blinks = [face.blink for face in a.relevant if face.blink is not None]
    smiles = [face.smile for face in a.relevant if face.smile is not None]

    def number(value: float, digits: int = 2) -> str:
        return f"{value:.{digits}f}".replace(".", ",")

    return [
        ("Punktzahl", str(result.score)),
        ("Schärfe", number(a.sharpness, 1)),
        ("Dunkel", number(a.exposure.dark)),
        ("Hell", number(a.exposure.bright)),
        ("Gesichter", str(len(a.faces))),
        ("Bewertet", str(len(a.relevant))),
        ("Blinzeln max", number(max(blinks)) if blinks else ""),
        ("Lächeln Mittel", number(sum(smiles) / len(smiles)) if smiles else ""),
    ]


def _card(result) -> str:
    image = f'<img src="{result.thumb}" alt="" loading="lazy">' if result.thumb else ""
    series = f" · Serie {result.series}" if result.series else ""
    reasons = "".join(f"<li>{escape(reason)}</li>" for reason in result.reasons)
    values = " · ".join(f"{label} {value}" for label, value in result_values(result) if value)
    return (
        f'<article class="{_status(result)}">{image}<h2>{escape(result.name)}</h2>'
        f"<strong>{_status(result)}</strong>{series}<ul>{reasons}</ul>"
        f"<small>{escape(values)} · {result.seconds:.2f} s</small></article>"
    )


def write_report(results, cfg, out: Path) -> None:
    accepted = sum(result.accepted for result in results)
    times = [result.seconds for result in results] or [0.0]
    limits = "".join(f"<li>{key} = {escape(str(value))}</li>" for key, value in asdict(cfg).items())
    buttons = "".join(
        f"""<button onclick="document.body.className='{css}'">{label}</button>"""
        for label, css in (("Alle", ""), ("Freigegeben", "nur-freigegeben"), ("Aussortiert", "nur-aussortiert"))
    )
    body = (
        f"<p>{len(results)} Fotos: {accepted} freigegeben, {len(results) - accepted} aussortiert. "
        f"Im Mittel {sum(times) / len(times):.2f} s je Bild, längste {max(times):.2f} s.</p>"
        f"<details><summary>Verwendete Grenzwerte</summary><ul>{limits}</ul></details><p>{buttons}</p>"
        f'<div class="karten">{"".join(_card(result) for result in results)}</div>'
    )
    write_page(out, "Testlauf Fotofilter", body)


def write_csv(results, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", errors="replace", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(["Name", "Ergebnis", "Gründe", "Serie", *VALUE_LABELS, "Sekunden"])
        for result in results:
            writer.writerow([
                result.name, _status(result), ", ".join(result.reasons), result.series or "",
                *(value for _, value in result_values(result)), f"{result.seconds:.2f}".replace(".", ","),
            ])
