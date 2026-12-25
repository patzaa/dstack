"""Die Freigabe für sich, ohne eine Aktion, die eine zweite Ausführung schon von selbst verhindert."""

from __future__ import annotations

import uuid

import pytest
from psycopg_pool import AsyncConnectionPool

from conftest import als
from vorlage.bausteine import freigabe
from vorlage.bausteine.protokoll import Ablehnung, aufruf

VORSCHAU = {"empfaenger": "A", "cent": 100}


async def beantragen(pool: AsyncConnectionPool) -> uuid.UUID:
    async with aufruf(pool, "vorlage", "probe", "schreiben", ["bearbeiten"], {}) as a:
        return await freigabe.beantragen(a, "ueberweisen", VORSCHAU)


async def entscheiden(pool: AsyncConnectionPool, nr: uuid.UUID, ja: bool = True, summe: str | None = None) -> None:
    async with pool.connection() as conn:
        await freigabe.entscheiden(conn, nr, summe or freigabe.fingerabdruck(VORSCHAU), ja, "mensch")


async def einloesen(pool: AsyncConnectionPool, nr: uuid.UUID, werkzeug: str = "ueberweisen", scheitern: bool = False) -> None:
    async with aufruf(pool, "vorlage", "probe", "schreiben", ["bearbeiten"], {}) as a:
        await freigabe.einloesen(a, nr, werkzeug, VORSCHAU)
        if scheitern:
            raise RuntimeError


async def test_ein_ja_gilt_genau_einmal(pool: AsyncConnectionPool):
    with als("bearbeiten"):
        nr = await beantragen(pool)
        await entscheiden(pool, nr)
        await einloesen(pool, nr)
        with pytest.raises(Ablehnung):
            await einloesen(pool, nr)


async def test_scheitert_die_aktion_bleibt_das_ja_gueltig(pool: AsyncConnectionPool):
    with als("bearbeiten"):
        nr = await beantragen(pool)
        await entscheiden(pool, nr)
        with pytest.raises(RuntimeError):
            await einloesen(pool, nr, scheitern=True)
        await einloesen(pool, nr)


async def test_ja_gilt_nur_fuer_das_beantragte_werkzeug(pool: AsyncConnectionPool):
    with als("bearbeiten"):
        nr = await beantragen(pool)
        await entscheiden(pool, nr)
        with pytest.raises(Ablehnung):
            await einloesen(pool, nr, werkzeug="loeschen")


async def test_entschieden_wird_nur_die_gesehene_vorschau(pool: AsyncConnectionPool):
    with als("bearbeiten"):
        nr = await beantragen(pool)
        with pytest.raises(Ablehnung):
            await entscheiden(pool, nr, summe=freigabe.fingerabdruck(VORSCHAU | {"cent": 999}))
        with pytest.raises(Ablehnung):
            await einloesen(pool, nr)


@pytest.mark.parametrize("zuerst", [True, False])
async def test_eine_entscheidung_laesst_sich_nicht_umkehren(pool: AsyncConnectionPool, zuerst: bool):
    with als("bearbeiten"):
        nr = await beantragen(pool)
        await entscheiden(pool, nr, ja=zuerst)
        with pytest.raises(Ablehnung):
            await entscheiden(pool, nr, ja=not zuerst)
