"""Bilanz, Auslesen, Zuordnung und Prüfliste zusammen: der Weg echter Dateien durch die Kette."""

from __future__ import annotations

import io
import zipfile
from email.message import EmailMessage
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from psycopg_pool import AsyncConnectionPool

from conftest import Zugang, abfrage, als
from vorlage import werkzeuge as w
from vorlage.bausteine import auslesen, bilanz
from vorlage.bausteine.protokoll import Ablehnung


def pdf(*seiten: str | None) -> bytes:
    """Jede Seite mit Text, oder mit None als Scan (nur Zeichnung, kein Text)."""
    objekte = ["<< /Type /Catalog /Pages 2 0 R >>", "", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for text in seiten:
        inhalt = f"BT /F1 12 Tf 40 700 Td ({text}) Tj ET" if text is not None else "0 0 100 100 re f"
        objekte.append(f"<< /Length {len(inhalt)} >>\nstream\n{inhalt}\nendstream")
        objekte.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {len(objekte)} 0 R "
            "/Resources << /Font << /F1 3 0 R >> >> >>"
        )
    kinder = " ".join(f"{5 + 2 * n} 0 R" for n in range(len(seiten)))
    objekte[1] = f"<< /Type /Pages /Kids [{kinder}] /Count {len(seiten)} >>"
    aus, stellen = b"%PDF-1.4\n", []
    for nr, o in enumerate(objekte, 1):
        stellen.append(len(aus))
        aus += f"{nr} 0 obj\n{o}\nendobj\n".encode()
    tabelle = "".join(f"{s:010} 00000 n \n" for s in stellen)
    ende = f"trailer << /Size {len(objekte) + 1} /Root 1 0 R >>\nstartxref\n{len(aus)}\n%%EOF"
    return aus + f"xref\n0 {len(objekte) + 1}\n0000000000 65535 f \n{tabelle}{ende}".encode()


def archiv(**dateien: bytes) -> bytes:
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w") as z:
        for name, inhalt in dateien.items():
            z.writestr(name, inhalt)
    return puffer.getvalue()


def mail(**anhaenge: bytes) -> bytes:
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "a@probe.test", "b@probe.test", "Lieferung"
    m.set_content("Siehe Anhang.")
    for name, inhalt in anhaenge.items():
        m.add_attachment(inhalt, maintype="application", subtype="octet-stream", filename=name)
    return m.as_bytes()


class Abschreiber:
    name = "abschreiber"

    def bildseiten(self, daten: bytes) -> int:
        return 1

    def lesen(self, daten: bytes, seite: int) -> str:
        return f"von Seite {seite} gelesen"


@pytest.fixture
def quelle(tmp_path: Path) -> Path:
    ordner = tmp_path / "eingang"
    ordner.mkdir()
    return ordner


async def einlesen(pool: AsyncConnectionPool, quelle: Path, **extra) -> tuple[bilanz.Ergebnis | None, dict[str, dict]]:
    quellen = {"eingang": quelle}
    stufen = w.kette(quellen, **extra)
    async with pool.connection() as conn:
        await auslesen.bestand_aufnehmen(conn, quellen)
    ergebnis = await bilanz.lauf(pool, stufen)
    async with pool.connection() as conn:
        stand = {z["stufe"]: z for z in await bilanz.zaehlen(conn, stufen)}
    for z in stand.values():
        assert z["ok"] + z["bewusst"] + z["fehler"] + z["offen"] == z["gesamt"], "nichts fehlt, nichts zählt doppelt"
    return ergebnis, stand


def gruende(z: Zugang) -> dict[str, str]:
    return dict(abfrage(z.migration, "SELECT schluessel, grund FROM bilanz WHERE zustand = 'fehler'"))


async def test_alles_kommt_an_auch_aus_archiv_und_mail(pool: AsyncConnectionPool, bereit: Zugang, quelle: Path):
    (quelle / "wald").mkdir()
    (quelle / "wald/brief.pdf").write_bytes(pdf("Hallo Eiche", "Seite zwei"))
    innen = archiv(**{"tief.txt": b"Fichte ganz innen"})
    (quelle / "wald/paket.ZIP").write_bytes(archiv(**{"a.txt": "Lärche".encode("cp1252"), "innen.zip": innen}))
    (quelle / "wald/post.eml").write_bytes(mail(**{"anhang.pdf": pdf("Tanne im Anhang")}))
    with als("bearbeiten"):
        await w.thema_anlegen(kennung="wald", titel="Wald", stichwort="Baum")
        ergebnis, stand = await einlesen(pool, quelle)
        assert ergebnis == bilanz.Ergebnis(None), gruende(bereit)
        assert stand["zuordnung"]["ok"] == 7
        for wort, wo in [("Eiche", "wald/brief.pdf"), ("Fichte", "wald/paket.ZIP!innen.zip!tief.txt")]:
            assert [f["schluessel"] for f in await w.dateien_suchen(worte=wort)] == [wo]
        assert [f["thema"] for f in await w.dateien_suchen(worte="Tanne")] == ["wald"]
        assert [f["schluessel"] for f in await w.dateien_suchen(worte="Lärche")] == ["wald/paket.ZIP!a.txt"]
    assert abfrage(bereit.migration, "SELECT seiten FROM datei WHERE schluessel = 'wald/brief.pdf'") == [(2,)]


async def test_was_nicht_lesbar_ist_haelt_die_kette_an(pool: AsyncConnectionPool, bereit: Zugang, quelle: Path):
    (quelle / "gut.txt").write_text("lesbar")
    (quelle / "plan.dwg").write_bytes(b"AC1027\x00")
    (quelle / "ohne").write_bytes(b"\x00\x01")
    (quelle / "scan.pdf").write_bytes(pdf("Text", None))
    (quelle / "kaputt.pdf").write_bytes(b"%PDF-1.4 abgeschnitten")
    ergebnis, stand = await einlesen(pool, quelle)
    assert ergebnis == bilanz.Ergebnis("text", fehler=4)
    assert stand["text"]["ok"] == 1 and stand["zuordnung"]["offen"] == 5, "die nächste Stufe hat noch nichts angefasst"
    g = gruende(bereit)
    assert ".dwg" in g["plan.dwg"] and "ohne Endung" in g["ohne"] and "beschädigt" in g["kaputt.pdf"]
    assert "1 von 2 Seiten sind Scans" in g["scan.pdf"]


async def test_ausnahme_und_texterkennung_schliessen_die_luecken(pool: AsyncConnectionPool, bereit: Zugang, quelle: Path):
    (quelle / "plan.dwg").write_bytes(b"AC1027\x00")
    (quelle / "scan.pdf").write_bytes(pdf("Text", None))
    await einlesen(pool, quelle)
    async with pool.connection() as conn:
        with pytest.raises(Ablehnung, match="Grund"):
            await bilanz.ausnehmen(conn, "text", "eingang", "plan.dwg", " ", "anna")
        await bilanz.ausnehmen(conn, "text", "eingang", "plan.dwg", "Zeichnung ohne Text", "anna")
    with als("bearbeiten"):
        await w.thema_anlegen(kennung="akte", titel="Akte", stichwort="gelesen")
        ergebnis, stand = await einlesen(pool, quelle, texterkennung=Abschreiber())
    assert ergebnis == bilanz.Ergebnis(None) and stand["text"]["bewusst"] == 1
    assert stand["zuordnung"]["bewusst"] == 1, "die Ausnahme gilt auch in den folgenden Stufen"
    assert abfrage(bereit.migration, "SELECT text FROM datei WHERE schluessel = 'scan.pdf'") == [("Text\fvon Seite 2 gelesen",)]


async def test_unklares_entscheidet_ein_mensch(pool: AsyncConnectionPool, bereit: Zugang, quelle: Path):
    (quelle / "beides.txt").write_text("Baum und Fluss")
    folge = w.dienst.werkzeuge["fall_entscheiden"].funktion
    with als("bearbeiten", "anna"):
        await w.thema_anlegen(kennung="wald", titel="Wald", stichwort="Baum")
        await w.thema_anlegen(kennung="wasser", titel="Wasser", stichwort="Fluss")
        ergebnis, _ = await einlesen(pool, quelle)
        assert ergebnis == bilanz.Ergebnis("zuordnung", offen=1)
        await einlesen(pool, quelle)
        liste = await w.dienst.werkzeuge["pruefliste"].funktion()
        assert liste["offen"] == {"zuordnung": 1}, "ein zweiter Lauf fragt nicht noch einmal"
        fall = liste["faelle"][0]
        assert {v["antwort"] for v in fall["vorschlaege"]} == {"wald", "wasser"}
        assert "nennt „Fluss“" in str(fall["vorschlaege"])
        with pytest.raises(ToolError, match="gibt es nicht"):
            await folge(nr=fall["nr"], antwort="wüste")
    with als("bearbeiten", "bot", ist_agent=True), pytest.raises(ToolError, match="ein Mensch"):
        await folge(nr=fall["nr"], antwort="wald")
    with als("bearbeiten", "anna"):
        assert (await folge(nr=fall["nr"], antwort="wald"))["offen"] == {}
        with pytest.raises(ToolError, match="schon entschieden"):
            await folge(nr=fall["nr"], antwort="wasser")
        ergebnis, _ = await einlesen(pool, quelle)
    assert ergebnis == bilanz.Ergebnis(None)
    assert abfrage(bereit.migration, "SELECT ziel, von, durch_mensch FROM zuordnung") == [("wald", "anna", True)]


async def test_vergessene_datei_faellt_von_selbst_auf(pool: AsyncConnectionPool, bereit: Zugang, quelle: Path):
    (quelle / "a.txt").write_text("Baum")
    with als("bearbeiten"):
        await w.thema_anlegen(kennung="wald", titel="Wald", stichwort="Baum")
    await einlesen(pool, quelle)
    async with pool.connection() as conn:
        await bilanz.melden(conn, "eingang", ["spaeter.txt"])
        [auspacken, *_] = await bilanz.zaehlen(conn, w.STUFEN)
    assert auspacken["offen"] == 1
    assert (await bilanz.gesundheit(w.STUFEN)(pool))["bilanz_offen"] == 3


async def test_nur_ein_lauf_zur_zeit(pool: AsyncConnectionPool):
    async with pool.connection() as conn:
        await conn.execute("SELECT pg_advisory_lock(hashtext('dstack:kette'))")
        await conn.commit()
        try:
            assert await bilanz.lauf(pool, w.STUFEN) is None
        finally:
            await conn.execute("SELECT pg_advisory_unlock(hashtext('dstack:kette'))")


async def test_fehlender_ordner_ist_keine_leere_quelle(pool: AsyncConnectionPool, tmp_path: Path):
    async with pool.connection() as conn:
        with pytest.raises(Ablehnung, match="nicht erreichbar"):
            await auslesen.bestand_aufnehmen(conn, {"weg": tmp_path / "weg"})


def test_pfad_bleibt_in_der_quelle(quelle: Path):
    (quelle.parent / "geheim.txt").write_text("x")
    (quelle / "verweis.txt").symlink_to(quelle.parent / "geheim.txt")
    for schluessel in ("../geheim.txt", "verweis.txt"):
        with pytest.raises(Ablehnung, match="aus der Quelle heraus"):
            auslesen.oeffnen({"eingang": quelle}, "eingang", schluessel)


def test_gleiche_namen_im_archiv_gehen_nicht_verloren():
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w") as z, pytest.warns(UserWarning, match="Duplicate"):
        z.writestr("a.txt", b"eins")
        z.writestr("a.txt", b"zwei")
    datei = auslesen.Datei("zip", "", puffer.getvalue())
    assert dict(auslesen.teile(datei)) == {"a.txt": b"eins", "2~a.txt": b"zwei"}


def test_office_und_html():
    w_ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    s_ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    docx = archiv(**{"word/document.xml": f'<d xmlns="{w_ns}"><p><r><t>Erster</t></r></p><p><t>Zweiter</t></p></d>'.encode()})
    xlsx = archiv(
        **{
            "xl/workbook.xml": b"<w/>",
            "xl/sharedStrings.xml": f'<s xmlns="{s_ns}"><si><t>Wort</t></si></s>'.encode(),
            "xl/worksheets/sheet1.xml": f'<s xmlns="{s_ns}"><row><c t="s"><v>0</v></c><c><v>12.5</v></c></row></s>'.encode(),
        }
    )
    for daten, name, erwartet in [
        (docx, "a.docx", ["Erster\nZweiter"]),
        (xlsx, "a.bin", ["Wort\t12.5"]),
        (b"<style>x</style><p>Hallo</p><script>y</script>", "a.html", ["Hallo"]),
    ]:
        assert auslesen.lesen(auslesen.Datei(auslesen.art_von(daten, name), "", daten)) == (erwartet, [])
    boese = archiv(**{"word/document.xml": b'<!DOCTYPE d [<!ENTITY a "x">]><d>&a;</d>'})
    with pytest.raises(Ablehnung, match="XML"):
        auslesen.lesen(auslesen.Datei("docx", "", boese))
