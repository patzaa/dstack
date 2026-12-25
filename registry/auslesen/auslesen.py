"""Aus jeder Datei Text machen, und nichts still übergehen.

Die Art entscheidet der Inhalt, nicht die Endung. Archive und Mails werden ausgepackt; jedes Teil darin ist ein eigenes Ding
mit dem Schlüssel `archiv.zip!teil.pdf` und durchläuft dieselbe Kette. Was dieser Baustein nicht lesen kann, meldet er als Fehler:

    unbekannte Dateiart      eigenen Leser eintragen oder die Datei mit Grund ausnehmen
    Seite ist ein Scan       `texterkennung` angeben (Baustein `modelle` oder eigenes Programm), sonst bleibt die Datei eine Lücke
"""

from __future__ import annotations

import email
import email.policy
import hashlib
import io
import re
import zipfile
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Protocol
from xml.etree import ElementTree

from psycopg import AsyncConnection

from .bilanz import melden
from .protokoll import Ablehnung

MIGRATION = """
CREATE TABLE datei (
    quelle text NOT NULL,
    schluessel text NOT NULL,
    sha256 text NOT NULL,
    art text NOT NULL,
    bytes bigint NOT NULL,
    seiten int NOT NULL,
    text text NOT NULL,
    gelesen_am timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (quelle, schluessel),
    FOREIGN KEY (quelle, schluessel) REFERENCES bestand
);
CREATE INDEX datei_sha256 ON datei (sha256);
CREATE INDEX datei_suche ON datei USING gin (to_tsvector('simple', text));
"""
MIGRATION_2 = """
ALTER TABLE datei ADD COLUMN erkannt_mit text, ADD COLUMN erkannte_seiten int[] NOT NULL DEFAULT '{}',
    ADD CHECK ((erkannt_mit IS NULL) = (erkannte_seiten = '{}'));
"""

TEIL = "!"
MAX_BYTES = 200_000_000
MAX_TIEFE = 5
MAX_TEILE = 20_000

Seiten = list[str]
Leser = Callable[[bytes], Seiten]


class Texterkennung(Protocol):
    @property
    def name(self) -> str: ...  # steht an jeder Datei, die damit gelesen wurde

    def bildseiten(self, daten: bytes) -> int: ...

    def lesen(self, daten: bytes, seite: int) -> str: ...  # PDF oder Bild, Seite ab 1


@dataclass(frozen=True)
class Datei:
    art: str
    sha256: str
    daten: bytes


def art_von(daten: bytes, name: str) -> str:
    """Kurzname der Dateiart nach dem Inhalt. Die Endung entscheidet nur bei reinem Text."""
    if daten[:1024].lstrip(b"\x00\t\r\n \xef\xbb\xbf").startswith(b"%PDF-"):
        return "pdf"
    if daten.startswith((b"\x89PNG", b"\xff\xd8\xff", b"II*\x00", b"MM\x00*")):
        return "bild"
    if daten.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(daten)) as z:
                namen = set(z.namelist())
        except zipfile.BadZipFile:
            return "beschädigtes Archiv"
        return "docx" if "word/document.xml" in namen else "xlsx" if "xl/workbook.xml" in namen else "zip"
    endung = Path(name).suffix.lower().lstrip(".")
    if endung == "eml":
        return "mail"
    if b"\x00" not in daten[:8192] and endung in {"txt", "md", "csv", "log", "json", "xml", "htm", "html"}:
        return "html" if endung in {"htm", "html"} else "text"
    return f".{endung}" if endung else "ohne Endung"


def _als_text(daten: bytes) -> str:
    for kodierung in ("utf-8-sig", "cp1252"):
        try:
            return daten.decode(kodierung)
        except UnicodeDecodeError:
            continue
    return daten.decode("latin-1")


class _Html(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.teile: list[str] = []
        self._stumm = 0

    def handle_starttag(self, tag: str, attrs: object) -> None:
        self._stumm += tag in {"script", "style"}
        if tag in {"p", "br", "div", "tr", "li", "h1", "h2", "h3"}:
            self.teile.append("\n")

    def handle_endtag(self, tag: str) -> None:
        self._stumm -= tag in {"script", "style"} and self._stumm > 0

    def handle_data(self, data: str) -> None:
        if not self._stumm:
            self.teile.append(data)


def _html(daten: bytes) -> Seiten:
    p = _Html()
    p.feed(_als_text(daten))
    return [re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", "".join(p.teile))).strip()]


def _xml(z: zipfile.ZipFile, name: str) -> ElementTree.Element:
    if z.getinfo(name).file_size > MAX_BYTES:
        raise Ablehnung("Datei ist ausgepackt zu groß.")
    daten = z.read(name)
    if b"<!DOCTYPE" in daten or b"<!ENTITY" in daten:  # Office-Dateien brauchen das nie, Angriffe schon
        raise Ablehnung("Datei enthält unerlaubte XML-Angaben.")
    return ElementTree.fromstring(daten)  # noqa: S314


def _docx(daten: bytes) -> Seiten:
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(daten)) as z:
        wurzel = _xml(z, "word/document.xml")
    return ["\n".join("".join(t.text or "" for t in absatz.iter(f"{w}t")) for absatz in wurzel.iter(f"{w}p"))]


def _xlsx(daten: bytes) -> Seiten:
    """Eine Seite je Tabellenblatt, Zellen mit Tabulator getrennt."""
    n = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(daten)) as z:
        namen = z.namelist()
        worte = []
        if "xl/sharedStrings.xml" in namen:
            worte = ["".join(t.text or "" for t in si.iter(f"{n}t")) for si in _xml(z, "xl/sharedStrings.xml").iter(f"{n}si")]
        blaetter = sorted(
            (x for x in namen if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", x)), key=lambda x: int(re.sub(r"\D", "", x))
        )
        seiten = []
        for blatt in blaetter:
            zeilen = []
            for zeile in _xml(z, blatt).iter(f"{n}row"):
                zellen = []
                for c in zeile.iter(f"{n}c"):
                    wert = c.findtext(f"{n}v") or "".join(t.text or "" for t in c.iter(f"{n}t"))
                    zellen.append(worte[int(wert)] if c.get("t") == "s" and wert else wert)
                zeilen.append("\t".join(zellen))
            seiten.append("\n".join(zeilen))
    return seiten


def _mail(daten: bytes) -> Seiten:
    m = email.message_from_bytes(daten, policy=email.policy.default)
    kopf = "\n".join(f"{k}: {m[k]}" for k in ("From", "To", "Cc", "Date", "Subject") if m[k])
    rumpf = m.get_body(("plain", "html"))
    text = "" if rumpf is None else rumpf.get_content()
    if rumpf is not None and rumpf.get_content_type() == "text/html":
        text = _html(text.encode())[0]
    return [f"{kopf}\n\n{text}".strip()]


LESER: dict[str, Leser] = {
    "text": lambda daten: [_als_text(daten)],
    "html": _html,
    "docx": _docx,
    "xlsx": _xlsx,
    "mail": _mail,
    "zip": lambda daten: [""],  # der Inhalt steckt in den Teilen
}


def _bemalt(seite: Any) -> bool:
    inhalt = seite.get_contents()
    return inhalt is not None and bool(inhalt.get_data().strip())


def _pdf(daten: bytes, texterkennung: Texterkennung | None) -> tuple[Seiten, list[int]]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        pdf = PdfReader(io.BytesIO(daten))
        if pdf.is_encrypted and not pdf.decrypt(""):
            raise Ablehnung("PDF ist mit einem Passwort geschützt.")
        seiten = [(s.extract_text() or "").strip() for s in pdf.pages]
        # Eine Seite ohne Text ist nur dann leer, wenn wirklich nichts auf ihr steht. Sonst ist sie ein Scan oder gezeichnet
        scans = [nr for nr, (s, text) in enumerate(zip(pdf.pages, seiten, strict=True), 1) if not text and _bemalt(s)]
    except PdfReadError:
        raise Ablehnung("PDF ist beschädigt.") from None
    if scans and texterkennung is None:
        raise Ablehnung(f"{len(scans)} von {len(seiten)} Seiten sind Scans, und es ist keine Texterkennung eingerichtet.")
    for nr in scans:
        seiten[nr - 1] = texterkennung.lesen(daten, nr)  # type: ignore[union-attr]
    return seiten, scans


def lesen(
    datei: Datei, texterkennung: Texterkennung | None = None, leser: Mapping[str, Leser] = LESER
) -> tuple[Seiten, list[int]]:
    """Text je Seite, dazu die Nummern der Seiten, die eine Texterkennung abgeschrieben hat."""
    if datei.art == "pdf":
        return _pdf(datei.daten, texterkennung)
    if datei.art == "bild":
        if texterkennung is None:
            raise Ablehnung("Bild, und es ist keine Texterkennung eingerichtet.")
        nummern = list(range(1, texterkennung.bildseiten(datei.daten) + 1))
        return [texterkennung.lesen(datei.daten, nr) for nr in nummern], nummern
    if datei.art not in leser:
        raise Ablehnung(f"Für die Dateiart {datei.art} gibt es keinen Leser.")
    return leser[datei.art](datei.daten), []


def teile(datei: Datei) -> Iterator[tuple[str, bytes]]:
    """Was in einem Archiv oder an einer Mail steckt. Doppelte Namen bekommen eine Nummer, keiner geht verloren."""
    gesehen: dict[str, int] = {}

    def eindeutig(name: str) -> str:
        name = name.replace(TEIL, "_") or "ohne Namen"
        gesehen[name] = gesehen.get(name, 0) + 1
        return name if gesehen[name] == 1 else f"{gesehen[name]}~{name}"

    if datei.art == "zip":
        with zipfile.ZipFile(io.BytesIO(datei.daten)) as z:
            eintraege = [e for e in z.infolist() if not e.is_dir()]
            if len(eintraege) > MAX_TEILE:
                raise Ablehnung(f"Archiv mit mehr als {MAX_TEILE} Dateien.")
            for e in eintraege:
                if e.flag_bits & 1:
                    raise Ablehnung("Archiv ist mit einem Passwort geschützt.")
                if e.file_size > MAX_BYTES:
                    raise Ablehnung("Archiv enthält eine zu große Datei.")
                with z.open(e) as offen:  # die Größe im Verzeichnis kann gelogen sein
                    inhalt = offen.read(MAX_BYTES + 1)
                if len(inhalt) > MAX_BYTES:
                    raise Ablehnung("Archiv enthält eine zu große Datei.")
                yield eindeutig(e.filename), inhalt
    elif datei.art == "mail":
        m = email.message_from_bytes(datei.daten, policy=email.policy.default)
        for anhang in m.iter_attachments():
            inhalt = anhang.get_payload(decode=True)
            if anhang.get_content_type() == "message/rfc822":
                yield eindeutig(f"{anhang.get_filename() or 'Mail'}.eml"), anhang.get_payload(0).as_bytes()  # type: ignore[union-attr]
            elif isinstance(inhalt, bytes):
                yield eindeutig(anhang.get_filename() or "Anhang"), inhalt


def _datei(daten: bytes, name: str) -> Datei:
    return Datei(art_von(daten, name), hashlib.sha256(daten).hexdigest(), daten)


def oeffnen(quellen: Mapping[str, Path], quelle: str, schluessel: str) -> Datei:
    """Holt eine Datei oder ein Teil daraus. Teile werden nie abgelegt, sondern jedes Mal aus dem Original geholt."""
    if quelle not in quellen:
        raise Ablehnung(f"Die Quelle {quelle} ist nicht eingerichtet.")
    aussen, *innen = schluessel.split(TEIL)
    ordner = quellen[quelle].resolve()
    pfad = (ordner / aussen).resolve()
    if not pfad.is_relative_to(ordner):
        raise Ablehnung("Der Pfad führt aus der Quelle heraus.")
    if not ordner.is_dir():
        raise Ablehnung("Der Ordner dieser Quelle ist gerade nicht erreichbar.")
    if not pfad.is_file():
        raise Ablehnung("Die Datei gibt es nicht mehr.")
    if pfad.stat().st_size > MAX_BYTES:
        raise Ablehnung(f"Datei ist größer als {MAX_BYTES // 1_000_000} MB.")
    datei = _datei(pfad.read_bytes(), aussen)
    for name in innen:
        daten = next((d for n, d in teile(datei) if n == name), None)
        if daten is None:
            raise Ablehnung("Dieses Teil gibt es nicht mehr.")
        datei = _datei(daten, name)
    return datei


async def bestand_aufnehmen(conn: AsyncConnection, quellen: Mapping[str, Path]) -> dict[str, int]:
    """Meldet JEDE Datei jeder Quelle, auch unbekannte Arten. Nicht erreichbare Ordner sind ein Fehler, keine leere Quelle."""
    neu = {}
    for quelle, ordner in quellen.items():
        if not ordner.is_dir():
            raise Ablehnung(f"Quelle {quelle}: Ordner nicht erreichbar.")
        dateien = [p.relative_to(ordner).as_posix() for p in sorted(ordner.rglob("*")) if p.is_file() and p.name != ".DS_Store"]
        if mit := [d for d in dateien if TEIL in d]:
            raise Ablehnung(
                f"Quelle {quelle}: {len(mit)} Dateinamen enthalten „{TEIL}“, das trennt Archiv und Teil. Bitte umbenennen."
            )
        neu[quelle] = await melden(conn, quelle, dateien)
    return neu


async def auspacken(conn: AsyncConnection, quellen: Mapping[str, Path], quelle: str, schluessel: str) -> None:
    """Stufe 1: Datei öffnen und alles melden, was in ihr steckt."""
    datei = oeffnen(quellen, quelle, schluessel)
    namen = [f"{schluessel}{TEIL}{name}" for name, _ in teile(datei)]
    if namen and schluessel.count(TEIL) >= MAX_TIEFE:
        raise Ablehnung(f"Mehr als {MAX_TIEFE} Archive ineinander.")
    if namen:
        await melden(conn, quelle, namen)


async def ablegen(
    conn: AsyncConnection,
    quellen: Mapping[str, Path],
    quelle: str,
    schluessel: str,
    texterkennung: Texterkennung | None = None,
    leser: Mapping[str, Leser] = LESER,
) -> None:
    """Stufe 2: Text jeder Seite in die Datenbank."""
    datei = oeffnen(quellen, quelle, schluessel)
    seiten, erkannt = lesen(datei, texterkennung, leser)
    text = "\f".join(seiten).replace("\x00", "")
    await conn.execute(
        """INSERT INTO datei (quelle, schluessel, sha256, art, bytes, seiten, text, erkannt_mit, erkannte_seiten)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (quelle, schluessel) DO UPDATE SET sha256 = excluded.sha256, art = excluded.art, bytes = excluded.bytes,
               seiten = excluded.seiten, text = excluded.text, erkannt_mit = excluded.erkannt_mit,
               erkannte_seiten = excluded.erkannte_seiten, gelesen_am = now()""",
        (
            quelle,
            schluessel,
            datei.sha256,
            datei.art,
            len(datei.daten),
            len(seiten),
            text,
            texterkennung.name if texterkennung and erkannt else None,
            erkannt,
        ),
    )
