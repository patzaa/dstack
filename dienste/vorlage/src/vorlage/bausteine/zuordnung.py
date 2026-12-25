"""Jede Datei gehört zu einem Ziel. Eindeutiges ordnen Regeln zu, alles andere entscheidet ein Mensch über die Prüfliste.

Eine Regel nennt mögliche Ziele mit Beleg und Gewicht. Zugeordnet wird nur, wenn ein Ziel genug Gewicht hat und deutlich vor dem
zweiten liegt. Bei jeder Zuordnung steht, welche Regel sie warum getroffen hat. Was ein Mensch entscheidet, ändert keine Regel.

Ein Modell kann dem Menschen dazu einen Vorschlag machen (`vorschlag`). Es bekommt kein Gewicht und ordnet nie selbst zu.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass

from psycopg import AsyncConnection

from .bilanz import WARTET
from .protokoll import Ablehnung, Aufruf
from .pruefliste import fragen

MIGRATION = """
CREATE TABLE zuordnung (
    quelle text NOT NULL,
    schluessel text NOT NULL,
    ziel text NOT NULL,
    regel text NOT NULL,
    beleg text NOT NULL,
    von text NOT NULL,
    durch_mensch boolean NOT NULL,
    am timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (quelle, schluessel),
    FOREIGN KEY (quelle, schluessel) REFERENCES bestand
);
CREATE INDEX zuordnung_ziel ON zuordnung (ziel);
"""

Vorschlag = Callable[[AsyncConnection, str], Awaitable[dict[str, str] | None]]  # (Verbindung, Text) → Eintrag mit "modell"

ART = "zuordnung"
GENUG = 100  # so viel Gewicht braucht ein Ziel mindestens
ABSTAND = 50  # und so viel mehr als das zweite


@dataclass(frozen=True)
class Fund:
    ziel: str
    beleg: str  # was in der Datei dafür spricht


@dataclass(frozen=True)
class Regel:
    name: str
    gewicht: int
    finden: Callable[[AsyncConnection, str, str, str], Awaitable[Iterable[Fund]]]  # (Verbindung, Quelle, Schlüssel, Text)


@dataclass
class _Stand:
    gewicht: int = 0
    regeln: tuple[str, ...] = ()
    belege: tuple[str, ...] = ()


def entscheiden(funde: Iterable[tuple[Regel, Fund]]) -> tuple[str | None, dict[str, _Stand]]:
    """Das eindeutige Ziel oder None, dazu alle Kandidaten. Jede Regel zählt je Ziel nur einmal."""
    staende: dict[str, _Stand] = {}
    for regel, fund in funde:
        s = staende.setdefault(fund.ziel, _Stand())
        if regel.name not in s.regeln:
            s.gewicht += regel.gewicht
            s.regeln += (regel.name,)
            s.belege += (fund.beleg,)
    rang = sorted(staende.items(), key=lambda x: -x[1].gewicht)
    if not rang or rang[0][1].gewicht < GENUG:
        return None, dict(rang)
    zweiter = rang[1][1].gewicht if len(rang) > 1 else 0
    return (rang[0][0] if rang[0][1].gewicht - zweiter >= ABSTAND else None), dict(rang)


async def _eintragen(
    conn: AsyncConnection, quelle: str, schluessel: str, ziel: str, regel: str, beleg: str, von: str, mensch: bool
) -> None:
    await conn.execute(
        """INSERT INTO zuordnung (quelle, schluessel, ziel, regel, beleg, von, durch_mensch) VALUES (%s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (quelle, schluessel) DO UPDATE SET ziel = excluded.ziel, regel = excluded.regel, beleg = excluded.beleg,
               von = excluded.von, durch_mensch = excluded.durch_mensch, am = now()
           WHERE excluded.durch_mensch OR NOT zuordnung.durch_mensch""",
        (quelle, schluessel, ziel, regel, beleg[:500], von, mensch),
    )


async def _vorschlag(conn: AsyncConnection, fall: str, text: str, vorschlag: Vorschlag) -> list[dict[str, str]]:
    """Fragt das Modell je Fall nur einmal. Ein offener Fall behält seinen Vorschlag."""
    zeile = await (await conn.execute("SELECT vorschlaege FROM fall WHERE art = %s AND schluessel = %s", (ART, fall))).fetchone()
    if zeile is not None:
        return [v for v in zeile[0] if v.get("modell")]
    neu = await vorschlag(conn, text)
    return [neu] if neu else []


async def zuordnen(
    conn: AsyncConnection, quelle: str, schluessel: str, regeln: Sequence[Regel], vorschlag: Vorschlag | None = None
) -> str | None:
    """Stufe der Kette: zuordnen oder fragen."""
    if await (
        await conn.execute("SELECT 1 FROM zuordnung WHERE quelle = %s AND schluessel = %s AND durch_mensch", (quelle, schluessel))
    ).fetchone():
        return None
    zeile = await (
        await conn.execute("SELECT text FROM datei WHERE quelle = %s AND schluessel = %s", (quelle, schluessel))
    ).fetchone()
    if zeile is None:
        raise Ablehnung("Diese Datei ist noch nicht gelesen.")
    funde = [(regel, fund) for regel in regeln for fund in await regel.finden(conn, quelle, schluessel, zeile[0])]
    ziel, staende = entscheiden(funde)
    if ziel is not None:
        s = staende[ziel]
        await _eintragen(conn, quelle, schluessel, ziel, " + ".join(s.regeln), " | ".join(s.belege), "regel", False)
        return None
    vorschlaege = [
        {"antwort": z, "titel": z, "beleg": " | ".join(s.belege)[:500], "gewicht": str(s.gewicht)}
        for z, s in list(staende.items())[:10]
    ]
    fall = json.dumps([quelle, schluessel], ensure_ascii=False)
    if vorschlag is not None:
        vorschlaege += await _vorschlag(conn, fall, zeile[0], vorschlag)
    frage = "Mehrere Ziele kommen infrage." if len(staende) > 1 else "Kein Ziel ist sicher genug."
    await fragen(conn, ART, fall, frage, vorschlaege)
    return WARTET


def folge(gibt_es: Callable[[AsyncConnection, str], Awaitable[bool]]) -> Callable[[Aufruf, str, str], Awaitable[None]]:
    """Für `pruefliste.anmelden`: trägt die Antwort als Zuordnung ein, wenn es das Ziel gibt."""

    async def tun(a: Aufruf, schluessel: str, antwort: str) -> None:
        if not await gibt_es(a.sql, antwort):
            raise Ablehnung(f"Das Ziel „{antwort}“ gibt es nicht.")
        quelle, datei = json.loads(schluessel)
        await _eintragen(a.sql, quelle, datei, antwort, "Mensch", "über die Prüfliste entschieden", a.person.kennung, True)

    return tun
