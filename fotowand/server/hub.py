"""Merkt sich verbundene Browser. Jeder hat nur ein Signal "geändert", so staut sich nichts."""

import asyncio
from dataclasses import dataclass, field


PAGE = 200  # so viele Fotos bekommt die Regie auf einmal


@dataclass(eq=False)
class Client:
    role: str  # "anzeige" oder "regie"
    place: str = ""
    queue: int = 0
    limit: int = 0  # Regie: so viele gezeigte Fotos; 0 = eine Seite
    dirty: asyncio.Event = field(default_factory=asyncio.Event)


class Hub:
    def __init__(self):
        self.clients: set[Client] = set()

    def displays(self) -> list[Client]:
        return sorted((c for c in self.clients if c.role == "anzeige"), key=lambda c: c.place)

    def changed(self, role: str | None = None) -> None:
        for client in self.clients:
            if role is None or client.role == role:
                client.dirty.set()
