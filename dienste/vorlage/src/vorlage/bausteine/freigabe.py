"""Ein Ja je Aktion, gebunden an genau die gezeigte Vorschau.

1. Das Werkzeug beantragt: Vorschau und ihr Fingerabdruck werden gespeichert.
2. Ein Mensch sieht die Vorschau an einer ANDEREN Tür und entscheidet (`entscheiden`).
3. Das Werkzeug löst ein. Hat sich der Inhalt geändert, ist das Ja verfallen, benutzt oder abgelehnt, passiert nichts.

`entscheiden` nie als Werkzeug anmelden: Sonst könnte ein Agent mit dem Token eines Menschen sich selbst freigeben.
"""

from __future__ import annotations

import uuid
from typing import Any

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from .protokoll import Ablehnung, Aufruf, fingerabdruck

MIGRATION = """
CREATE TABLE freigabe (
    id uuid PRIMARY KEY,
    werkzeug text NOT NULL,
    vorschau jsonb NOT NULL,
    vorschau_sha256 text NOT NULL,
    beantragt_von text NOT NULL,
    beantragt_am timestamptz NOT NULL DEFAULT now(),
    gueltig_bis timestamptz NOT NULL,
    entscheidung text CHECK (entscheidung IN ('ja', 'nein')),
    entschieden_von text,
    entschieden_am timestamptz,
    eingeloest_am timestamptz,
    CHECK ((entscheidung IS NULL) = (entschieden_von IS NULL)),
    CHECK (eingeloest_am IS NULL OR entscheidung = 'ja')
);
"""


async def beantragen(a: Aufruf, werkzeug: str, vorschau: dict[str, Any], stunden: int = 24) -> uuid.UUID:
    nr = uuid.uuid4()
    await a.sql.execute(
        """INSERT INTO freigabe (id, werkzeug, vorschau, vorschau_sha256, beantragt_von, gueltig_bis)
           VALUES (%s, %s, %s, %s, %s, now() + make_interval(hours => %s))""",
        (nr, werkzeug, Jsonb(vorschau), fingerabdruck(vorschau), a.person.kennung, stunden),
    )
    a.freigabe = nr
    return nr


async def zeigen(conn: AsyncConnection, nr: uuid.UUID) -> tuple[str, dict[str, Any], str]:
    """Werkzeug, Vorschau und Fingerabdruck einer offenen Freigabe."""
    zeile = await (
        await conn.execute(
            """SELECT werkzeug, vorschau, vorschau_sha256 FROM freigabe
               WHERE id = %s AND entscheidung IS NULL AND gueltig_bis > now()""",
            (nr,),
        )
    ).fetchone()
    if zeile is None:
        raise Ablehnung("Keine offene Freigabe mit dieser Nummer.")
    return zeile


async def entscheiden(conn: AsyncConnection, nr: uuid.UUID, vorschau_sha256: str, ja: bool, kennung: str) -> None:
    """Der Fingerabdruck stammt aus der Vorschau, die der Mensch gesehen hat."""
    cur = await conn.execute(
        """UPDATE freigabe SET entscheidung = %s, entschieden_von = %s, entschieden_am = now()
           WHERE id = %s AND vorschau_sha256 = %s AND entscheidung IS NULL AND gueltig_bis > now()""",
        ("ja" if ja else "nein", kennung, nr, vorschau_sha256),
    )
    if cur.rowcount != 1:
        raise Ablehnung("Freigabe ist abgelaufen, schon entschieden oder gehört zu einer anderen Vorschau.")


async def einloesen(a: Aufruf, nr: uuid.UUID, werkzeug: str, vorschau: dict[str, Any]) -> None:
    """In derselben Transaktion wie die Aktion: scheitert die Aktion, bleibt das Ja gültig. Zweimal geht es nie."""
    a.freigabe = nr
    cur = await a.sql.execute(
        """UPDATE freigabe SET eingeloest_am = now()
           WHERE id = %s AND werkzeug = %s AND vorschau_sha256 = %s AND entscheidung = 'ja'
             AND eingeloest_am IS NULL AND gueltig_bis > now()""",
        (nr, werkzeug, fingerabdruck(vorschau)),
    )
    if cur.rowcount != 1:
        raise Ablehnung("Kein gültiges Ja für genau diesen Inhalt. Neu beantragen.")
