"""Ereignisse an andere Dienste: in derselben Transaktion ablegen wie die Änderung, danach signiert zustellen.

Zustellung mindestens einmal. Der Empfänger erkennt Wiederholungen an `x-dstack-id` und prüft mit `pruefen(...)`.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import time
import uuid
from typing import Any

import httpx
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

log = logging.getLogger("dstack.ereignisse")

MIGRATION = """
CREATE TABLE ausgang (
    id uuid PRIMARY KEY,
    thema text NOT NULL,
    inhalt text NOT NULL,
    am timestamptz NOT NULL DEFAULT now(),
    versuche int NOT NULL DEFAULT 0,
    naechster_versuch timestamptz NOT NULL DEFAULT now(),
    zugestellt_am timestamptz,
    letzter_fehler text
);
CREATE INDEX ausgang_offen ON ausgang (naechster_versuch) WHERE zugestellt_am IS NULL;
"""

VERSUCHE_MAX = 10
ALTER_MAX_S = 300


async def melden(conn: AsyncConnection, thema: str, daten: dict[str, Any]) -> uuid.UUID:
    """Mit `a.sql` aufrufen: ohne die Änderung gibt es kein Ereignis und umgekehrt. Nur Kennungen, keine Personendaten."""
    nr = uuid.uuid4()
    inhalt = json.dumps({"id": str(nr), "thema": thema, "daten": daten}, ensure_ascii=False, default=str)
    await conn.execute("INSERT INTO ausgang (id, thema, inhalt) VALUES (%s, %s, %s)", (nr, thema, inhalt))
    return nr


def unterschreiben(schluessel: str, zeit: str, inhalt: str) -> str:
    return "sha256=" + hmac.new(schluessel.encode(), f"{zeit}.{inhalt}".encode(), hashlib.sha256).hexdigest()


def pruefen(schluessel: str, zeit: str, inhalt: str, unterschrift: str) -> bool:
    """Für Empfänger: richtige Unterschrift und nicht älter als fünf Minuten."""
    if not zeit.isascii() or not zeit.isdigit() or abs(time.time() - int(zeit)) > ALTER_MAX_S:
        return False
    return hmac.compare_digest(unterschreiben(schluessel, zeit, inhalt).encode(), unterschrift.encode())


async def zustellen(pool: AsyncConnectionPool, http: httpx.AsyncClient, ziel: str, schluessel: str) -> bool:
    """Ein fälliges Ereignis zustellen. False, wenn keines fällig ist. Mehrere Prozesse stören sich nicht."""
    async with pool.connection() as conn:
        zeile = await (
            await conn.execute(
                """UPDATE ausgang SET versuche = versuche + 1,
                          naechster_versuch = now() + interval '30 seconds' * power(2, least(versuche, 7))
                   WHERE id = (SELECT id FROM ausgang WHERE zugestellt_am IS NULL AND versuche < %s AND naechster_versuch <= now()
                               ORDER BY naechster_versuch LIMIT 1 FOR UPDATE SKIP LOCKED)
                   RETURNING id, thema, inhalt""",
                (VERSUCHE_MAX,),
            )
        ).fetchone()
    if zeile is None:
        return False
    nr, thema, inhalt = zeile
    zeit = str(int(time.time()))
    kopf = {
        "content-type": "application/json",
        "x-dstack-id": str(nr),
        "x-dstack-thema": thema,
        "x-dstack-zeit": zeit,
        "x-dstack-unterschrift": unterschreiben(schluessel, zeit, inhalt),
    }
    fehler = None
    try:
        antwort = await http.post(ziel, content=inhalt.encode(), headers=kopf, timeout=5)
        if not antwort.is_success:
            fehler = f"HTTP {antwort.status_code}"
    except httpx.HTTPError as f:
        fehler = type(f).__name__
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE ausgang SET zugestellt_am = CASE WHEN %s::text IS NULL THEN now() END, letzter_fehler = %s WHERE id = %s",
            (fehler, fehler, nr),
        )
    if fehler:
        log.warning("Ereignis %s nicht zugestellt: %s", nr, fehler)
    return True


async def gesundheit(pool: AsyncConnectionPool) -> dict[str, Any]:
    """Aufgegebene Ereignisse stehen in `/gesund`, damit sie niemandem still verloren gehen."""
    async with pool.connection() as conn:
        zeile = await (
            await conn.execute("SELECT count(*) FROM ausgang WHERE zugestellt_am IS NULL AND versuche >= %s", (VERSUCHE_MAX,))
        ).fetchone()
    return {"ereignisse_aufgegeben": zeile[0] if zeile else 0}


async def schleife(pool: AsyncConnectionPool, ziel: str, schluessel: str, pause_s: float = 5) -> None:
    async with httpx.AsyncClient() as http:
        while True:
            try:
                while await zustellen(pool, http, ziel, schluessel):
                    pass
            except Exception:
                log.exception("Zustellung gescheitert")
            await asyncio.sleep(pause_s)
