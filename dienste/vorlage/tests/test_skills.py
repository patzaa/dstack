from __future__ import annotations

import uuid

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from psycopg_pool import AsyncConnectionPool

from conftest import als
from vorlage import werkzeuge as w
from vorlage.bausteine import freigabe

TEXT = "Immer zuerst lesen, dann schreiben."


async def vorschlagen(text: str = TEXT, name: str = "ablauf") -> uuid.UUID:
    antwort = await w.dienst.werkzeuge["skill_vorschlagen"].funktion(name=name, beschreibung="So geht der Ablauf.", text=text)
    return uuid.UUID(antwort["freigabe"])


async def veroeffentlichen(nr: uuid.UUID) -> dict:
    return await w.dienst.werkzeuge["skill_veroeffentlichen"].funktion(freigabe_nr=nr)


async def ja(pool: AsyncConnectionPool, nr: uuid.UUID) -> None:
    async with pool.connection() as conn:
        await freigabe.entscheiden(conn, nr, (await freigabe.zeigen(conn, nr))[2], True, "mensch")


async def laden(name: str) -> str:
    return await w.dienst.werkzeuge["skill_laden"].funktion(name=name)


async def test_erst_nach_dem_ja_eines_menschen_fuer_alle(pool: AsyncConnectionPool):
    with als("bearbeiten"):
        nr = await vorschlagen()
        with pytest.raises(ToolError, match="Kein gültiges Ja"):
            await veroeffentlichen(nr)
        with pytest.raises(ToolError, match="Keine Arbeitsanweisung"):
            await laden("ablauf")
        await ja(pool, nr)
        assert await veroeffentlichen(nr) == {"name": "ablauf", "fassung": 1}
    with als("lesen"):
        assert await laden("ablauf") == TEXT
        assert set(await w.dienst.werkzeuge["skills"].funktion()) == {"ablauf", "nutzung"}


async def test_neue_fassung_ersetzt_auch_die_mitgelieferte(pool: AsyncConnectionPool):
    with als("bearbeiten"):
        nr = await vorschlagen("Eigene Fassung für diese Instanz.", "nutzung")
        await ja(pool, nr)
        await veroeffentlichen(nr)
        assert await laden("nutzung") == "Eigene Fassung für diese Instanz."


async def test_ueberholter_vorschlag_ueberschreibt_nichts(pool: AsyncConnectionPool):
    with als("bearbeiten"):
        erster, zweiter = await vorschlagen(), await vorschlagen(TEXT + " Und prüfen.")
        for nr in (erster, zweiter):
            await ja(pool, nr)
        await veroeffentlichen(zweiter)
        with pytest.raises(ToolError, match="neuere Fassung"):
            await veroeffentlichen(erster)
        assert "Und prüfen" in await laden("ablauf")
