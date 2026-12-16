import os
import ssl
import sys
import threading
import time
from contextlib import contextmanager

import pytest
import uvicorn
from cryptography import x509
from fastapi.testclient import TestClient

from fotowand import cli, zertifikat
from fotowand.filter.photo import find_photos
from fotowand.server.app import create_app
from fotowand.station import Uploader
from test_library import jpeg_bytes

KEY = "geheim-geheim-geheim"


def names_of(path):
    certificate = x509.load_pem_x509_certificate(path.read_bytes())
    names = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    return {str(address) for address in names.get_values_for_type(x509.IPAddress)}


def test_new_address_keeps_the_stick_valid(tmp_path):
    config = tmp_path / "config.toml"
    zertifikat.create_root(zertifikat.folder_of(config))
    root = zertifikat.root_file(config).read_bytes()
    certificate, _ = zertifikat.server_files(config, ["192.168.1.10"])
    first = certificate.read_bytes()
    zertifikat.server_files(config, ["192.168.1.10"])
    assert certificate.read_bytes() == first
    zertifikat.server_files(config, ["10.0.0.7"])
    assert names_of(certificate) == {"127.0.0.1", "10.0.0.7"}
    assert zertifikat.root_file(config).read_bytes() == root


def test_public_addresses_only_when_this_computer_had_them(tmp_path):
    config = tmp_path / "config.toml"
    zertifikat.create_root(zertifikat.folder_of(config), ["192.168.1.10", "203.0.113.9"])
    assert zertifikat.uncovered(config, ["192.168.1.10", "203.0.113.9", "203.0.113.10"]) == ["203.0.113.10"]
    certificate, _ = zertifikat.server_files(config, ["203.0.113.9", "203.0.113.10"])
    assert names_of(certificate) == {"127.0.0.1", "203.0.113.9"}


def test_stick_contains_no_secrets(tmp_path):
    config = tmp_path / "config.toml"
    root = zertifikat.create_root(zertifikat.folder_of(config))
    zertifikat.server_files(config, [])
    stick, mark = zertifikat.export(config)
    assert sorted(p.name for p in stick.iterdir()) == [
        "LIES-MICH.txt", "fotowand-ca.crt", "zertifikat-entfernen.bat", "zertifikat-installieren.bat"]
    assert all(b"PRIVATE" not in p.read_bytes() for p in stick.iterdir())
    assert mark in (stick / "LIES-MICH.txt").read_text() and mark == zertifikat.thumbprint(root)
    if sys.platform != "win32":
        for name in ("fotowand-ca.key", "server.key"):
            assert os.stat(zertifikat.folder_of(config) / name).st_mode & 0o077 == 0


def test_encryption_never_falls_back(tmp_path, capsys):
    config = tmp_path / "config.toml"
    config.write_text("[server]\nport = 18443\nverschluesselt = true\n", encoding="utf-8")
    assert cli.main(["start", "--config", str(config)]) == 2
    assert "fotowand zertifikat" in capsys.readouterr().err
    config.write_text(f'[station]\nschluessel = "{KEY}"\nserver = "https://10.0.0.1:8000"\n', encoding="utf-8")
    assert cli.main(["station", "--config", str(config)]) == 2
    assert "fotowand-ca.crt" in capsys.readouterr().err
    zertifikat.create_root(zertifikat.folder_of(config))
    config.write_text(f'[station]\nschluessel = "{KEY}"\nserver = "http://10.0.0.1:8000"\n', encoding="utf-8")
    assert cli.main(["station", "--config", str(config)]) == 2
    assert "unverschlüsselt" in capsys.readouterr().err


def test_login_cookie_is_secure_over_https(tmp_path):
    (tmp_path / "config.toml").write_text("", encoding="utf-8")
    app = create_app(tmp_path / "config.toml", pin="4711")
    for scheme, secure in (("https", True), ("http", False)):
        with TestClient(app, base_url=f"{scheme}://testserver") as client:
            cookie = client.post("/api/login", json={"pin": "4711"}).headers["set-cookie"].lower()
            assert ("secure" in cookie) is secure


@contextmanager
def running(app, certificate, key):
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=0, log_level="critical", ssl_certfile=certificate, ssl_keyfile=key))
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        end = time.monotonic() + 20
        while not server.started:
            assert time.monotonic() < end
            time.sleep(0.02)
        yield server.servers[0].sockets[0].getsockname()[1]
    finally:
        server.should_exit = True
        thread.join()


def test_station_sends_only_to_the_real_wall(tmp_path):
    config = tmp_path / "wand" / "config.toml"
    config.parent.mkdir()
    config.write_text(f'[station]\nschluessel = "{KEY}"\n', encoding="utf-8")
    zertifikat.create_root(zertifikat.folder_of(config))
    other = tmp_path / "fremd" / "config.toml"
    zertifikat.create_root(zertifikat.folder_of(other))
    station = tmp_path / "station"
    (station / "eingang").mkdir(parents=True)
    (station / "eingang" / "a.jpg").write_bytes(jpeg_bytes(1))

    with running(create_app(config, pin="4711"), *zertifikat.server_files(config, [])) as port:
        def uploader(root):
            return Uploader(station, f"https://127.0.0.1:{port}", KEY, report=lambda text: None, quiet_s=0,
                            context=zertifikat.client_context(zertifikat.root_file(root)))

        stranger = uploader(other)
        stranger.step()
        assert stranger.status["verbindung"] == "fehlt" and "CERTIFICATE" in stranger.status["fehler"].upper()
        assert find_photos(tmp_path / "wand" / "data" / "eingang") == []
        friend = uploader(config)
        friend.step()
        assert friend.status["verbindung"] == "ok"
        assert len(find_photos(tmp_path / "wand" / "data" / "eingang")) == 1


def test_root_is_useless_for_web_sites(tmp_path):
    """Auch mit dem Schlüssel des Stammzertifikats lässt sich keine fremde Seite vortäuschen."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    config = tmp_path / "config.toml"
    folder = zertifikat.folder_of(config)
    root = zertifikat.create_root(folder)
    root_key = serialization.load_pem_private_key((folder / "fotowand-ca.key").read_bytes(), None)
    key = ec.generate_private_key(ec.SECP256R1())
    fake = (zertifikat._builder("x", root.subject, key, root_key, 30)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("bank.example")]), critical=False)
            .sign(root_key, hashes.SHA256()))
    (tmp_path / "x.crt").write_bytes(zertifikat._pem(fake))
    (tmp_path / "x.key").write_bytes(zertifikat._key_bytes(key))
    server = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    server.load_cert_chain(tmp_path / "x.crt", tmp_path / "x.key")
    a, b, c, d = (ssl.MemoryBIO() for _ in range(4))
    left = zertifikat.client_context(zertifikat.root_file(config)).wrap_bio(a, b, server_hostname="bank.example")
    right = server.wrap_bio(c, d, server_side=True)
    with pytest.raises(ssl.SSLCertVerificationError, match="permitted subtree"):
        for _ in range(4):
            for side, out, into in ((left, b, c), (right, d, a)):
                try:
                    side.do_handshake()
                except ssl.SSLWantReadError:
                    pass
                into.write(out.read())
