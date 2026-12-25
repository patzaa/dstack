from __future__ import annotations

import asyncio
import uuid

import psycopg
import pytest
from mcp.server.mcpserver.exceptions import ToolError
from psycopg_pool import AsyncConnectionPool

from conftest import Zugang, abfrage, als
from vorlage import werkzeuge as w
from vorlage.bausteine import freigabe, protokoll
from vorlage.bausteine.protokoll import Ablehnung, Aufruf


def zeilen(z: Zugang) -> list[tuple]:
    return abfrage(z.migration, "SELECT werkzeug, art, kennung, ergebnis, grund FROM protokoll ORDER BY am, id")


async def test_jede_rolle_darf_nur_das_ihre(pool: AsyncConnectionPool, bereit: Zugang):
    for rolle, liest, schreibt in [
        ("lesen", True, False),
        ("bearbeiten", True, True),
        ("verwalten", True, True),
        ("fremd", False, False),
    ]:
        with als(rolle):
            for aufruf, erlaubt in ((w.notizen(), liest), (w.notiz_anlegen(titel="T"), schreibt)):
                if erlaubt:
                    await aufruf
                else:
                    with pytest.raises(ToolError, match="darf"):
                        await aufruf
    ergebnisse = [z[3] for z in zeilen(bereit)]
    assert ergebnisse.count("ok") == 5 and ergebnisse.count("abgelehnt") == 3


async def test_ohne_anmeldung_geht_nichts(pool: AsyncConnectionPool):
    with pytest.raises(ToolError, match="Nicht angemeldet"):
        await w.notizen()


async def test_protokoll_enthaelt_keine_inhalte(pool: AsyncConnectionPool, bereit: Zugang):
    with als("bearbeiten", "anna", ist_agent=True):
        nr = (await w.notiz_anlegen(titel="Geheimer Titel", text="IBAN DE00"))["id"]
    [(zeile,)] = abfrage(bereit.migration, "SELECT to_jsonb(p) FROM protokoll p")
    assert zeile["ziel"] == nr and zeile["ist_agent"] is True and zeile["kennung"] == "anna"
    assert "Geheim" not in str(zeile) and "IBAN" not in str(zeile)


async def test_ohne_protokollzeile_keine_aenderung_und_keine_daten(pool: AsyncConnectionPool, bereit: Zugang):
    with psycopg.connect(bereit.migration) as conn:
        conn.execute("REVOKE INSERT ON protokoll FROM laufzeit_vorlage")
    with als("bearbeiten"):
        with pytest.raises(ToolError, match="Interner Fehler"):
            await w.notiz_anlegen(titel="T")
        with pytest.raises(ToolError, match="Interner Fehler"):
            await w.notizen()
    assert abfrage(bereit.migration, "SELECT (SELECT count(*) FROM notiz), (SELECT count(*) FROM ausgang)") == [(0, 0)]


async def test_fehler_rollt_zurueck_und_steht_im_protokoll(
    pool: AsyncConnectionPool, bereit: Zugang, monkeypatch: pytest.MonkeyPatch
):
    async def kaputt(*_: object) -> None:
        raise RuntimeError("Passwort 123")

    monkeypatch.setattr(w.ereignisse, "melden", kaputt)
    with als("bearbeiten"), pytest.raises(ToolError) as fehler:
        await w.notiz_anlegen(titel="T")
    assert "123" not in str(fehler.value)
    assert abfrage(bereit.migration, "SELECT count(*) FROM notiz") == [(0,)]
    assert zeilen(bereit) == [("notiz_anlegen", "schreiben", "test", "fehler", "RuntimeError")]


async def test_lesen_kann_nichts_schreiben(pool: AsyncConnectionPool):
    with als("verwalten"), pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        async with protokoll.aufruf(pool, "vorlage", "probe", "lesen", ["verwalten"], {}) as a:
            await a.sql.execute("DELETE FROM notiz")


async def test_abbruch_steht_im_protokoll(pool: AsyncConnectionPool, bereit: Zugang):
    async def lang() -> None:
        async with protokoll.aufruf(pool, "vorlage", "lang", "schreiben", ["verwalten"], {}):
            await asyncio.sleep(30)

    with als("verwalten"):
        aufgabe = asyncio.create_task(lang())
        await asyncio.sleep(0.2)
        aufgabe.cancel()
        with pytest.raises(asyncio.CancelledError):
            await aufgabe
    assert zeilen(bereit) == [("lang", "schreiben", "test", "fehler", "CancelledError")]


async def _entscheiden(pool: AsyncConnectionPool, nr: str, ja: bool = True) -> None:
    async with pool.connection() as conn:
        _, _, summe = await freigabe.zeigen(conn, uuid.UUID(nr))
        await freigabe.entscheiden(conn, uuid.UUID(nr), summe, ja, "mensch")


async def test_loeschen_braucht_genau_ein_ja(pool: AsyncConnectionPool, bereit: Zugang):
    with als("bearbeiten"):
        nr = uuid.UUID((await w.notiz_anlegen(titel="weg"))["id"])
        antrag = (await w.notiz_loeschen_beantragen(notiz=nr))["freigabe"]
        with pytest.raises(ToolError, match="Kein gültiges Ja"):
            await w.notiz_loeschen(notiz=nr, freigabe_nr=uuid.UUID(antrag))
        await _entscheiden(pool, antrag)
        gleichzeitig = await asyncio.gather(
            *(w.notiz_loeschen(notiz=nr, freigabe_nr=uuid.UUID(antrag)) for _ in range(5)), return_exceptions=True
        )
    assert sum(isinstance(e, dict) for e in gleichzeitig) == 1
    assert abfrage(bereit.migration, "SELECT count(*) FROM ausgang WHERE thema = 'notiz.geloescht'") == [(1,)]
    assert abfrage(
        bereit.migration, "SELECT freigabe::text FROM protokoll WHERE werkzeug = 'notiz_loeschen' AND ergebnis = 'ok'"
    ) == [(antrag,)]


@pytest.mark.parametrize("fall", ["nein", "geaendert", "andere_notiz", "abgelaufen"])
async def test_ja_gilt_nur_fuer_die_gezeigte_vorschau(pool: AsyncConnectionPool, bereit: Zugang, fall: str):
    with als("bearbeiten"):
        nr = uuid.UUID((await w.notiz_anlegen(titel="eins"))["id"])
        zweite = uuid.UUID((await w.notiz_anlegen(titel="zwei"))["id"])
        antrag = (await w.notiz_loeschen_beantragen(notiz=nr))["freigabe"]
        await _entscheiden(pool, antrag, ja=fall != "nein")
        with psycopg.connect(bereit.migration) as conn:
            if fall == "geaendert":
                conn.execute("UPDATE notiz SET text = 'doch wichtig' WHERE id = %s", (nr,))
            if fall == "abgelaufen":
                conn.execute("UPDATE freigabe SET gueltig_bis = now() - interval '1 second'")
        with pytest.raises(ToolError, match="Kein gültiges Ja"):
            await w.notiz_loeschen(notiz=zweite if fall == "andere_notiz" else nr, freigabe_nr=uuid.UUID(antrag))
    assert abfrage(bereit.migration, "SELECT count(*) FROM notiz") == [(2,)]


def test_werkzeug_ohne_rolle_oder_aufruf_laesst_sich_nicht_anmelden():
    with pytest.raises(ValueError, match="Rollen"):
        w.dienst.werkzeug("X", "lesen", [])
    with pytest.raises(ValueError, match="unbekannt"):
        w.dienst.werkzeug("X", "lesen", ["chef"])

    async def ohne_aufruf(titel: str) -> None:
        """X"""

    with pytest.raises(TypeError, match="Aufruf"):
        w.dienst.werkzeug("X", "lesen", ["lesen"])(ohne_aufruf)


def test_was_nur_ein_mensch_darf_ist_kein_werkzeug():
    namen = set(w.dienst.werkzeuge)
    assert "notiz_loeschen_beantragen" in namen and not [n for n in namen if "freigeben" in n or "ausnehmen" in n]
    assert w.dienst.module == {"dashboard", "dateien", "korrekturen", "pruefliste", "skills"}


def test_unbekanntes_modul_faellt_auf():
    with pytest.raises(ValueError, match="Unbekannte Module: datein"):
        w.dienst.server({"datein"})


def test_fingerabdruck_haengt_nicht_an_der_reihenfolge():
    assert protokoll.fingerabdruck({"a": 1, "b": 2}) == protokoll.fingerabdruck({"b": 2, "a": 1})
    assert protokoll.fingerabdruck({"a": 1}) != protokoll.fingerabdruck({"a": "1"})


@pytest.mark.parametrize(
    "wert", [None, "", "00-" + "0" * 32 + "-" + "1" * 16 + "-01", "ff-" + "a" * 32 + "-" + "1" * 16 + "-01", "x\n"]
)
def test_ungueltige_spur_wird_ersetzt(wert: str | None):
    assert len(protokoll.spur_aus_kopfzeile(wert)) == 32
    assert protokoll.spur_aus_kopfzeile("00-" + "a" * 32 + "-" + "1" * 16 + "-01") == "a" * 32


def test_ablehnung_ist_kein_toolerror():
    assert not issubclass(Ablehnung, ToolError) and Aufruf.__dataclass_fields__["sql"].repr is False
