from __future__ import annotations

import time

import httpx
import pytest
from psycopg_pool import AsyncConnectionPool

from conftest import Zugang, abfrage, als
from vorlage import werkzeuge as w
from vorlage.bausteine import ereignisse


def test_unterschrift_gilt_nur_kurz_und_nur_fuer_diesen_inhalt():
    zeit = str(int(time.time()))
    gut = ereignisse.unterschreiben("s", zeit, "inhalt")
    assert ereignisse.pruefen("s", zeit, "inhalt", gut)
    assert not ereignisse.pruefen("s", zeit, "anderer", gut)
    assert not ereignisse.pruefen("t", zeit, "inhalt", gut)
    alt = str(int(time.time()) - 301)
    assert not ereignisse.pruefen("s", alt, "inhalt", ereignisse.unterschreiben("s", alt, "inhalt"))
    assert not ereignisse.pruefen("s", "gestern", "inhalt", gut)
    assert not ereignisse.pruefen("s", zeit, "inhalt", "ü")


async def test_zustellung_wiederholt_und_gibt_sichtbar_auf(pool: AsyncConnectionPool, bereit: Zugang):
    with als("bearbeiten"):
        await w.notiz_anlegen(titel="T")
    status, empfangen = 500, []

    def empfaenger(anfrage: httpx.Request) -> httpx.Response:
        empfangen.append(anfrage)
        return httpx.Response(status)

    async with httpx.AsyncClient(transport=httpx.MockTransport(empfaenger)) as http:
        assert await ereignisse.zustellen(pool, http, "http://ziel/", "s")
        assert not await ereignisse.zustellen(pool, http, "http://ziel/", "s"), "erst nach der Wartezeit erneut"
        abfrage(bereit.migration, "UPDATE ausgang SET naechster_versuch = now() RETURNING 1")
        status = 204
        assert await ereignisse.zustellen(pool, http, "http://ziel/", "s")
        assert not await ereignisse.zustellen(pool, http, "http://ziel/", "s")
        eins, zwei = empfangen
        assert eins.headers["x-dstack-id"] == zwei.headers["x-dstack-id"], "der Empfänger erkennt die Wiederholung"
        assert ereignisse.pruefen(
            "s", zwei.headers["x-dstack-zeit"], zwei.content.decode(), zwei.headers["x-dstack-unterschrift"]
        )

        abfrage(bereit.migration, "UPDATE ausgang SET zugestellt_am = NULL, versuche = 10, naechster_versuch = now() RETURNING 1")
        assert not await ereignisse.zustellen(pool, http, "http://ziel/", "s")
    assert await ereignisse.gesundheit(pool) == {"ereignisse_aufgegeben": 1}


@pytest.mark.parametrize("fehler", [httpx.ConnectError("x"), httpx.ReadTimeout("x")])
async def test_netzfehler_geht_nicht_verloren(pool: AsyncConnectionPool, bereit: Zugang, fehler: httpx.HTTPError):
    with als("bearbeiten"):
        await w.notiz_anlegen(titel="T")

    def kaputt(_: httpx.Request) -> httpx.Response:
        raise fehler

    async with httpx.AsyncClient(transport=httpx.MockTransport(kaputt)) as http:
        assert await ereignisse.zustellen(pool, http, "http://ziel/", "s")
    assert abfrage(bereit.migration, "SELECT zugestellt_am, letzter_fehler FROM ausgang") == [(None, type(fehler).__name__)]
