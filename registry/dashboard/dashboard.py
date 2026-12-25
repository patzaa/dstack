"""Übersicht im Browser: Bilanz, Prüfliste und Aufrufe, vom Server fertig gebaut und ohne JavaScript.

Die Seite zeigt nur Zahlen und feste Wörter, nie Inhalte oder Fehlertexte. So darf sie jede angemeldete Person sehen.
Offene Seiten laden sich selbst neu.
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Sequence
from html import escape
from typing import Any

from psycopg.rows import dict_row
from starlette.requests import Request
from starlette.responses import HTMLResponse, Response

from .bilanz import Stufe, zaehlen
from .dienst import Dienst
from .protokoll import Ablehnung, Aufruf, aufruf
from .pruefliste import offene

PFAD = "/dashboard"
ZUSTAENDE = (("ok", "erledigt"), ("bewusst", "bewusst ausgelassen"), ("fehler", "gescheitert"), ("offen", "offen"))
STIL = """
:root{--grund:#fafbfc;--karte:#fff;--linie:#e4e4e7;--schrift:#18181b;--leise:#63636b;--ok:#2f9e5b;--bewusst:#a1a1aa;--fehler:#d64545;--offen:#e0a423}
@media(prefers-color-scheme:dark){:root{--grund:#131316;--karte:#1c1c20;--linie:#33333a;--schrift:#f4f4f5;--leise:#a9a9b2}}
*{box-sizing:border-box}body{margin:0;background:var(--grund);color:var(--schrift);
font:16px/1.5 Urbanist,Inter,system-ui,sans-serif}
main{max-width:960px;margin:0 auto;padding:32px 16px}h1{font-size:28px;margin:0 0 4px}h2{font-size:18px;margin:0 0 12px}
p{margin:0;color:var(--leise)}section{background:var(--karte);border:1px solid var(--linie);border-radius:12px;
padding:20px;margin-top:20px}
table{width:100%;border-collapse:collapse}th,td{padding:8px 12px 8px 0;text-align:left;border-top:1px solid var(--linie)}
thead th{border-top:0;color:var(--leise);font-weight:500;font-size:14px}.z{text-align:right;font-variant-numeric:tabular-nums}
svg{display:block;width:100%;height:10px;border-radius:5px}.breit{overflow-x:auto}
.ok{fill:var(--ok)}.bewusst{fill:var(--bewusst)}.fehler{fill:var(--fehler)}.offen{fill:var(--offen)}
"""
_STIL_SUMME = base64.b64encode(hashlib.sha256(STIL.encode()).digest()).decode()
REGEL = f"default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; style-src 'sha256-{_STIL_SUMME}'"
KOPF = {
    "content-security-policy": REGEL,
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "cache-control": "no-store",
}


def _balken(zeile: dict[str, Any]) -> str:
    teile, x, text = "", 0.0, ", ".join(f"{zeile[z]} {wort}" for z, wort in ZUSTAENDE)
    for zustand, _ in ZUSTAENDE:
        breite = 100 * zeile[zustand] / zeile["gesamt"]
        teile += f'<rect class="{zustand}" x="{x:.2f}" width="{breite:.2f}" height="10"/>' if breite else ""
        x += breite
    return f'<svg viewBox="0 0 100 10" preserveAspectRatio="none" role="img" aria-label="{text}">{teile}</svg>'


def _tabelle(kopf: Sequence[str], zeilen: Sequence[Sequence[str]]) -> str:
    """Zellen sind fertiges HTML. Zahlen stehen rechts."""

    def zelle(wert: str, art: str = "td") -> str:
        return f"<{art}{' class="z"' if wert.isdigit() else ''}>{wert}</{art}>"

    oben = "".join(
        f'<th scope="col"{' class="z"' if zeilen and zeilen[0][i].isdigit() else ""}>{k}</th>' for i, k in enumerate(kopf)
    )
    unten = "".join("<tr>" + "".join(map(zelle, z)) + "</tr>" for z in zeilen)
    return f'<div class="breit"><table><thead><tr>{oben}</tr></thead><tbody>{unten}</tbody></table></div>'


def anmelden(dienst: Dienst, stufen: Sequence[Stufe] = (), modul: str = "dashboard", neu_laden_s: int = 30) -> None:
    @dienst.werkzeug("Dashboard öffnen", "lesen", dienst.rollen, modul=modul)
    async def dashboard_oeffnen(a: Aufruf) -> dict[str, str]:
        """Öffnet die Übersicht im Browser dieser Person."""
        return {"pfad": PFAD}

    @dienst.seite(PFAD, modul=modul)
    async def uebersicht(_: Request) -> Response:
        try:
            async with aufruf(dienst.pool, dienst.name, "dashboard", "lesen", dienst.rollen, {}) as a:
                bilanz = await zaehlen(a.sql, stufen) if stufen else []
                faelle = await offene(a.sql)
                async with a.sql.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        """SELECT werkzeug, count(*) AS aufrufe, count(DISTINCT kennung) AS personen,
                                  count(*) FILTER (WHERE ergebnis = 'abgelehnt') AS abgelehnt,
                                  count(*) FILTER (WHERE ergebnis = 'fehler') AS fehler
                           FROM protokoll WHERE am > now() - interval '24 hours'
                           GROUP BY werkzeug ORDER BY aufrufe DESC, werkzeug"""
                    )
                    aufrufe = await cur.fetchall()
        except Ablehnung as fehler:
            return HTMLResponse(escape(str(fehler)), status_code=403, headers=KOPF)
        fragen = {s.name: s.frage for s in stufen}
        teile = []
        if stufen:
            zeilen = [
                [
                    f"<b>{escape(z['stufe'])}</b><p>{escape(fragen[z['stufe']])}</p>",
                    escape(z["quelle"]),
                    _balken(z),
                    *(str(z[zustand]) for zustand, _ in ZUSTAENDE),
                ]
                for z in bilanz
            ]
            kopf = ["Stufe", "Quelle", "Anteil", *(wort for _, wort in ZUSTAENDE)]
            teile.append(("Bilanz", _tabelle(kopf, zeilen) if zeilen else "<p>Noch nichts im Bestand.</p>"))
        zeilen = [[escape(art), str(anzahl)] for art, anzahl in faelle.items()]
        teile.append(("Prüfliste", _tabelle(["Art", "offen"], zeilen) if zeilen else "<p>Nichts offen.</p>"))
        zeilen = [[escape(z["werkzeug"]), *(str(z[k]) for k in ("aufrufe", "personen", "abgelehnt", "fehler"))] for z in aufrufe]
        kopf = ["Werkzeug", "Aufrufe", "Personen", "abgelehnt", "gescheitert"]
        teile.append(("Letzte 24 Stunden", _tabelle(kopf, zeilen) if zeilen else "<p>Noch kein Aufruf.</p>"))
        inhalt = "".join(f"<section><h2>{titel}</h2>{html}</section>" for titel, html in teile)
        titel = escape(dienst.einsetzen(dienst.titel))
        return HTMLResponse(
            '<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            f'<meta http-equiv="refresh" content="{neu_laden_s}"><title>{titel}</title><style>{STIL}</style></head><body><main>'
            f"<h1>{titel}</h1><p>Nur Zahlen, keine Inhalte. Lädt sich alle {neu_laden_s} Sekunden neu.</p>"
            f"{inhalt}</main></body></html>",
            headers=KOPF,
        )
