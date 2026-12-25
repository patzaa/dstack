"""Befehle des Dienstes. Aufgerufen werden sie meist über `scripts/dstack`.

    vorlage rollen                                   Schema und Rollen anlegen (Verwalter der Datenbank, einmalig)
    vorlage migrieren                                Tabellen auf Stand bringen
    vorlage start                                    Dienst starten
    vorlage module                                   abschaltbare Module nennen
    vorlage ca                                       öffentliches Zertifikat für die Erweiterung ausgeben
    vorlage kette                                    alle Quellen einlesen; Exit 1, solange die Bilanz nicht aufgeht
    vorlage bilanz                                   Stand je Stufe zeigen
    vorlage ausnehmen <stufe> <quelle> <schlüssel> <kennung> "<Grund>"
    vorlage freigabe <nr> <kennung>                  Vorschau zeigen und am Terminal entscheiden

Umgebung: DSTACK_INSTANZ = Pfad der instanz.toml. Alles Weitere steht dort.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import sys
import uuid
from pathlib import Path

import psycopg
import uvicorn
from psycopg_pool import AsyncConnectionPool

from .bausteine import auslesen, bilanz, db, ereignisse, freigabe, modelle, tls
from .bausteine import instanz as instanzen
from .bausteine.anmeldung import Anmeldung, Verzeichnis
from .bausteine.instanz import Instanz
from .bausteine.protokoll import Ablehnung
from .werkzeuge import MIGRATIONEN, NAME, ROLLEN, dienst, kette

NEUSTART_S = 30 * 24 * 3600  # das Zertifikat entsteht beim Start: einmal im Monat sauber beenden, der Dauerbetrieb startet neu


def app_bauen(i: Instanz) -> Anmeldung:
    return Anmeldung(dienst.app(i.hosts, i.module, i.einsetzen), i.hosts, Verzeichnis(i.personen, ROLLEN), i.aufrufe_je_minute)


async def _pool(i: Instanz) -> AsyncConnectionPool:
    return await db.oeffnen(i.dsn(f"laufzeit_{NAME}"), MIGRATIONEN)


def _server(i: Instanz, app: Anmeldung) -> list[uvicorn.Server]:
    """Lokal ohne, im Netz nur mit Verschlüsselung. Die Datenbankverbindung gehört beiden, deshalb startet sie `_start`."""
    fest = {"lifespan": "off", "timeout_graceful_shutdown": 20, "proxy_headers": False, "access_log": False}
    host, _, port = i.lokal.rpartition(":")
    aus = [uvicorn.Server(uvicorn.Config(app, host=host, port=int(port), **fest))]
    if i.lan:
        host, _, port = i.lan.rpartition(":")
        kette, schluessel = tls.server_material(i.kuerzel, i.geheimnis("tls"), host, i.hostnamen)
        dateien = {"ssl_certfile": tls.als_pipe(kette), "ssl_keyfile": tls.als_pipe(schluessel)}
        aus.append(uvicorn.Server(uvicorn.Config(app, host=host, port=int(port), **fest, **dateien)))
    return aus


async def _start(i: Instanz) -> None:
    app = app_bauen(i)
    server = _server(i, app)
    pool = await _pool(i)
    dienst.verbinden(pool)
    nebenbei = []
    if i.ereignis_ziel:
        nebenbei.append(asyncio.create_task(ereignisse.schleife(pool, i.ereignis_ziel, i.geheimnis("ereignisse"))))

    async def neustart() -> None:
        await asyncio.sleep(NEUSTART_S)
        for s in server:
            s.should_exit = True

    async def bedienen(einer: uvicorn.Server) -> None:
        try:
            await einer.serve()
        finally:  # endet einer, enden alle: ein halber Dienst fiele niemandem auf
            for s in server:
                s.should_exit = True

    if i.lan:
        nebenbei.append(asyncio.create_task(neustart()))
    try:
        async with app.app.router.lifespan_context(app.app):
            await asyncio.gather(*map(bedienen, server))
    finally:
        for aufgabe in nebenbei:
            aufgabe.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await aufgabe
        await pool.close()


async def _freigeben(i: Instanz, nr: uuid.UUID, kennung: str) -> None:
    if not sys.stdin.isatty():
        sys.exit("Eine Freigabe braucht einen Menschen am Terminal.")
    async with await psycopg.AsyncConnection.connect(i.dsn(f"laufzeit_{NAME}")) as conn:
        werkzeug, vorschau, summe = await freigabe.zeigen(conn, nr)
        await conn.commit()  # während der Mensch liest, bleibt keine Transaktion offen
        print(f"{werkzeug}\n{json.dumps(vorschau, ensure_ascii=False, indent=2)}\n")
        antwort = await asyncio.to_thread(input, "Freigeben? (ja/nein) ")
        if antwort.strip().lower() not in ("ja", "nein"):
            sys.exit("Nichts entschieden.")
        await freigabe.entscheiden(conn, nr, summe, antwort.strip().lower() == "ja", kennung)
    print("Gespeichert.")


async def _stand(pool: AsyncConnectionPool, stufen: tuple[bilanz.Stufe, ...]) -> None:
    async with pool.connection() as conn:
        for z in await bilanz.zaehlen(conn, stufen):
            zahlen = "  ".join(f"{k} {z[k]}" for k in ("ok", "bewusst", "fehler", "offen"))
            print(f"{z['stufe']:12} {z['quelle']:16} {zahlen}")
        for grund, stufe, anzahl in await (
            await conn.execute(
                """SELECT grund, stufe, count(*) FROM bilanz WHERE zustand = 'fehler'
                   GROUP BY grund, stufe ORDER BY 3 DESC LIMIT 20"""
            )
        ).fetchall():
            print(f"  {stufe}: {anzahl} × {grund}")


def _modell(i: Instanz, aufgabe: str) -> modelle.Modell | None:
    if aufgabe not in i.modelle:
        return None
    modell = modelle.Modell(i.modelle[aufgabe], i.modell_adresse, i.modell_kontext)
    modell.pruefen()
    return modell


async def _einlesen(i: Instanz) -> int:
    quellen = dict(i.quellen)
    if not quellen:
        sys.exit("[quellen] ist leer: Name und Ordner in instanz.toml eintragen")
    schrift = _modell(i, "texterkennung")
    stufen = kette(quellen, modelle.Texterkennung(schrift) if schrift else None, _modell(i, "vorschlaege"))
    pool = await _pool(i)
    try:
        async with pool.connection() as conn:
            for quelle, neu in (await auslesen.bestand_aufnehmen(conn, quellen)).items():
                print(f"{quelle}: {neu} neue Dateien")
        ergebnis = await bilanz.lauf(pool, stufen)
        if ergebnis is None:
            print("Es läuft schon ein Einlesen.")
            return 1
        await _stand(pool, stufen)
        if ergebnis.haelt_an:
            print(f"Hält an bei „{ergebnis.haelt_an}“: {ergebnis.fehler} gescheitert, {ergebnis.offen} offen.")
            return 1
        print("Alles erledigt.")
        return 0
    finally:
        await pool.close()


async def _mit_pool(i: Instanz, was: str, *angaben: str) -> None:
    pool = await _pool(i)
    try:
        if was == "bilanz":
            await _stand(pool, kette(dict(i.quellen)))
        else:
            stufe, quelle, schluessel, kennung, grund = angaben
            if stufe not in {s.name for s in kette({})}:
                sys.exit(f"Stufen: {', '.join(s.name for s in kette({}))}")
            async with pool.connection() as conn:
                await bilanz.ausnehmen(conn, stufe, quelle, schluessel, grund, kennung)
            print("Eingetragen.")
    finally:
        await pool.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    if sys.argv[1:] == ["module"]:
        print("\n".join(sorted(dienst.module)))
        return
    try:
        i = instanzen.laden(Path(os.environ.get("DSTACK_INSTANZ") or "DSTACK_INSTANZ"))
        match sys.argv[1:]:
            case ["rollen"]:
                db.rollen_anlegen(i.dsn(), NAME)
                print(f"Schema {db.schema(NAME)} und Rollen bereit")
            case ["migrieren"]:
                print(f"{db.migrieren(i.dsn(f'migrate_{NAME}'), NAME, MIGRATIONEN)} neue Schritte")
            case ["start"]:
                asyncio.run(_start(i))
            case ["ca"]:
                print(tls.stelle_pem(i.kuerzel, i.geheimnis("tls")), end="")
            case ["kette"]:
                sys.exit(asyncio.run(_einlesen(i)))
            case ["bilanz"]:
                asyncio.run(_mit_pool(i, "bilanz"))
            case ["ausnehmen", stufe, quelle, schluessel, kennung, grund]:
                asyncio.run(_mit_pool(i, "ausnehmen", stufe, quelle, schluessel, kennung, grund))
            case ["freigabe", nr, kennung]:
                asyncio.run(_freigeben(i, uuid.UUID(nr), kennung))
            case _:
                sys.exit(__doc__)
    except (instanzen.InstanzFehler, db.DatenbankFehler, Ablehnung) as fehler:
        sys.exit(str(fehler))


if __name__ == "__main__":
    main()
