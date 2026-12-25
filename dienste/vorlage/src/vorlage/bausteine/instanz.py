"""Eine Instanz: eine Datei mit Einstellungen, dazu eigene Datenbank, eigener Dienst und eigene Schlüssel.

Alles, was zwei Instanzen unterscheidet, steht in `instanzen/<kürzel>/instanz.toml`. Der gemeinsame Code fragt nie nach einem
Kürzel. In Texten steht ein Platzhalter wie ⟦name⟧, den `einsetzen` füllt. Ein Prozess bedient genau eine Instanz.
"""

from __future__ import annotations

import os
import re
import subprocess
import tomllib
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

KUERZEL = re.compile(r"[a-z][a-z0-9]{1,15}")
PLATZHALTER = re.compile(r"⟦(\w+)⟧")
# Die Werte landen in JavaScript, HTML, JSON und SQL: Zeichen mit Bedeutung sind deshalb überall verboten
VERBOTEN = re.compile(r"""["'`\\$<>{}%⟦⟧\x00-\x1f]""")
EIGENER_RECHNER = re.compile(r"http://(127\.0\.0\.1|localhost):\d{2,5}")
MODELL = re.compile(r"[A-Za-z0-9][\w./-]*(:[\w.-]+)?")
GEHEIMNIS = re.compile(r"op://\S.*|env:[A-Z][A-Z0-9_]*")

FELDER = {
    "instanz": {"kuerzel", "name", "produkt", "ansprechpartner", "dienst"},
    "netz": {"lokal", "lan", "hostnamen", "dashboard_port", "aufrufe_je_minute"},
    "datenbank": {"host", "port", "name"},
    "ordner": {"betrieb", "sicherung", "sicherung_netz"},
    "geheimnisse": {"tls", "ereignisse"},
    "ereignisse": {"ziel"},
    "meldung": {"programm"},
    "modelle": {"adresse", "kontext", "texterkennung", "vorschlaege"},
    "module": None,  # Namen vergibt der Dienst
    "texte": None,  # eigene Platzhalter
    "quellen": None,  # Name im Bestand → Ordner
}


class InstanzFehler(ValueError):
    """Die Einstellungen stimmen nicht. Der Text sagt, was in instanz.toml zu ändern ist."""


@dataclass(frozen=True)
class Instanz:
    kuerzel: str
    name: str
    produkt: str
    ansprechpartner: str
    dienst: str
    datei: Path
    betrieb: Path  # Postgres, Personen-Datei und Sperren, außerhalb des Repositorys
    lokal: str
    lan: str
    hostnamen: tuple[str, ...]
    dashboard_port: int
    aufrufe_je_minute: int
    datenbank: str
    db_host: str
    db_port: int
    db_eigen: bool
    sicherung: Path
    sicherung_netz: str
    ereignis_ziel: str
    meldung: str  # Programm, das bei gescheiterter Sicherung mit Titel und Text aufgerufen wird
    geheimnisse: Mapping[str, str] = field(repr=False)
    modelle: Mapping[str, str]  # Aufgabe → Name des Modells
    modell_adresse: str
    modell_kontext: int
    module: frozenset[str]
    quellen: Mapping[str, Path]
    texte: Mapping[str, str]

    @property
    def personen(self) -> Path:
        return self.betrieb / "personen.toml"

    @property
    def adresse(self) -> str:
        """Unter dieser Adresse erreicht die Erweiterung den Dienst."""
        return f"https://{self.lan}" if self.lan else f"http://{self.lokal}"

    @property
    def hosts(self) -> list[str]:
        """Host-Zeilen, auf die der Dienst antwortet."""
        port = self.lokal.rpartition(":")[2]
        aus = [self.lokal, f"localhost:{port}"]
        if self.lan:
            aus += [self.lan, *(f"{n}:{self.lan.rpartition(':')[2]}" for n in self.hostnamen)]
        return list(dict.fromkeys(aus))

    def dsn(self, rolle: str = "") -> str:
        return f"dbname={self.datenbank} host='{self.db_host}' port={self.db_port}" + (f" user={rolle}" if rolle else "")

    def einsetzen(self, text: str) -> str:
        """Unbekannte Platzhalter bleiben stehen, damit sie auffallen."""
        return PLATZHALTER.sub(lambda m: self.texte.get(m[1], m[0]), text) if "⟦" in text else text

    def geheimnis(self, name: str) -> str:
        """Löst einen Verweis auf, erst wenn er gebraucht wird. Der Wert bleibt im Speicher."""
        verweis = self.geheimnisse.get(name, "")
        if not verweis:
            raise InstanzFehler(f"[geheimnisse] {name} fehlt")
        if verweis.startswith("env:"):
            wert = os.environ.get(verweis[4:], "")
        else:
            lauf = subprocess.run(["op", "read", "--no-newline", verweis], capture_output=True, text=True)
            wert = lauf.stdout if lauf.returncode == 0 else ""
        if not wert:
            raise InstanzFehler(f"[geheimnisse] {name}: {verweis} ist nicht lesbar")
        return wert


def _adresse(wert: str, feld: str) -> str:
    host, _, port = wert.rpartition(":")
    if not host or not port.isascii() or not port.isdigit() or not 1024 <= int(port) <= 65535:
        raise InstanzFehler(f"netz.{feld}: Adresse mit Port erwartet, zum Beispiel 127.0.0.1:8865")
    return wert


def aus_daten(d: Mapping[str, Any], datei: Path) -> Instanz:
    if fremd := set(d) - FELDER.keys():
        raise InstanzFehler(f"Unbekannte Abschnitte: {', '.join(sorted(fremd))}")
    for abschnitt, erlaubt in FELDER.items():
        if erlaubt is not None and (fremd := set(d.get(abschnitt, {})) - erlaubt):
            raise InstanzFehler(f"[{abschnitt}] kennt nicht: {', '.join(sorted(fremd))}")
    i, n, b, o = (d.get(x, {}) for x in ("instanz", "netz", "datenbank", "ordner"))
    k = i.get("kuerzel", "")
    if not KUERZEL.fullmatch(k):
        raise InstanzFehler("instanz.kuerzel: 2 bis 16 Zeichen, nur a–z und 0–9, vorn ein Buchstabe")
    if not str(i.get("name", "")).strip():
        raise InstanzFehler("instanz.name fehlt")
    for name, verweis in d.get("geheimnisse", {}).items():
        if verweis and not GEHEIMNIS.fullmatch(verweis):
            raise InstanzFehler(f"[geheimnisse] {name}: hier steht nie ein Geheimnis, nur ein Verweis (op://… oder env:NAME)")
    if fremd := [m for m, an in d.get("module", {}).items() if not isinstance(an, bool)]:
        raise InstanzFehler(f"[module] {', '.join(fremd)}: true oder false")
    lan, tls = n.get("lan", ""), d.get("geheimnisse", {}).get("tls", "")
    if lan and not tls:
        raise InstanzFehler("netz.lan braucht [geheimnisse] tls: Im Netz spricht der Dienst nur verschlüsselt")
    lokal = _adresse(n.get("lokal", "127.0.0.1:8865"), "lokal")
    if lokal.rpartition(":")[0] != "127.0.0.1":
        raise InstanzFehler("netz.lokal: nur 127.0.0.1. Für das Netz gibt es netz.lan")
    ziel = d.get("ereignisse", {}).get("ziel", "")
    if bool(ziel) != bool(d.get("geheimnisse", {}).get("ereignisse", "")):
        raise InstanzFehler("[ereignisse] ziel und [geheimnisse] ereignisse gehören zusammen")
    m = d.get("modelle", {})
    modell_adresse = m.get("adresse", "http://127.0.0.1:11434")
    if not EIGENER_RECHNER.fullmatch(modell_adresse):
        raise InstanzFehler("modelle.adresse: nur dieser Rechner, zum Beispiel http://127.0.0.1:11434")
    modelle = {a: m[a] for a in ("texterkennung", "vorschlaege") if m.get(a)}
    if fremd := [a for a, name in modelle.items() if not isinstance(name, str) or not MODELL.fullmatch(name)]:
        raise InstanzFehler(f"[modelle] {', '.join(fremd)}: Name eines Modells erwartet, wie „ollama list“ ihn zeigt")
    if not KUERZEL.fullmatch(b.get("name", k)):
        raise InstanzFehler("datenbank.name: nur a–z und 0–9, vorn ein Buchstabe")
    if VERBOTEN.search(b.get("host", "")):
        raise InstanzFehler("datenbank.host enthält unerlaubte Zeichen")
    betrieb = Path(o.get("betrieb") or f"~/.local/share/dstack/{k}").expanduser()
    werte = {
        "kuerzel": k,
        "name": i["name"],
        "produkt": i.get("produkt") or f"{i['name']}-Daten",
        "ansprechpartner": i.get("ansprechpartner") or "der IT",
        "dashboard_port": str(n.get("dashboard_port", 47911)),
        "adresse": f"https://{_adresse(lan, 'lan')}" if lan else f"http://{lokal}",
    }
    eigene = d.get("texte", {})
    if doppelt := set(eigene) & set(werte):
        raise InstanzFehler(f"[texte] {', '.join(sorted(doppelt))}: ist schon vergeben")
    for name, wert in (werte | eigene).items():
        if not isinstance(wert, str) or VERBOTEN.search(wert):
            raise InstanzFehler(f"{name}: Anführungszeichen, Klammern <>, $, {{}}, % und Backslash sind nicht erlaubt")
    return Instanz(
        kuerzel=k,
        name=werte["name"],
        produkt=werte["produkt"],
        ansprechpartner=werte["ansprechpartner"],
        dienst=i.get("dienst", "dienste/vorlage"),
        datei=datei,
        betrieb=betrieb,
        lokal=lokal,
        lan=lan,
        hostnamen=tuple(n.get("hostnamen", ())),
        dashboard_port=int(werte["dashboard_port"]),
        aufrufe_je_minute=int(n.get("aufrufe_je_minute", 120)),
        datenbank=b.get("name", k),
        db_host=b.get("host") or str(betrieb / "pg"),
        db_port=int(b.get("port", 5432)),
        db_eigen=not b.get("host"),
        sicherung=Path(o.get("sicherung") or betrieb / "sicherung").expanduser(),
        sicherung_netz=o.get("sicherung_netz", ""),
        ereignis_ziel=ziel,
        meldung=str(Path(d["meldung"]["programm"]).expanduser()) if d.get("meldung", {}).get("programm") else "",
        geheimnisse=dict(d.get("geheimnisse", {})),
        modelle=modelle,
        modell_adresse=modell_adresse,
        modell_kontext=int(m.get("kontext", 16_384)),
        module=frozenset(m for m, an in d.get("module", {}).items() if an),
        quellen={q: Path(p).expanduser() for q, p in d.get("quellen", {}).items()},
        texte=werte | eigene,
    )


def laden(datei: Path) -> Instanz:
    """`datei` ist die instanz.toml oder ihr Ordner."""
    datei = datei / "instanz.toml" if datei.is_dir() else datei
    if not datei.is_file():
        raise InstanzFehler(f"{datei} fehlt")
    try:
        return aus_daten(tomllib.loads(datei.read_text(encoding="utf-8")), datei)
    except tomllib.TOMLDecodeError as fehler:
        raise InstanzFehler(f"{datei}: {fehler}") from None


def zusammenstoesse(instanzen: Sequence[Instanz]) -> list[str]:
    """Was sich zwei Instanzen auf einem Rechner nie teilen dürfen."""
    fehler = []
    merkmale = {
        "Kürzel": lambda i: i.kuerzel,
        "Port des Dienstes": lambda i: i.lokal.rpartition(":")[2],
        "Adresse im Netz": lambda i: i.lan,
        "Port des Dashboards": lambda i: i.dashboard_port,
        "Betriebsordner": lambda i: i.betrieb,
        "Sicherungsordner": lambda i: i.sicherung,
        "Datenbank": lambda i: (i.db_host, i.db_port, i.datenbank),
    }
    for was, wert in merkmale.items():
        gesehen: dict[Any, str] = {}
        for i in instanzen:
            if not (w := wert(i)):
                continue
            if w in gesehen:
                fehler.append(f"{was} doppelt: {gesehen[w]} und {i.datei.parent.name}")
            gesehen.setdefault(w, i.datei.parent.name)
    return fehler


def fehlende_module(instanz: Instanz, bekannt: Collection[str]) -> list[str]:
    return sorted(instanz.module - set(bekannt))
