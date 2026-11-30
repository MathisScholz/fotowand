"""Unter welchen Adressen ist der Laptop im Netz erreichbar?"""

import socket

import psutil


def lan_addresses(interfaces=None, stats=None) -> list[tuple[str, str]]:
    interfaces = psutil.net_if_addrs() if interfaces is None else interfaces
    stats = psutil.net_if_stats() if stats is None else stats
    found = [
        (name, entry.address)
        for name, entries in interfaces.items()
        if name in stats and stats[name].isup
        for entry in entries
        if entry.family == socket.AF_INET and not entry.address.startswith("127.")
    ]
    # Selbst vergebene Adressen (Direktkabel ohne Router) funktionieren, stehen aber hinten
    return sorted(found, key=lambda item: item[1].startswith("169.254."))
