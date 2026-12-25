"""Was ein Programm nicht sicher entscheiden kann, entscheidet ein Mensch. Einmal, mit Namen, und die Antwort gilt.

Ein Fall ist eine Frage mit Vorschlägen und Belegen. Für jede Art von Fall legt der Dienst fest, was mit der Antwort geschieht.
Das passiert in derselben Transaktion wie die Entscheidung.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .dienst import Dienst
from .protokoll import Ablehnung, Aufruf

MIGRATION = """
CREATE TABLE fall (
    nr bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    art text NOT NULL,
    schluessel text NOT NULL,
    frage text NOT NULL,
    vorschlaege jsonb NOT NULL DEFAULT '[]',
    am timestamptz NOT NULL DEFAULT now(),
    antwort text,
    bemerkung text,
    entschieden_von text,
    entschieden_am timestamptz,
    UNIQUE (art, schluessel),
    CHECK ((antwort IS NULL) = (entschieden_von IS NULL))
);
CREATE INDEX fall_offen ON fall (art, nr) WHERE antwort IS NULL;
"""

Folge = Callable[[Aufruf, str, str], Awaitable[None]]  # (Aufruf, Schlüssel, Antwort); lehnt Unpassendes ab


async def fragen(conn: AsyncConnection, art: str, schluessel: str, frage: str, vorschlaege: list[dict[str, str]]) -> None:
    """Legt einen Fall an oder frischt die Vorschläge eines offenen auf. Eine Entscheidung bleibt unberührt.

    Vorschlag: {"antwort": …, "titel": …, "beleg": …}
    """
    await conn.execute(
        """INSERT INTO fall (art, schluessel, frage, vorschlaege) VALUES (%s, %s, %s, %s)
           ON CONFLICT (art, schluessel) DO UPDATE SET frage = excluded.frage, vorschlaege = excluded.vorschlaege
           WHERE fall.antwort IS NULL""",
        (art, schluessel, frage, Jsonb(vorschlaege)),
    )


async def offene(conn: AsyncConnection) -> dict[str, int]:
    return dict(
        await (await conn.execute("SELECT art, count(*) FROM fall WHERE antwort IS NULL GROUP BY art ORDER BY art")).fetchall()
    )


def anmelden(dienst: Dienst, folgen: dict[str, Folge], rollen: Collection[str], modul: str = "pruefliste") -> None:
    @dienst.werkzeug("Prüfliste", "lesen", dienst.rollen, modul=modul)
    async def pruefliste(a: Aufruf, art: str | None = None, anzahl: int = 20) -> dict[str, Any]:
        """Zeigt offene Fälle mit Frage, Vorschlägen und Belegen, dazu die Zahl der offenen je Art."""
        async with a.sql.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT nr, art, schluessel, frage, vorschlaege FROM fall
                   WHERE antwort IS NULL AND (%s::text IS NULL OR art = %s) ORDER BY nr LIMIT %s""",
                (art, art, min(max(anzahl, 1), 100)),
            )
            return {"offen": await offene(a.sql), "faelle": await cur.fetchall()}

    @dienst.werkzeug("Fall entscheiden", "schreiben", rollen, modul=modul)
    async def fall_entscheiden(a: Aufruf, nr: int, antwort: str, bemerkung: str = "") -> dict[str, Any]:
        """Trägt die Entscheidung der angemeldeten Person ein. Nur auf ihren ausdrücklichen Wunsch aufrufen."""
        if a.person.ist_agent:
            raise Ablehnung("Fälle der Prüfliste entscheidet ein Mensch.")
        fall = await (await a.sql.execute("SELECT art, schluessel, antwort FROM fall WHERE nr = %s FOR UPDATE", (nr,))).fetchone()
        if fall is None:
            raise Ablehnung("Diesen Fall gibt es nicht.")
        art, schluessel, schon = fall
        if schon is not None:
            raise Ablehnung("Dieser Fall ist schon entschieden.")
        if art not in folgen:
            raise Ablehnung(f"Für Fälle der Art {art} ist keine Folge festgelegt.")
        a.ziel = f"fall/{nr}"
        await folgen[art](a, schluessel, antwort)
        await a.sql.execute(
            "UPDATE fall SET antwort = %s, bemerkung = %s, entschieden_von = %s, entschieden_am = now() WHERE nr = %s",
            (antwort, bemerkung or None, a.person.kennung, nr),
        )
        return {"nr": nr, "antwort": antwort, "offen": await offene(a.sql)}
