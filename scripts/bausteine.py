#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# ///
"""Bausteine in Dienste kopieren und prüfen, wer nicht auf Stand ist.

    scripts/bausteine.py pruefen  <dienst> [<dienst> …]
    scripts/bausteine.py kopieren <dienst> [<baustein> …] [--ueberschreiben]

Jeder Dienst merkt sich in `dstack.json` Version und Prüfsumme der kopierten Dateien. So ist unterscheidbar, ob ein Baustein
hier neuer ist (veraltet) oder dort angepasst wurde (angepasst). Angepasste Dateien überschreibt `kopieren` nie von selbst.
"""

import hashlib
import json
import sys
from pathlib import Path

WURZEL = Path(__file__).resolve().parents[1]
REGISTER = json.loads((WURZEL / "dstack.json").read_text())["bausteine"]


def summe(datei: Path) -> str:
    return hashlib.sha256(datei.read_bytes()).hexdigest()


def ziel_ordner(dienst: Path) -> Path:
    treffer = list(dienst.glob("src/*/bausteine"))
    if len(treffer) != 1:
        sys.exit(f"{dienst}: genau ein Ordner src/<paket>/bausteine erwartet")
    return treffer[0]


def stand_lesen(dienst: Path) -> dict:
    datei = dienst / "dstack.json"
    return json.loads(datei.read_text()) if datei.exists() else {"quelle": "dstack", "bausteine": {}}


def zustand(ordner: Path, name: str, gemerkt: dict) -> tuple[str, list[str]]:
    """aktuell | veraltet | angepasst | fehlt, dazu die betroffenen Dateien"""
    angepasst, veraltet = [], []
    for quelle in map(WURZEL.joinpath, REGISTER[name]["dateien"]):
        kopie = ordner / quelle.name
        if not kopie.exists():
            return "fehlt", [quelle.name]
        if summe(kopie) == summe(quelle):
            continue
        (veraltet if summe(kopie) == gemerkt.get("dateien", {}).get(quelle.name) else angepasst).append(quelle.name)
    if angepasst:
        return "angepasst", angepasst
    if veraltet or gemerkt.get("version") != REGISTER[name]["version"]:
        return "veraltet", veraltet
    return "aktuell", []


def pruefen(dienste: list[Path]) -> int:
    schlecht = 0
    for dienst in dienste:
        ordner, bausteine = ziel_ordner(dienst), stand_lesen(dienst)["bausteine"]
        bekannt = {Path(d).name for name in bausteine for d in REGISTER.get(name, {}).get("dateien", [])}
        for datei in sorted(ordner.glob("*.py")):
            if datei.name != "__init__.py" and datei.name not in bekannt:
                print(f"{dienst.name}: {datei.name} steht nicht in dstack.json")
                schlecht += 1
        for name, gemerkt in bausteine.items():
            if name not in REGISTER:
                print(f"{dienst.name}: Baustein {name} gibt es nicht mehr")
                schlecht += 1
                continue
            was, dateien = zustand(ordner, name, gemerkt)
            print(f"{dienst.name}: {name} {gemerkt['version']} → {REGISTER[name]['version']} {was} {' '.join(dateien)}".rstrip())
            schlecht += was != "aktuell"
    return int(schlecht > 0)


def kopieren(dienst: Path, namen: list[str], ueberschreiben: bool) -> int:
    ordner, stand = ziel_ordner(dienst), stand_lesen(dienst)
    offen, auswahl = list(namen or stand["bausteine"] or REGISTER), []
    while offen:
        name = offen.pop(0)
        if name not in REGISTER:
            sys.exit(f"Unbekannter Baustein {name}. Vorhanden: {', '.join(REGISTER)}")
        if name not in auswahl:
            auswahl.append(name)
            offen += REGISTER[name].get("braucht", [])
    schlecht = 0
    for name in auswahl:
        was, dateien = zustand(ordner, name, stand["bausteine"].get(name, {}))
        if was == "angepasst" and not ueberschreiben:
            print(f"{name}: angepasst ({' '.join(dateien)}), nicht überschrieben. Unterschied ansehen und von Hand übernehmen.")
            schlecht = 1
            continue
        for quelle in map(WURZEL.joinpath, REGISTER[name]["dateien"]):
            (ordner / quelle.name).write_bytes(quelle.read_bytes())
        stand["bausteine"][name] = {
            "version": REGISTER[name]["version"],
            "dateien": {Path(d).name: summe(WURZEL / d) for d in REGISTER[name]["dateien"]},
        }
        print(f"{name}: {REGISTER[name]['version']} kopiert")
    (dienst / "dstack.json").write_text(json.dumps(stand, ensure_ascii=False, indent=2) + "\n")
    return schlecht


def main() -> int:
    argumente = [a for a in sys.argv[1:] if a != "--ueberschreiben"]
    match argumente:
        case ["pruefen", *dienste] if dienste:
            return pruefen([Path(d).resolve() for d in dienste])
        case ["kopieren", dienst, *namen]:
            return kopieren(Path(dienst).resolve(), namen, "--ueberschreiben" in sys.argv)
    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
