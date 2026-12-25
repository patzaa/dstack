from __future__ import annotations

import asyncio
import uuid

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from psycopg_pool import AsyncConnectionPool

from conftest import Zugang, abfrage, als
from vorlage import werkzeuge as w
from vorlage.bausteine.journal import Journal
from vorlage.bausteine.protokoll import Ablehnung, aufruf


async def anlegen(titel: str = "alt") -> uuid.UUID:
    return uuid.UUID((await w.notiz_anlegen(titel=titel))["id"])


async def test_aendern_und_zuruecknehmen(pool: AsyncConnectionPool, bereit: Zugang):
    with als("bearbeiten", "anna"):
        nr = await anlegen()
        eins = (await w.notiz_aendern(notiz=nr, feld="titel", neu="neu", bisher="alt", grund="Tippfehler"))["journal"]
        zwei = (await w.aenderung_zuruecknehmen(journal_nr=eins, grund="war doch richtig"))["journal"]
        verlauf = await w.notiz_verlauf(notiz=nr)
        with pytest.raises(ToolError, match="schon zurückgenommen"):
            await w.aenderung_zuruecknehmen(journal_nr=eins, grund="noch einmal")
    assert abfrage(bereit.migration, "SELECT titel FROM notiz") == [("alt",)]
    assert [(z["nr"], z["alt"], z["neu"], z["hebt_auf"], z["kennung"]) for z in verlauf] == [
        (zwei, "neu", "alt", eins, "anna"),
        (eins, "alt", "neu", None, "anna"),
    ]


async def test_nur_wer_den_aktuellen_wert_kennt_darf_aendern(pool: AsyncConnectionPool, bereit: Zugang):
    with als("bearbeiten"):
        nr = await anlegen()
        gleichzeitig = await asyncio.gather(
            *(w.notiz_aendern(notiz=nr, feld="titel", neu=f"n{i}", bisher="alt", grund="gleichzeitig") for i in range(5)),
            return_exceptions=True,
        )
        assert sum(isinstance(e, dict) for e in gleichzeitig) == 1
        eintrag = next(e for e in gleichzeitig if isinstance(e, dict))["journal"]
        jetzt = (await w.notizen())[0]["titel"]
        await w.notiz_aendern(notiz=nr, feld="titel", neu="später", bisher=jetzt, grund="danach geändert")
        with pytest.raises(ToolError, match="inzwischen geändert"):
            await w.aenderung_zuruecknehmen(journal_nr=eintrag, grund="zu spät dran")
    assert abfrage(bereit.migration, "SELECT count(*) FROM journal") == [(2,)]


@pytest.mark.parametrize(
    ("tabelle", "feld", "neu", "grund", "meldung"),
    [
        ("notiz", "angelegt_von", "x", "ein Grund", "nicht änderbar"),
        ("protokoll", "kennung", "x", "ein Grund", "nicht änderbar"),
        ("notiz", "titel", "neu", "  x ", "Begründung"),
        ("notiz", "titel", "alt", "ein Grund", "steht dort schon"),
    ],
)
async def test_abgelehnt(pool: AsyncConnectionPool, bereit: Zugang, tabelle: str, feld: str, neu: str, grund: str, meldung: str):
    journal = Journal({"notiz": ("titel",)})
    with als("bearbeiten"):
        nr = await anlegen()
        with pytest.raises(Ablehnung, match=meldung):
            async with aufruf(pool, "vorlage", "probe", "schreiben", ["bearbeiten"], {}) as a:
                await journal.aendern(a, tabelle, str(nr), feld, neu, "alt", grund)
    assert abfrage(bereit.migration, "SELECT count(*) FROM journal") == [(0,)]
