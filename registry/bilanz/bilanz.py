"""Eine Kette für alle Quellen, und eine Bilanz, die nach jeder Stufe nachzählt.

Zuerst kommt jedes Ding in den Bestand. Danach hat es in jeder Stufe genau einen Zustand:

    ok        verarbeitet
    bewusst   ausgelassen, mit Grund und Name
    fehler    gescheitert, mit Grund, erneut versuchbar
    offen     der Rest: alles, was noch niemand angefasst hat

`offen` wird nie geschrieben, nur ausgerechnet. Vergisst eine Stufe etwas, steht es deshalb von selbst da, und die Kette hält an.
Eine Stufe, die auf einen Menschen wartet, gibt `WARTET` zurück: Ihre Arbeit bleibt gespeichert, das Ding bleibt offen.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from .protokoll import Ablehnung

log = logging.getLogger("dstack.bilanz")

MIGRATION = """
CREATE TABLE bestand (
    quelle text NOT NULL,
    schluessel text NOT NULL,
    gemeldet_am timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (quelle, schluessel)
);
CREATE TABLE bilanz (
    stufe text NOT NULL,
    quelle text NOT NULL,
    schluessel text NOT NULL,
    zustand text NOT NULL CHECK (zustand IN ('ok', 'bewusst', 'fehler')),
    grund text,
    von text NOT NULL,
    am timestamptz NOT NULL DEFAULT now(),
    versuche int NOT NULL DEFAULT 1,
    PRIMARY KEY (stufe, quelle, schluessel),
    FOREIGN KEY (quelle, schluessel) REFERENCES bestand,
    CHECK (zustand = 'ok' OR length(grund) >= 5)
);
"""


WARTET = "wartet"


class Bewusst(Exception):  # noqa: N818
    """Eine Stufe lässt dieses Ding mit Absicht aus. Der Text ist der Grund und steht in der Bilanz."""


@dataclass(frozen=True)
class Stufe:
    name: str
    frage: str  # was die Bilanz nach dieser Stufe wissen will
    tun: Callable[[AsyncConnection, str, str], Awaitable[str | None]]  # (Verbindung, Quelle, Schlüssel) → None oder WARTET


async def melden(conn: AsyncConnection, quelle: str, schluessel: Iterable[str]) -> int:
    """Nimmt Dinge in den Bestand auf, bevor irgendetwas mit ihnen passiert. Gibt die Zahl der neuen zurück."""
    async with conn.cursor() as cur:
        await cur.executemany(
            "INSERT INTO bestand (quelle, schluessel) VALUES (%s, %s) ON CONFLICT DO NOTHING", [(quelle, s) for s in schluessel]
        )
        return max(cur.rowcount, 0)


async def zaehlen(conn: AsyncConnection, stufen: Sequence[Stufe]) -> list[dict[str, Any]]:
    """Je Stufe und Quelle eine Zeile. Die vier Zustände ergeben zusammen immer den ganzen Bestand."""
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            """SELECT s.stufe, b.quelle, count(*) AS gesamt,
                      count(*) FILTER (WHERE z.zustand = 'ok') AS ok,
                      count(*) FILTER (WHERE z.zustand = 'bewusst') AS bewusst,
                      count(*) FILTER (WHERE z.zustand = 'fehler') AS fehler,
                      count(*) FILTER (WHERE z.zustand IS NULL) AS offen
               FROM unnest(%s::text[]) WITH ORDINALITY AS s(stufe, platz)
               CROSS JOIN bestand b
               LEFT JOIN bilanz z ON z.stufe = s.stufe AND z.quelle = b.quelle AND z.schluessel = b.schluessel
               GROUP BY s.platz, s.stufe, b.quelle ORDER BY s.platz, b.quelle""",
            ([s.name for s in stufen],),
        )
        return await cur.fetchall()


async def eintragen(
    conn: AsyncConnection, stufe: str, quelle: str, schluessel: str, zustand: str, grund: str | None, von: str
) -> None:
    await conn.execute(
        """INSERT INTO bilanz (stufe, quelle, schluessel, zustand, grund, von) VALUES (%s, %s, %s, %s, %s, %s)
           ON CONFLICT (stufe, quelle, schluessel) DO UPDATE SET zustand = excluded.zustand, grund = excluded.grund,
               von = excluded.von, am = now(), versuche = bilanz.versuche + 1""",
        (stufe, quelle, schluessel, zustand, grund, von),
    )


async def ausnehmen(conn: AsyncConnection, stufe: str, quelle: str, schluessel: str, grund: str, von: str) -> None:
    """Ein Mensch entscheidet: Dieses Ding wird nicht verarbeitet. Gilt ab dieser Stufe."""
    if len(grund.strip()) < 5:
        raise Ablehnung("Eine Ausnahme braucht einen Grund.")
    zeile = await (
        await conn.execute("SELECT 1 FROM bestand WHERE quelle = %s AND schluessel = %s", (quelle, schluessel))
    ).fetchone()
    if zeile is None:
        raise Ablehnung("Das steht nicht im Bestand.")
    await eintragen(conn, stufe, quelle, schluessel, "bewusst", grund.strip(), von)


@dataclass(frozen=True)
class Ergebnis:
    haelt_an: str | None  # Name der Stufe, die nicht aufgeht
    fehler: int = 0
    offen: int = 0


async def lauf(pool: AsyncConnectionPool, stufen: Sequence[Stufe], von: str = "kette") -> Ergebnis | None:
    """Alle Stufen der Reihe nach, Fertiges wird übersprungen. None: Es läuft schon jemand.

    Jedes Ding hat seine eigene Transaktion: Arbeit und Eintrag in der Bilanz gelten zusammen oder gar nicht.
    """
    async with pool.connection() as sperre:
        frei = await (await sperre.execute("SELECT pg_try_advisory_lock(hashtext('dstack:kette'))")).fetchone()
        await sperre.commit()
        if not frei or not frei[0]:
            return None
        try:
            for vorige, stufe in zip([None, *stufen], stufen, strict=False):
                await _stufe(pool, stufe, vorige, von)
                async with pool.connection() as conn:
                    zeilen = await zaehlen(conn, [stufe])
                fehler, offen = sum(z["fehler"] for z in zeilen), sum(z["offen"] for z in zeilen)
                if fehler or offen:
                    return Ergebnis(stufe.name, fehler, offen)
            return Ergebnis(None)
        finally:
            await sperre.execute("SELECT pg_advisory_unlock(hashtext('dstack:kette'))")


async def _uebernehmen(conn: AsyncConnection, stufe: Stufe, vorige: Stufe | None) -> None:
    """Was früher bewusst ausgelassen wurde, bleibt es, mit demselben Grund."""
    if vorige:
        await conn.execute(
            """INSERT INTO bilanz (stufe, quelle, schluessel, zustand, grund, von)
               SELECT %s, quelle, schluessel, zustand, grund, von FROM bilanz WHERE stufe = %s AND zustand = 'bewusst'
               ON CONFLICT DO NOTHING""",
            (stufe.name, vorige.name),
        )


async def _stufe(pool: AsyncConnectionPool, stufe: Stufe, vorige: Stufe | None, von: str) -> None:
    versucht: set[tuple[str, str]] = set()
    while True:  # eine Stufe kann neue Dinge melden, etwa Dateien aus einem Archiv: weiter, bis nichts Neues mehr kommt
        async with pool.connection() as conn:
            await _uebernehmen(conn, stufe, vorige)
            zeilen = await (
                await conn.execute(
                    """SELECT quelle, schluessel FROM bestand b
                       WHERE NOT EXISTS (SELECT 1 FROM bilanz z WHERE z.stufe = %s AND z.quelle = b.quelle
                                         AND z.schluessel = b.schluessel AND z.zustand <> 'fehler')
                       ORDER BY quelle, schluessel""",
                    (stufe.name,),
                )
            ).fetchall()
        dinge = [z for z in zeilen if z not in versucht]
        if not dinge:
            return
        for quelle, schluessel in dinge:
            versucht.add((quelle, schluessel))
            await _eines(pool, stufe, quelle, schluessel, von)


async def _eines(pool: AsyncConnectionPool, stufe: Stufe, quelle: str, schluessel: str, von: str) -> None:
    try:
        async with pool.connection() as conn:
            if await stufe.tun(conn, quelle, schluessel) != WARTET:
                await eintragen(conn, stufe.name, quelle, schluessel, "ok", None, von)
        return
    except Bewusst as b:
        zustand, grund = "bewusst", str(b)
    except Ablehnung as f:
        zustand, grund = "fehler", str(f)
    except Exception as f:
        log.exception("Stufe %s gescheitert", stufe.name)
        zustand, grund = "fehler", f"Unerwartet: {type(f).__name__}"
    async with pool.connection() as conn:
        await eintragen(conn, stufe.name, quelle, schluessel, zustand, grund, von)


def gesundheit(stufen: Sequence[Stufe]) -> Callable[[AsyncConnectionPool], Awaitable[dict[str, Any]]]:
    """Für `dienst.pruefungen`: Lücken stehen in `/gesund`, damit sie auch ohne Dashboard auffallen."""

    async def pruefen(pool: AsyncConnectionPool) -> dict[str, Any]:
        async with pool.connection() as conn:
            zeilen = await zaehlen(conn, stufen)
        return {"bilanz_offen": sum(z["offen"] for z in zeilen), "bilanz_fehler": sum(z["fehler"] for z in zeilen)}

    return pruefen
