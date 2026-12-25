"""Ein eigener Postgres je Testlauf, nur über einen Socket erreichbar. Berührt nie einen vorhandenen Server."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

ORTE = ("/opt/homebrew/opt/postgresql@18/bin", "/usr/lib/postgresql/18/bin")
# Ohne Spracheinstellung (launchd, leere Umgebung) startet Postgres auf dem Mac nicht
UMGEBUNG = os.environ | {"LC_ALL": "C"}


def programm(name: str) -> str:
    for ort in ORTE:
        if (Path(ort) / name).exists():
            return str(Path(ort) / name)
    gefunden = shutil.which(name)
    if not gefunden:
        raise RuntimeError(f"{name} fehlt (PostgreSQL 18 installieren)")
    return gefunden


@contextmanager
def postgres(tcp_port: int | None = None) -> Iterator[str]:
    """Liefert den Socket-Ordner. Mit `tcp_port` zusätzlich auf 127.0.0.1, für Programme ohne Socket."""
    ordner = Path(tempfile.mkdtemp(prefix="ds-"))
    lauschen = "-c listen_addresses=127.0.0.1" if tcp_port else "-c listen_addresses="
    port = tcp_port or 5432
    try:
        subprocess.run(
            [programm("initdb"), "-D", ordner / "d", "-U", "verwalter", "-A", "trust", "-E", "UTF8", "--no-sync"],
            check=True,
            capture_output=True,
            env=UMGEBUNG,
        )
        optionen = f"-k {ordner} -p {port} {lauschen} -c fsync=off -c max_connections=60"
        subprocess.run(
            [programm("pg_ctl"), "-D", ordner / "d", "-w", "-l", ordner / "log", "-o", optionen, "start"],
            check=True,
            capture_output=True,
            env=UMGEBUNG,
        )
        yield str(ordner)
    finally:
        subprocess.run([programm("pg_ctl"), "-D", ordner / "d", "-m", "immediate", "stop"], capture_output=True)
        shutil.rmtree(ordner, ignore_errors=True)
