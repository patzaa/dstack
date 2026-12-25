"""PostgreSQL: ein Schema und zwei Rollen je Dienst, Migrationen mit Prüfsumme, Start nur mit eingeschränkter Rolle.

migrate_<dienst>   besitzt das Schema und ändert Tabellen (nur beim Ausrollen)
laufzeit_<dienst>  liest und schreibt Zeilen, ändert nie Tabellen und nie das Protokoll
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence

import psycopg
from psycopg import sql
from psycopg_pool import AsyncConnectionPool

NAME = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
# Tabellen, in die der laufende Dienst nur anhängen darf
NUR_ANHAENGEN = ("protokoll", "journal", "skill_fassung")


class DatenbankFehler(RuntimeError):
    pass


def schema(dienst: str) -> str:
    if not NAME.match(dienst):
        raise ValueError(f"Ungültiger Dienstname: {dienst!r}")
    return f"app_{dienst}"


def rollen_anlegen(admin_dsn: str, dienst: str) -> None:
    """Einmalig je Dienst, als Verwalter der Datenbank. Beliebig oft wiederholbar. Setzt keine Passwörter."""
    s = sql.Identifier(schema(dienst))
    eigner, laufzeit = f"migrate_{dienst}", f"laufzeit_{dienst}"
    with psycopg.connect(admin_dsn) as conn:
        datenbank = sql.Identifier(conn.info.dbname)
        for rolle in (eigner, laufzeit):
            if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (rolle,)).fetchone():
                conn.execute(sql.SQL("CREATE ROLE {} LOGIN").format(sql.Identifier(rolle)))
            conn.execute(
                sql.SQL("ALTER ROLE {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT").format(sql.Identifier(rolle))
            )
            conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(datenbank, sql.Identifier(rolle)))
            conn.execute(sql.SQL("ALTER ROLE {} IN DATABASE {} SET search_path = {}").format(sql.Identifier(rolle), datenbank, s))
        conn.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(s))
        conn.execute(sql.SQL("ALTER SCHEMA {} OWNER TO {}").format(s, sql.Identifier(eigner)))
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(s, sql.Identifier(laufzeit)))
        conn.execute(sql.SQL("ALTER ROLE {} CONNECTION LIMIT 20").format(sql.Identifier(laufzeit)))
        # Grenzen an der Rolle statt im Programm: sie gelten auch für vergessene Abfragen und fremde Clients
        for name, wert in (
            ("statement_timeout", "15s"),
            ("lock_timeout", "4s"),
            ("idle_in_transaction_session_timeout", "30s"),
        ):
            conn.execute(
                sql.SQL("ALTER ROLE {} SET {} = {}").format(sql.Identifier(laufzeit), sql.Identifier(name), sql.Literal(wert))
            )
        conn.execute(sql.SQL("ALTER ROLE {} SET lock_timeout = '5s'").format(sql.Identifier(eigner)))


def _summe(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def migrieren(dsn: str, dienst: str, migrationen: Sequence[str]) -> int:
    """Alle fehlenden Schritte in EINER Transaktion, danach die Rechte der Laufzeit-Rolle. Gibt die Zahl neuer Schritte zurück.

    Rechte entstehen zusammen mit der Tabelle: es gibt keinen Augenblick, in dem der Dienst sein Protokoll ändern könnte.
    """
    s, laufzeit = sql.Identifier(schema(dienst)), sql.Identifier(f"laufzeit_{dienst}")
    with psycopg.connect(dsn) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"migration:{dienst}",))
        conn.execute(
            """CREATE TABLE IF NOT EXISTS _migration (
                nr int PRIMARY KEY, sha256 text NOT NULL, am timestamptz NOT NULL DEFAULT now())"""
        )
        vorhanden = dict(conn.execute("SELECT nr, sha256 FROM _migration ORDER BY nr").fetchall())
        if len(vorhanden) > len(migrationen):
            raise DatenbankFehler("Die Datenbank ist neuer als dieses Programm.")
        neu = 0
        for nr, text in enumerate(migrationen, start=1):
            if nr in vorhanden:
                if vorhanden[nr] != _summe(text):
                    raise DatenbankFehler(f"Migration {nr} wurde nachträglich geändert. Neuen Schritt anhängen statt ändern.")
                continue
            conn.execute(text)  # type: ignore[arg-type]
            conn.execute("INSERT INTO _migration (nr, sha256) VALUES (%s, %s)", (nr, _summe(text)))
            neu += 1
        conn.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {} TO {}").format(s, laufzeit))
        conn.execute(sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {} TO {}").format(s, laufzeit))
        conn.execute(sql.SQL("REVOKE INSERT, UPDATE, DELETE ON _migration FROM {}").format(laufzeit))
        for tabelle in NUR_ANHAENGEN:
            if conn.execute("SELECT to_regclass(%s)", (tabelle,)).fetchone()[0]:  # type: ignore[index]
                conn.execute(sql.SQL("REVOKE UPDATE, DELETE ON {} FROM {}").format(sql.Identifier(tabelle), laufzeit))
        return neu


async def oeffnen(dsn: str, migrationen: Sequence[str], groesse: int = 8) -> AsyncConnectionPool:
    """Verbindet als Laufzeit-Rolle. Startet nicht mit zu vielen Rechten und nicht mit falschem Datenbankstand."""
    pool = AsyncConnectionPool(dsn, min_size=1, max_size=groesse, open=False, timeout=5)
    await pool.open(wait=True, timeout=15)
    try:
        async with pool.connection() as conn:
            zeile = await (
                await conn.execute(
                    """SELECT current_schema() IS NOT NULL,
                              r.rolsuper OR r.rolbypassrls OR has_schema_privilege(current_schema(), 'CREATE'),
                              to_regclass('_migration') IS NOT NULL
                       FROM pg_roles r WHERE r.rolname = current_user"""
                )
            ).fetchone()
            hat_schema, zu_viel, hat_stand = zeile or (False, False, False)
            if not hat_schema:
                raise DatenbankFehler("Kein Schema erreichbar. Zuerst `rollen` ausführen.")
            if zu_viel:
                raise DatenbankFehler("Diese Rolle darf Tabellen ändern. Der Dienst startet nur mit laufzeit_<dienst>.")
            if not hat_stand:
                raise DatenbankFehler("Noch keine Migration. Zuerst `migrieren` ausführen.")
            stand = await (await conn.execute("SELECT nr, sha256 FROM _migration ORDER BY nr")).fetchall()
            if stand != [(nr, _summe(text)) for nr, text in enumerate(migrationen, start=1)]:
                raise DatenbankFehler("Datenbankstand passt nicht zu diesem Programm. Zuerst `migrieren` ausführen.")
    except BaseException:
        await pool.close()
        raise
    return pool
