"""Eigenes Zertifikat, damit alles verschlüsselt über das Netz geht.

Es gibt zwei Teile: ein Stammzertifikat, dem die Endgeräte einmalig vertrauen (kommt auf den
USB-Stick), und daraus ausgestellt das Zertifikat des Servers. Ändert sich die IP-Adresse, stellt
die Fotowand nur das zweite neu aus, der Stick bleibt gültig.

Das Stammzertifikat gilt nur für eigene Netzadressen und diesen Rechner, nie für Webseiten: Selbst
mit gestohlenem Schlüssel ließe sich auf den Endgeräten keine Bank und kein Mailanbieter vortäuschen.
"""

import ipaddress
import os
import secrets
import shutil
import ssl
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

ROOT_NAME = "fotowand-ca.crt"
ROOT_DAYS, SERVER_DAYS = 800, 397
RENEW_BEFORE = timedelta(days=14)
PRIVATE = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "127.0.0.0/8")


class CertificateError(Exception):
    pass


def folder_of(config_path: Path) -> Path:
    return config_path.resolve().parent / "zertifikate"


def root_file(config_path: Path) -> Path:
    return folder_of(config_path) / ROOT_NAME


def _write(path: Path, content: bytes, secret: bool = False) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.unlink(missing_ok=True)
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                           0o600 if secret else 0o644), "wb") as handle:
        handle.write(content)
    os.replace(temporary, path)


def _key_bytes(key) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


def _pem(certificate) -> bytes:
    return certificate.public_bytes(serialization.Encoding.PEM)


def _builder(subject: str, issuer, key, issuer_key, days: int, limit=None):
    now = datetime.now(timezone.utc)
    end = now + timedelta(days=days)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)])
    return (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(issuer or name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))  # die Uhren der Laptops gehen nicht gleich
        .not_valid_after(min(end, limit) if limit else end)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()), critical=False)
    )


def _usage(**allowed) -> x509.KeyUsage:
    names = ("digital_signature", "content_commitment", "key_encipherment", "data_encipherment", "key_agreement",
             "key_cert_sign", "crl_sign", "encipher_only", "decipher_only")
    return x509.KeyUsage(**{name: allowed.get(name, False) for name in names})


def create_root(folder: Path, extra_addresses=()) -> x509.Certificate:
    """Neues Stammzertifikat. Endgeräte, die das alte kennen, brauchen danach den neuen Stick."""
    folder.mkdir(parents=True, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    networks = [ipaddress.ip_network(network) for network in PRIVATE]
    for address in extra_addresses:  # manche Netze vergeben öffentliche Adressen
        if not any(ipaddress.ip_address(address) in network for network in networks):
            networks.append(ipaddress.ip_network(address))
    certificate = (
        _builder(f"Fotowand {secrets.token_hex(3)}", None, key, key, ROOT_DAYS)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(_usage(key_cert_sign=True, crl_sign=True), critical=True)
        .add_extension(x509.NameConstraints(
            [x509.DNSName("localhost"), *(x509.IPAddress(network) for network in networks)], None), critical=True)
        .sign(key, hashes.SHA256())
    )
    _write(folder / "fotowand-ca.key", _key_bytes(key), secret=True)
    _write(folder / ROOT_NAME, _pem(certificate))
    return certificate


def _allowed(root: x509.Certificate, address: str) -> bool:
    permitted = root.extensions.get_extension_for_class(x509.NameConstraints).value.permitted_subtrees or []
    return any(
        isinstance(entry, x509.IPAddress) and ipaddress.ip_address(address) in entry.value for entry in permitted
    )


def _still_good(certificate: x509.Certificate, root: x509.Certificate, addresses) -> bool:
    try:
        certificate.verify_directly_issued_by(root)
    except Exception:
        return False
    names = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    covered = {str(address) for address in names.get_values_for_type(x509.IPAddress)}
    return (
        certificate.not_valid_after_utc - datetime.now(timezone.utc) > RENEW_BEFORE and set(addresses) <= covered
    )


def server_files(config_path: Path, addresses) -> tuple[Path, Path]:
    """(Zertifikat, Schlüssel) für den Server; stellt bei neuer IP-Adresse oder vor Ablauf neu aus."""
    folder = folder_of(config_path)
    certificate_file, key_file = folder / "server.crt", folder / "server.key"
    try:
        root = x509.load_pem_x509_certificate((folder / ROOT_NAME).read_bytes())
        root_key = serialization.load_pem_private_key((folder / "fotowand-ca.key").read_bytes(), None)
    except (OSError, ValueError) as error:
        raise CertificateError(
            "Verschlüsselung ist eingeschaltet, aber es gibt noch kein Zertifikat. "
            "Bitte einmal ausführen: uv run --offline fotowand zertifikat"
        ) from error
    if root.not_valid_after_utc - datetime.now(timezone.utc) <= RENEW_BEFORE:
        raise CertificateError(
            "Das Zertifikat läuft ab. Neu erstellen mit: uv run --offline fotowand zertifikat --neu "
            "(danach an allen Geräten neu installieren)."
        )
    wanted = ["127.0.0.1", *addresses]
    usable = [address for address in dict.fromkeys(wanted) if _allowed(root, address)]
    try:
        current = x509.load_pem_x509_certificate(certificate_file.read_bytes())
        ssl.create_default_context(ssl.Purpose.CLIENT_AUTH).load_cert_chain(certificate_file, key_file)
        if _still_good(current, root, usable):
            return certificate_file, key_file
    except (OSError, ValueError):
        pass
    key = ec.generate_private_key(ec.SECP256R1())
    names = [x509.DNSName("localhost"), *(x509.IPAddress(ipaddress.ip_address(address)) for address in usable)]
    certificate = (
        _builder("Fotowand Server", root.subject, key, root_key, SERVER_DAYS, root.not_valid_after_utc)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(_usage(digital_signature=True), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .sign(root_key, hashes.SHA256())
    )
    _write(key_file, _key_bytes(key), secret=True)
    _write(certificate_file, _pem(certificate))
    return certificate_file, key_file


def uncovered(config_path: Path, addresses) -> list[str]:
    """Adressen dieses Rechners, für die das Stammzertifikat nicht gilt."""
    root = x509.load_pem_x509_certificate(root_file(config_path).read_bytes())
    return [address for address in addresses if not _allowed(root, address)]


def thumbprint(certificate: x509.Certificate) -> str:
    """So zeigt ihn die Sicherheitsabfrage von Windows (SHA-1), in Achtergruppen."""
    text = certificate.fingerprint(hashes.SHA1()).hex().upper()
    return " ".join(text[start:start + 8] for start in range(0, len(text), 8))


INSTALL = """@echo off
rem Installiert das Zertifikat der Fotowand fuer den angemeldeten Benutzer.
certutil -user -addstore Root "%~dp0fotowand-ca.crt"
if errorlevel 1 (echo. & echo FEHLER: Das Zertifikat wurde nicht installiert.) else (echo. & echo Fertig. Bitte alle Browserfenster schliessen und neu oeffnen.)
pause
"""
REMOVE = """@echo off
rem Entfernt das Zertifikat der Fotowand nach der Veranstaltung.
certutil -user -delstore Root {thumbprint}
pause
"""
README = """Zertifikat der Fotowand
=======================

An jedem Windows-Laptop, der Seiten der Fotowand anzeigt:
1. zertifikat-installieren.bat doppelklicken.
2. Windows fragt nach. Der angezeigte Fingerabdruck (sha1) muss lauten:
   {thumbprint}
   Nur dann mit Ja bestaetigen.

An der Einlese-Station stattdessen:
   fotowand-ca.crt in den Ordner C:\\Fotowand\\zertifikate kopieren.

Nach der Veranstaltung: zertifikat-entfernen.bat doppelklicken.

Auf diesem Stick liegen keine geheimen Schluessel. Der Stick darf aber nicht
unbeaufsichtigt bleiben: Niemand soll das Zertifikat austauschen koennen.
"""


def export(config_path: Path) -> tuple[Path, str]:
    """Ordner für den USB-Stick: nur das öffentliche Stammzertifikat und Hilfen, nie ein Schlüssel."""
    source = root_file(config_path)
    root = x509.load_pem_x509_certificate(source.read_bytes())
    mark = thumbprint(root)
    target = folder_of(config_path) / "usb-stick"
    target.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target / ROOT_NAME)
    for name, text in (
        ("zertifikat-installieren.bat", INSTALL),
        ("zertifikat-entfernen.bat", REMOVE.format(thumbprint=mark.replace(" ", ""))),
        ("LIES-MICH.txt", README.format(thumbprint=mark)),
    ):
        (target / name).write_bytes(text.replace("\n", "\r\n").encode("ascii"))
    return target, mark


def client_context(root: Path) -> ssl.SSLContext:
    """Vertraut ausschließlich diesem Stammzertifikat, nicht den übrigen des Rechners."""
    try:
        return ssl.create_default_context(cafile=str(root))
    except (OSError, ssl.SSLError) as error:
        raise CertificateError(f"Zertifikat der Fotowand fehlt oder ist unlesbar: {root} ({error})") from error
