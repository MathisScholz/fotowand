import socket
from types import SimpleNamespace

from fotowand.network import lan_addresses


def address(ip, family=socket.AF_INET):
    return SimpleNamespace(family=family, address=ip)


def up(value=True):
    return SimpleNamespace(isup=value)


def test_cable_without_router_and_wifi_are_both_listed():
    interfaces = {
        "lo0": [address("127.0.0.1")],
        "kabel": [address("192.168.50.1"), address("fe80::1", socket.AF_INET6)],
        "wlan": [address("10.0.0.7")],
        "direkt": [address("169.254.10.2")],
        "aus": [address("192.168.99.9")],
    }
    stats = {name: up(name != "aus") for name in interfaces}
    assert lan_addresses(interfaces, stats) == [
        ("kabel", "192.168.50.1"), ("wlan", "10.0.0.7"), ("direkt", "169.254.10.2"),
    ]


def test_no_network_gives_empty_list():
    assert lan_addresses({"lo0": [address("127.0.0.1")]}, {"lo0": up()}) == []


def test_real_call_works():
    assert all(not ip.startswith("127.") for _, ip in lan_addresses())
