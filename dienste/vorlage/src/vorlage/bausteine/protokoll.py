"""Jeder Werkzeugaufruf ist ein `Aufruf`: erst Rolle prüfen, dann arbeiten, und immer eine Protokollzeile.

- Schreiben: Änderung und Protokollzeile in DERSELBEN Transaktion. Entweder beides oder nichts.
- Lesen: nur lesende Transaktion; die Antwort geht erst hinaus, wenn die Protokollzeile steht.
- Abgelehnt oder gescheitert: eigene Zeile mit Grund. Auch ein verweigerter Aufruf ist sichtbar.

Im Protokoll stehen Kennung, Ziel und ein Fingerabdruck der Argumente, nie die Argumente selbst.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Collection
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal

import anyio
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

log = logging.getLogger("dstack.protokoll")

MIGRATION = """
CREATE TABLE protokoll (
    id uuid PRIMARY KEY,
    am timestamptz NOT NULL DEFAULT now(),
    spur text NOT NULL,
    dienst text NOT NULL,
    werkzeug text NOT NULL,
    art text NOT NULL CHECK (art IN ('lesen', 'schreiben')),
    kennung text NOT NULL,
    rolle text NOT NULL,
    ist_agent boolean NOT NULL,
    ziel text,
    argumente_sha256 text NOT NULL,
    freigabe uuid,
    ergebnis text NOT NULL CHECK (ergebnis IN ('ok', 'abgelehnt', 'fehler')),
    grund text,
    dauer_ms int NOT NULL
);
CREATE INDEX protokoll_am ON protokoll (am DESC);
CREATE INDEX protokoll_ziel ON protokoll (ziel, am DESC) WHERE ziel IS NOT NULL;
"""

Art = Literal["lesen", "schreiben"]


@dataclass(frozen=True)
class Person:
    """Wer ruft auf. `ist_agent` unterscheidet einen selbständigen Agenten von einem Menschen mit KI-Programm."""

    kennung: str
    rolle: str
    ist_agent: bool = False


class Ablehnung(Exception):
    """Der Aufruf ist fachlich oder nach Rechten nicht erlaubt. Der Text geht an den Aufrufer."""


aktuelle_person: ContextVar[Person | None] = ContextVar("dstack_person", default=None)
aktuelle_spur: ContextVar[str | None] = ContextVar("dstack_spur", default=None)

_TRACEPARENT = re.compile(r"^(?!ff)[0-9a-f]{2}-(?!0{32})([0-9a-f]{32})-(?!0{16})[0-9a-f]{16}-[0-9a-f]{2}$")


def spur_aus_kopfzeile(wert: str | None) -> str:
    """Spur-ID aus `traceparent`, sonst eine neue. Dient nur dem Zusammenführen, nie der Berechtigung."""
    treffer = _TRACEPARENT.match((wert or "").strip().lower())
    return treffer.group(1) if treffer else uuid.uuid4().hex


def fingerabdruck(wert: Any) -> str:
    """Gleicher Inhalt ergibt den gleichen Wert, unabhängig von der Reihenfolge der Felder."""
    text = json.dumps(wert, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode()).hexdigest()


@dataclass
class Aufruf:
    dienst: str
    werkzeug: str
    art: Art
    person: Person
    argumente_sha256: str
    spur: str
    sql: AsyncConnection = field(repr=False)
    ziel: str | None = None
    freigabe: uuid.UUID | None = None


async def _zeile(conn: AsyncConnection, a: Aufruf, ergebnis: str, grund: str | None, beginn: float) -> None:
    await conn.execute(
        """INSERT INTO protokoll (id, spur, dienst, werkzeug, art, kennung, rolle, ist_agent, ziel, argumente_sha256,
                                  freigabe, ergebnis, grund, dauer_ms)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            uuid.uuid4(),
            a.spur,
            a.dienst,
            a.werkzeug,
            a.art,
            a.person.kennung,
            a.person.rolle,
            a.person.ist_agent,
            a.ziel,
            a.argumente_sha256,
            a.freigabe,
            ergebnis,
            grund,
            int((time.monotonic() - beginn) * 1000),
        ),
    )


@asynccontextmanager
async def aufruf(
    pool: AsyncConnectionPool, dienst: str, werkzeug: str, art: Art, rollen: Collection[str], argumente: Any
) -> AsyncIterator[Aufruf]:
    person = aktuelle_person.get()
    if person is None:
        raise Ablehnung("Nicht angemeldet.")
    beginn = time.monotonic()
    async with pool.connection() as conn:
        a = Aufruf(dienst, werkzeug, art, person, fingerabdruck(argumente), aktuelle_spur.get() or uuid.uuid4().hex, conn)
        try:
            if person.rolle not in rollen:
                raise Ablehnung(f"Die Rolle „{person.rolle}“ darf {werkzeug} nicht aufrufen.")
            if art == "lesen":
                await conn.execute("SET TRANSACTION READ ONLY")
            yield a
            # Ein Abbruch mitten im COMMIT ließe offen, ob gespeichert wurde: Protokoll und Abschluss laufen zu Ende
            with anyio.CancelScope(shield=True):
                if art == "lesen":
                    await conn.rollback()
                await _zeile(conn, a, "ok", None, beginn)
                await conn.commit()
        except BaseException as fehler:
            abgelehnt = isinstance(fehler, Ablehnung)
            with anyio.CancelScope(shield=True):
                try:
                    await conn.rollback()
                    # Bei Fehlern nur die Art: Meldungen der Datenbank enthalten oft Werte aus den Zeilen
                    grund = str(fehler)[:300] if abgelehnt else type(fehler).__name__
                    await _zeile(conn, a, "abgelehnt" if abgelehnt else "fehler", grund, beginn)
                    await conn.commit()
                except Exception:
                    log.exception("Protokollzeile für %s ließ sich nicht schreiben", werkzeug)
            raise
