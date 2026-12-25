from __future__ import annotations

import itertools
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import psycopg
import pytest
from psycopg_pool import AsyncConnectionPool

from vorlage.bausteine import db, instanz
from vorlage.bausteine.protokoll import Person, aktuelle_person
from vorlage.werkzeuge import MIGRATIONEN, NAME, dienst
from wegwerf_postgres import postgres

_nummer = itertools.count(1)


@dataclass(frozen=True)
class Zugang:
    verwalter: str
    migration: str
    laufzeit: str


@pytest.fixture(scope="session")
def cluster() -> Iterator[str]:
    with postgres() as ordner:
        yield ordner


@pytest.fixture
def leer(cluster: str) -> Iterator[Zugang]:
    """Eine frische Datenbank mit Rollen, noch ohne Tabellen."""
    name = f"t{next(_nummer)}"
    wartung = f"host={cluster} user=verwalter dbname=postgres"
    with psycopg.connect(wartung, autocommit=True) as conn:
        conn.execute(f"CREATE DATABASE {name}")  # noqa: S608
    basis = f"host={cluster} dbname={name}"
    zugang = Zugang(f"{basis} user=verwalter", f"{basis} user=migrate_{NAME}", f"{basis} user=laufzeit_{NAME}")
    db.rollen_anlegen(zugang.verwalter, NAME)
    yield zugang
    with psycopg.connect(wartung, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture
def bereit(leer: Zugang) -> Zugang:
    db.migrieren(leer.migration, NAME, MIGRATIONEN)
    return leer


@pytest.fixture
async def pool(bereit: Zugang) -> AsyncIterator[AsyncConnectionPool]:
    pool = await db.oeffnen(bereit.laufzeit, MIGRATIONEN)
    dienst.verbinden(pool)
    yield pool
    await pool.close()


@contextmanager
def als(rolle: str, kennung: str = "test", ist_agent: bool = False) -> Iterator[None]:
    marke = aktuelle_person.set(Person(kennung, rolle, ist_agent))
    try:
        yield
    finally:
        aktuelle_person.reset(marke)


def abfrage(dsn: str, text: str, *werte: object) -> list[tuple]:
    with psycopg.connect(dsn) as conn:
        return conn.execute(text, werte).fetchall()


def einstellungen(ordner: Path, **abschnitte: dict) -> instanz.Instanz:
    """Eine Instanz, deren Betriebsordner im Testordner liegt."""
    grund = {"instanz": {"kuerzel": "probe", "name": "Probe"}, "ordner": {"betrieb": str(ordner)}}
    grund["module"] = dict.fromkeys(dienst.module, True)
    return instanz.aus_daten(grund | abschnitte, ordner / "instanz.toml")
