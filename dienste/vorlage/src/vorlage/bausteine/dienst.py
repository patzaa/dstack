"""Ein Dienst: Werkzeuge, Seiten, Skills und Gesundheitsprüfung hinter einer Anmeldung.

Werkzeuge entstehen NUR über `@dienst.werkzeug(...)`. Der Dekorator öffnet den `Aufruf` (Rolle, Transaktion, Protokoll) und
reicht ihn als erstes Argument hinein. Ein Werkzeug ohne Rollenprüfung oder Protokoll lässt sich so nicht anmelden.

Jedes Werkzeug und jede Seite gehört zu genau einem Modul. `server(module=…)` baut den MCP-Server nur mit den eingeschalteten:
Was aus ist, gibt es nicht. Das Modul `grund` ist immer an.
"""

from __future__ import annotations

import functools
import inspect
import logging
import re
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from .protokoll import Ablehnung, Art, Aufruf, aufruf

log = logging.getLogger("dstack.dienst")

GRUND = "grund"
Texte = dict[str, tuple[str, str]]  # Name → (Beschreibung, Text)
Pruefung = Callable[[AsyncConnectionPool], Awaitable[dict[str, Any]]]
SkillQuelle = Callable[[AsyncConnection], Awaitable[Texte]]
Einsetzen = Callable[[str], str]


@dataclass(frozen=True)
class Eintrag:
    """Ein angemeldetes Werkzeug."""

    funktion: Callable[..., Awaitable[Any]]
    titel: str
    beschreibung: str
    hinweise: ToolAnnotations
    modul: str


@dataclass(frozen=True)
class Seite:
    pfad: str
    funktion: Callable[[Request], Awaitable[Response]]
    modul: str


def skills_laden(ordner: Path) -> Texte:
    """Name → (Beschreibung, Text) aus `<ordner>/<name>/SKILL.md`."""
    skills = {}
    for datei in sorted(ordner.glob("*/SKILL.md")):
        text = datei.read_text(encoding="utf-8")
        beschreibung = re.search(r"^description:\s*(.+)$", text, re.MULTILINE)
        if not beschreibung:
            raise ValueError(f"{datei}: description fehlt")
        skills[datei.parent.name] = (beschreibung.group(1).strip(), text)
    return skills


class Dienst:
    def __init__(self, name: str, titel: str, anleitung: str, rollen: Collection[str], skills: Path | None = None):
        self.name = name
        self.titel = titel
        self.anleitung = anleitung
        self.rollen = frozenset(rollen)
        self.werkzeuge: dict[str, Eintrag] = {}
        self.seiten: list[Seite] = []
        self.pruefungen: list[Pruefung] = []
        self.skill_quellen: list[SkillQuelle] = []  # spätere Quellen ersetzen gleichnamige Texte früherer
        self._skills = skills_laden(skills) if skills else {}
        self._pool: AsyncConnectionPool | None = None
        self.einsetzen: Einsetzen = str  # füllt Platzhalter in Texten; ein Prozess bedient genau eine Instanz
        self._skill_werkzeuge()

    @property
    def module(self) -> frozenset[str]:
        """Was eine Instanz ein- und ausschalten kann."""
        return frozenset({e.modul for e in self.werkzeuge.values()} | {s.modul for s in self.seiten}) - {GRUND}

    def _eingeschaltet(self, module: Collection[str] | None) -> frozenset[str]:
        if module is None:
            return self.module | {GRUND}
        if unbekannt := set(module) - self.module - {GRUND}:
            raise ValueError(f"Unbekannte Module: {', '.join(sorted(unbekannt))}. Es gibt: {', '.join(sorted(self.module))}")
        return frozenset(module) | {GRUND}

    @property
    def pool(self) -> AsyncConnectionPool:
        if self._pool is None:
            raise RuntimeError("Datenbank nicht verbunden")
        return self._pool

    def verbinden(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    def werkzeug(
        self, titel: str, art: Art, rollen: Collection[str], loescht: bool = False, modul: str = GRUND
    ) -> Callable[[Callable[..., Awaitable[Any]]], Callable[..., Awaitable[Any]]]:
        unbekannt = set(rollen) - self.rollen
        if not rollen or unbekannt:
            raise ValueError(f"{titel}: Rollen fehlen oder sind unbekannt: {sorted(unbekannt)}")

        def anmelden(funktion: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
            signatur = inspect.signature(funktion, eval_str=True)
            erster, *uebrige = signatur.parameters.values()
            if erster.annotation is not Aufruf:
                raise TypeError(f"{funktion.__name__}: das erste Argument muss `a: Aufruf` sein")
            if not funktion.__doc__:
                raise TypeError(f"{funktion.__name__}: Beschreibung fehlt (Docstring)")
            if funktion.__name__ in self.werkzeuge:
                raise ValueError(f"{funktion.__name__} ist schon angemeldet")

            @functools.wraps(funktion)
            async def huelle(**argumente: Any) -> Any:
                try:
                    async with aufruf(self.pool, self.name, funktion.__name__, art, rollen, argumente) as a:
                        return await funktion(a, **argumente)
                except Ablehnung as fehler:
                    raise ToolError(str(fehler)) from None
                except Exception:
                    # Einzelheiten nur ins Log des Servers, nie an den Aufrufer
                    log.exception("%s gescheitert", funktion.__name__)
                    raise ToolError("Interner Fehler. Der Aufruf wurde nicht ausgeführt.") from None

            huelle.__signature__ = signatur.replace(parameters=uebrige)  # type: ignore[attr-defined]
            huelle.__annotations__ = {p.name: p.annotation for p in uebrige} | {"return": signatur.return_annotation}
            del huelle.__wrapped__  # type: ignore[attr-defined]
            hinweise = ToolAnnotations(read_only_hint=art == "lesen", destructive_hint=loescht)
            self.werkzeuge[funktion.__name__] = Eintrag(huelle, titel, inspect.cleandoc(funktion.__doc__), hinweise, modul)
            return huelle

        return anmelden

    def seite(self, pfad: str, modul: str = GRUND) -> Callable[[Callable[[Request], Awaitable[Response]]], Any]:
        """Eine Seite im selben Dienst, hinter derselben Anmeldung. Daten liest sie ebenfalls über `aufruf(...)`."""

        def anmelden(funktion: Callable[[Request], Awaitable[Response]]) -> Callable[[Request], Awaitable[Response]]:
            self.seiten.append(Seite(pfad, funktion, modul))
            return funktion

        return anmelden

    async def _skill_texte(self, conn: AsyncConnection) -> Texte:
        texte = dict(self._skills)
        for quelle in self.skill_quellen:
            texte |= await quelle(conn)
        return texte

    def _skill_werkzeuge(self) -> None:
        @self.werkzeug("Arbeitsanweisungen", "lesen", self.rollen)
        async def skills(a: Aufruf) -> dict[str, str]:
            """Listet die Arbeitsanweisungen dieses Dienstes: Name und wofür."""
            texte = await self._skill_texte(a.sql)
            return {name: self.einsetzen(beschreibung) for name, (beschreibung, _) in sorted(texte.items())}

        @self.werkzeug("Arbeitsanweisung laden", "lesen", self.rollen)
        async def skill_laden(a: Aufruf, name: str) -> str:
            """Lädt eine Arbeitsanweisung nach Name. Vor der ersten Änderung lesen."""
            texte = await self._skill_texte(a.sql)
            if name not in texte:
                raise Ablehnung(f"Keine Arbeitsanweisung „{name}“. Vorhanden: {', '.join(sorted(texte))}.")
            a.ziel = name
            return self.einsetzen(texte[name][1])

    def server(self, module: Collection[str] | None = None) -> MCPServer:
        """Der MCP-Server mit den eingeschalteten Modulen."""
        an, einsetzen = self._eingeschaltet(module), self.einsetzen
        server = MCPServer(name=self.name, title=einsetzen(self.titel), instructions=einsetzen(self.anleitung))
        for name, e in self.werkzeuge.items():
            if e.modul in an:
                server.add_tool(
                    e.funktion, name=name, title=einsetzen(e.titel), description=einsetzen(e.beschreibung), annotations=e.hinweise
                )
        return server

    def app(self, erlaubte_hosts: Sequence[str], module: Collection[str] | None = None, einsetzen: Einsetzen = str) -> Starlette:
        self.einsetzen = einsetzen
        app = self.server(module).streamable_http_app(
            stateless_http=True,
            json_response=True,
            transport_security=TransportSecuritySettings(
                enable_dns_rebinding_protection=True, allowed_hosts=list(erlaubte_hosts), allowed_origins=[]
            ),
        )
        app.add_route("/gesund", self._gesund, methods=["GET"])
        an = self._eingeschaltet(module)
        for seite in self.seiten:
            if seite.modul in an:
                app.add_route(seite.pfad, seite.funktion, methods=["GET"])
        return app

    async def _gesund(self, _: Request) -> JSONResponse:
        """Fragt die Datenbank wirklich ab. Ein Dienst ohne Datenbank meldet sich nicht gesund."""
        try:
            async with self.pool.connection(timeout=3) as conn:
                await conn.execute("SELECT 1")
            werte: dict[str, Any] = {}
            for pruefung in self.pruefungen:
                werte |= await pruefung(self.pool)
        except Exception as fehler:
            log.warning("Nicht gesund: %s", type(fehler).__name__)
            return JSONResponse({"ok": False, "dienst": self.name}, status_code=503)
        return JSONResponse({"ok": True, "dienst": self.name, **werte})
