from __future__ import annotations

import psycopg
import pytest

from conftest import Zugang, abfrage
from vorlage.bausteine import db
from vorlage.werkzeuge import MIGRATIONEN, NAME


def test_migrieren_ist_wiederholbar(leer: Zugang):
    assert db.migrieren(leer.migration, NAME, MIGRATIONEN) == len(MIGRATIONEN)
    assert db.migrieren(leer.migration, NAME, MIGRATIONEN) == 0
    assert db.migrieren(leer.migration, NAME, [*MIGRATIONEN, "ALTER TABLE notiz ADD COLUMN neu text"]) == 1


def test_geaenderte_migration_faellt_auf(bereit: Zugang):
    with pytest.raises(db.DatenbankFehler, match="Migration 1 wurde"):
        db.migrieren(bereit.migration, NAME, ["SELECT 1", *MIGRATIONEN[1:]])


def test_gescheiterte_migration_hinterlaesst_nichts(bereit: Zugang):
    with pytest.raises(psycopg.errors.SyntaxError):
        db.migrieren(bereit.migration, NAME, [*MIGRATIONEN, "CREATE TABLE halb (n int)", "KAPUTT"])
    assert abfrage(bereit.migration, "SELECT to_regclass('halb')") == [(None,)]
    assert abfrage(bereit.migration, "SELECT count(*) FROM _migration") == [(len(MIGRATIONEN),)]


@pytest.mark.parametrize(
    "befehl",
    [
        "UPDATE protokoll SET kennung = 'x'",
        "DELETE FROM protokoll",
        "TRUNCATE protokoll",
        "DELETE FROM _migration",
        "INSERT INTO _migration (nr, sha256) VALUES (99, 'x')",
        "CREATE TABLE fremd (n int)",
        "DROP TABLE notiz",
        "SET ROLE migrate_vorlage",
    ],
)
def test_laufzeit_rolle_darf_das_nie(bereit: Zugang, befehl: str):
    """Gilt sofort nach der ersten Migration, nicht erst nach einem zweiten Einrichten."""
    with psycopg.connect(bereit.laufzeit) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(befehl)


def test_grenzen_haengen_an_der_rolle(bereit: Zugang):
    assert abfrage(bereit.laufzeit, "SELECT current_setting('statement_timeout'), current_setting('lock_timeout')") == [
        ("15s", "4s")
    ]


async def test_start_nur_mit_eingeschraenkter_rolle_und_richtigem_stand(leer: Zugang):
    with pytest.raises(db.DatenbankFehler, match="Noch keine Migration"):
        await db.oeffnen(leer.laufzeit, MIGRATIONEN)
    db.migrieren(leer.migration, NAME, MIGRATIONEN)
    with pytest.raises(db.DatenbankFehler, match="darf Tabellen ändern"):
        await db.oeffnen(leer.migration, MIGRATIONEN)
    with pytest.raises(db.DatenbankFehler, match="passt nicht"):
        await db.oeffnen(leer.laufzeit, [*MIGRATIONEN, "SELECT 1"])
    await (await db.oeffnen(leer.laufzeit, MIGRATIONEN)).close()
