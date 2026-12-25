"""Ändern nur mit Begründung, altem und neuem Wert. Jede Änderung lässt sich einzeln zurücknehmen.

Der Dienst legt fest, welche Felder überhaupt änderbar sind. Wer ändert, nennt den Wert, den er zuletzt gesehen hat: Steht dort
inzwischen etwas anderes, passiert nichts. Eine Rücknahme ist ein neuer Eintrag, gelöscht wird im Journal nie.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from typing import Any

from psycopg import sql
from psycopg.rows import dict_row

from .protokoll import Ablehnung, Aufruf

MIGRATION = """
CREATE TABLE journal (
    nr bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    am timestamptz NOT NULL DEFAULT now(),
    tabelle text NOT NULL,
    zeile text NOT NULL,
    feld text NOT NULL,
    alt jsonb NOT NULL,
    neu jsonb NOT NULL,
    grund text NOT NULL CHECK (length(grund) >= 5),
    kennung text NOT NULL,
    ist_agent boolean NOT NULL,
    hebt_auf bigint UNIQUE REFERENCES journal
);
CREATE INDEX journal_zeile ON journal (tabelle, zeile, nr DESC);
"""


class Journal:
    def __init__(self, felder: Mapping[str, Collection[str]]):
        """Tabelle → änderbare Felder. Jede Tabelle hat den Schlüssel `id`."""
        self.felder = {tabelle: frozenset(namen) for tabelle, namen in felder.items()}

    async def _setzen(
        self, a: Aufruf, tabelle: str, zeile: str, feld: str, neu: Any, bisher: Any, grund: str, hebt_auf: int | None = None
    ) -> int:
        if feld not in self.felder.get(tabelle, ()):
            raise Ablehnung(f"{tabelle}.{feld} ist nicht änderbar.")
        if len(grund.strip()) < 5:
            raise Ablehnung("Eine Änderung braucht eine Begründung.")
        t, f = sql.Identifier(tabelle), sql.Identifier(feld)
        gefunden = await (
            await a.sql.execute(
                sql.SQL("SELECT coalesce(to_jsonb({f}), 'null') FROM {t} WHERE id::text = %s FOR UPDATE").format(f=f, t=t),
                (zeile,),
            )
        ).fetchone()
        if gefunden is None:
            raise Ablehnung("Diese Zeile gibt es nicht.")
        if gefunden[0] != bisher:
            raise Ablehnung("Der Wert hat sich inzwischen geändert. Neu lesen und noch einmal entscheiden.")
        if neu == bisher:
            raise Ablehnung("Das steht dort schon.")
        a.ziel = f"{tabelle}/{zeile}"
        # Postgres wandelt den Wert selbst in den Typ der Spalte und lehnt Unpassendes ab
        wert = sql.SQL("(jsonb_populate_record(NULL::{t}, jsonb_build_object(%s::text, %s::jsonb))).{f}").format(t=t, f=f)
        await a.sql.execute(
            sql.SQL("UPDATE {t} SET {f} = {wert} WHERE id::text = %s").format(t=t, f=f, wert=wert), (feld, json.dumps(neu), zeile)
        )
        zeile_neu = await (
            await a.sql.execute(
                """INSERT INTO journal (tabelle, zeile, feld, alt, neu, grund, kennung, ist_agent, hebt_auf)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING nr""",
                (
                    tabelle,
                    zeile,
                    feld,
                    json.dumps(bisher),
                    json.dumps(neu),
                    grund.strip(),
                    a.person.kennung,
                    a.person.ist_agent,
                    hebt_auf,
                ),
            )
        ).fetchone()
        return zeile_neu[0]  # type: ignore[index]

    async def aendern(self, a: Aufruf, tabelle: str, zeile: str, feld: str, neu: Any, bisher: Any, grund: str) -> int:
        """Gibt die Nummer im Journal zurück."""
        return await self._setzen(a, tabelle, zeile, feld, neu, bisher, grund)

    async def zuruecknehmen(self, a: Aufruf, nr: int, grund: str) -> int:
        """Stellt den alten Wert wieder her, wenn seither niemand etwas anderes eingetragen hat."""
        eintrag = await (
            await a.sql.execute(
                """SELECT tabelle, zeile, feld, alt, neu, EXISTS (SELECT 1 FROM journal r WHERE r.hebt_auf = j.nr)
                   FROM journal j WHERE nr = %s""",
                (nr,),
            )
        ).fetchone()
        if eintrag is None:
            raise Ablehnung("Diesen Eintrag gibt es nicht.")
        tabelle, zeile, feld, alt, neu, schon = eintrag
        if schon:
            raise Ablehnung("Diese Änderung ist schon zurückgenommen.")
        return await self._setzen(a, tabelle, zeile, feld, alt, neu, grund, hebt_auf=nr)

    async def verlauf(self, a: Aufruf, tabelle: str, zeile: str) -> list[dict[str, Any]]:
        async with a.sql.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT nr, am::text, feld, alt, neu, grund, kennung, ist_agent, hebt_auf
                   FROM journal WHERE tabelle = %s AND zeile = %s ORDER BY nr DESC""",
                (tabelle, zeile),
            )
            return await cur.fetchall()
