#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# ///
"""Neuen Dienst aus der Vorlage anlegen:  scripts/neuer_dienst.py <name> <zielordner>"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

WURZEL = Path(__file__).resolve().parents[1]
NICHT_KOPIEREN = shutil.ignore_patterns(".venv", "__pycache__", ".pytest_cache", ".ruff_cache", "uv.lock", "personen.toml")


def main() -> None:
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    name, ziel = sys.argv[1], Path(sys.argv[2]).resolve()
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,30}", name) or name == "vorlage":
        sys.exit("Name: kleine Buchstaben, Ziffern und _, höchstens 31 Zeichen, nicht „vorlage“")
    if ziel.exists():
        sys.exit(f"{ziel} gibt es schon")
    shutil.copytree(WURZEL / "dienste/vorlage", ziel, ignore=NICHT_KOPIEREN)
    (ziel / "src/vorlage").rename(ziel / f"src/{name}")
    for datei in ziel.rglob("*"):
        # Bausteine bleiben Byte für Byte gleich, sonst gälten sie als angepasst
        if datei.is_file() and datei.parent.name != "bausteine" and datei.suffix in {".py", ".toml", ".md"}:
            datei.write_text(re.sub(r"\bvorlage\b|(?<=_)vorlage\b", name, datei.read_text()))
    shutil.copy(WURZEL / ".gitignore", ziel / ".gitignore")
    # Der neue Name kann die Reihenfolge der Importe und Zeilenumbrüche verschieben
    ruff = ["uv", "run", "-q", "--project", WURZEL / "dienste/vorlage", "ruff"]
    subprocess.run([*ruff, "check", "-q", "--fix", ziel], check=True)
    subprocess.run([*ruff, "format", "-q", ziel], check=True)
    subprocess.run([WURZEL / "scripts/bausteine.py", "pruefen", ziel], check=True)
    print(f"\n{ziel} ist bereit. Als Nächstes src/{name}/werkzeuge.py und skills/ mit der eigenen Fachlogik füllen,")
    print("dann im neuen Ordner `uv run pytest`.")


if __name__ == "__main__":
    main()
