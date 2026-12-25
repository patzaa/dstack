"""Verschlüsselung im eigenen Netz, ohne einen Schlüssel auf der Platte.

Zertifizierungsstelle und Serverschlüssel entstehen aus EINEM Geheimnis (Seed, mindestens 32 Zeichen). Die Zertifizierungsstelle
ist bei gleichem Seed Byte für Byte gleich: Ihr öffentlicher Teil liegt der Erweiterung bei und gilt dauerhaft. Das
Serverzertifikat entsteht bei jedem Start neu und lebt nur im Speicher.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import ipaddress
import os
from collections.abc import Sequence

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551  # Ordnung von P-256
# Feste Daten: sonst wäre die Zertifizierungsstelle bei jedem Start eine andere
VON, BIS = dt.datetime(2026, 1, 1, tzinfo=dt.UTC), dt.datetime(2046, 1, 1, tzinfo=dt.UTC)
GILT_TAGE = 397
PEM = serialization.Encoding.PEM


def _schluessel(kennung: str, seed: str, zweck: bytes) -> ec.EllipticCurvePrivateKey:
    if len(seed.strip()) < 32:
        raise ValueError("Der Seed für TLS braucht mindestens 32 Zeichen.")
    roh = HKDF(algorithm=hashes.SHA256(), length=48, salt=f"dstack {kennung} tls v1".encode(), info=zweck).derive(
        seed.strip().encode()
    )
    return ec.derive_private_key(int.from_bytes(roh, "big") % (_N - 1) + 1, ec.SECP256R1())


def _name(text: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])


def stelle(kennung: str, seed: str) -> x509.Certificate:
    """Die Zertifizierungsstelle einer Instanz."""
    schluessel, name = _schluessel(kennung, seed, b"ca"), _name(f"dstack {kennung} CA")
    nummer = int.from_bytes(hashlib.sha256(f"dstack {kennung} ca {seed.strip()}".encode()).digest()[:16], "big") >> 1
    return (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(schluessel.public_key())
        .serial_number(nummer)
        .not_valid_before(VON)
        .not_valid_after(BIS)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.KeyUsage(True, False, False, False, False, True, True, False, False), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(schluessel.public_key()), critical=False)
        .sign(schluessel, hashes.SHA256(), ecdsa_deterministic=True)
    )


def stelle_pem(kennung: str, seed: str) -> str:
    """Öffentlich. Gehört in die Erweiterung, damit sie genau dieser Instanz vertraut."""
    return stelle(kennung, seed).public_bytes(PEM).decode()


def server_material(kennung: str, seed: str, host: str, namen: Sequence[str] = ()) -> tuple[bytes, bytes]:
    """(Zertifikatskette, privater Schlüssel), nur für den Speicher bestimmt."""
    ca, ca_schluessel, schluessel = (
        stelle(kennung, seed),
        _schluessel(kennung, seed, b"ca"),
        _schluessel(kennung, seed, b"server"),
    )
    try:
        wo: x509.GeneralName = x509.IPAddress(ipaddress.ip_address(host))
    except ValueError:
        wo = x509.DNSName(host)
    jetzt = dt.datetime.now(dt.UTC)
    zertifikat = (
        x509.CertificateBuilder()
        .subject_name(_name(host))
        .issuer_name(ca.subject)
        .public_key(schluessel.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(jetzt - dt.timedelta(minutes=5))
        .not_valid_after(jetzt + dt.timedelta(days=GILT_TAGE))
        .add_extension(x509.SubjectAlternativeName([wo, *map(x509.DNSName, namen)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(schluessel.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_schluessel.public_key()), critical=False)
        .sign(ca_schluessel, hashes.SHA256())
    )
    privat = schluessel.private_bytes(PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return zertifikat.public_bytes(PEM) + ca.public_bytes(PEM), privat


def als_pipe(inhalt: bytes) -> str:
    """Server laden Schlüssel nur aus Dateien. Eine Pipe sieht für sie so aus, ohne dass etwas auf der Platte landet."""
    lesen, schreiben = os.pipe()
    with os.fdopen(schreiben, "wb") as ende:
        ende.write(inhalt)
    return f"/dev/fd/{lesen}"
