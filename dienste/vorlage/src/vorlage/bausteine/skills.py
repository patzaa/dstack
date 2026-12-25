"""Skills zentral verteilen: vorschlagen, freigeben, veröffentlichen. Alle laden dieselbe Fassung aus dem Dienst.

Ein Skill steuert, was ein Agent bei allen tut. Deshalb darf jede berechtigte Person vorschlagen, gültig wird ein Text aber erst
durch das Ja eines Menschen (Baustein `freigabe`). Alte Fassungen bleiben erhalten.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Collection
from typing import Annotated

from psycopg import AsyncConnection
from pydantic import Field

from . import freigabe
from .dienst import Dienst, Texte
from .protokoll import Ablehnung, Aufruf

MIGRATION = """
CREATE TABLE skill_fassung (
    name text NOT NULL,
    fassung int NOT NULL,
    beschreibung text NOT NULL,
    text text NOT NULL,
    veroeffentlicht_von text NOT NULL,
    freigabe uuid NOT NULL UNIQUE,
    am timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (name, fassung)
);
"""

NAME = re.compile(r"[a-z][a-z0-9-]{1,40}")
WERKZEUG = "skill_veroeffentlichen"


async def geltende(conn: AsyncConnection) -> Texte:
    """Je Name die neueste Fassung."""
    zeilen = await (
        await conn.execute("SELECT DISTINCT ON (name) name, beschreibung, text FROM skill_fassung ORDER BY name, fassung DESC")
    ).fetchall()
    return {name: (beschreibung, text) for name, beschreibung, text in zeilen}


async def _naechste(a: Aufruf, name: str) -> int:
    zeile = await (
        await a.sql.execute("SELECT coalesce(max(fassung), 0) + 1 FROM skill_fassung WHERE name = %s", (name,))
    ).fetchone()
    return zeile[0]  # type: ignore[index]


def anmelden(dienst: Dienst, rollen: Collection[str], modul: str = "skills") -> None:
    dienst.skill_quellen.append(geltende)

    @dienst.werkzeug("Skill vorschlagen", "schreiben", rollen, modul=modul)
    async def skill_vorschlagen(
        a: Aufruf,
        name: str,
        beschreibung: Annotated[str, Field(min_length=10, max_length=300)],
        text: Annotated[str, Field(min_length=20, max_length=50_000)],
    ) -> dict[str, str | int]:
        """Schlägt einen neuen oder besseren Skill vor. Ein Mensch entscheidet; danach `skill_veroeffentlichen` aufrufen."""
        if not NAME.fullmatch(name):
            raise Ablehnung("Name: kleine Buchstaben, Ziffern und Bindestriche.")
        a.ziel = name
        fassung = await _naechste(a, name)
        vorschau = {"name": name, "fassung": fassung, "beschreibung": beschreibung, "text": text}
        return {"freigabe": str(await freigabe.beantragen(a, WERKZEUG, vorschau, stunden=24 * 14)), "fassung": fassung}

    @dienst.werkzeug("Skill veröffentlichen", "schreiben", rollen, modul=modul)
    async def skill_veroeffentlichen(a: Aufruf, freigabe_nr: uuid.UUID) -> dict[str, str | int]:
        """Macht einen freigegebenen Vorschlag für alle gültig. Braucht die Nummer aus `skill_vorschlagen`."""
        zeile = await (
            await a.sql.execute("SELECT vorschau FROM freigabe WHERE id = %s AND werkzeug = %s", (freigabe_nr, WERKZEUG))
        ).fetchone()
        if zeile is None:
            raise Ablehnung("Diesen Vorschlag gibt es nicht.")
        v = zeile[0]
        a.ziel = v["name"]
        await freigabe.einloesen(a, freigabe_nr, WERKZEUG, v)
        await a.sql.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"skill:{v['name']}",))
        if await _naechste(a, v["name"]) != v["fassung"]:
            raise Ablehnung("Inzwischen gilt eine neuere Fassung. Den Vorschlag darauf aufbauen und neu einreichen.")
        await a.sql.execute(
            """INSERT INTO skill_fassung (name, fassung, beschreibung, text, veroeffentlicht_von, freigabe)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (v["name"], v["fassung"], v["beschreibung"], v["text"], a.person.kennung, freigabe_nr),
        )
        return {"name": v["name"], "fassung": v["fassung"]}
