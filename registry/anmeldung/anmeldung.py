"""Anmeldung: ein persönliches Token je Person. Die Rolle steht in der Personen-Datei.

Personen-Datei (TOML), Änderungen wirken ohne Neustart:

    [[person]]
    kennung = "beispiel"
    rolle = "bearbeiten"
    token_sha256 = "…"            # das Token selbst liegt nur im Passwortspeicher
    ist_agent = false
    aktiv = true
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import tomllib
from collections import deque
from collections.abc import Collection, Sequence
from pathlib import Path

from starlette.applications import Starlette
from starlette.types import Receive, Scope, Send

from .db import NAME
from .protokoll import Person, aktuelle_person, aktuelle_spur, spur_aus_kopfzeile

log = logging.getLogger("dstack.anmeldung")


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Verzeichnis:
    def __init__(self, pfad: Path, rollen: Collection[str]):
        self.pfad = pfad
        self.rollen = frozenset(rollen)
        self._stand: tuple[int, int] | None = None
        self._eintraege: dict[str, tuple[Person, bool]] = {}
        self._auffrischen()

    def _laden(self) -> dict[str, tuple[Person, bool]]:
        eintraege: dict[str, tuple[Person, bool]] = {}
        kennungen: set[str] = set()
        for e in tomllib.loads(self.pfad.read_text(encoding="utf-8")).get("person", []):
            kennung, rolle, summe = e["kennung"], e["rolle"], e["token_sha256"]
            if not NAME.match(kennung) or kennung in kennungen:
                raise ValueError(f"Kennung ungültig oder doppelt: {kennung!r}")
            if rolle not in self.rollen:
                raise ValueError(f"Unbekannte Rolle bei {kennung}: {rolle!r}")
            if not re.fullmatch(r"[0-9a-f]{64}", summe):
                raise ValueError(f"{kennung}: token_sha256 ist kein SHA-256")
            if summe in eintraege:
                raise ValueError(f"Token von {kennung} ist doppelt")
            kennungen.add(kennung)
            eintraege[summe] = (Person(kennung, rolle, e.get("ist_agent", False)), e.get("aktiv", True))
        return eintraege

    def _auffrischen(self) -> None:
        info = self.pfad.stat()
        stand = (info.st_mtime_ns, info.st_size)
        if stand != self._stand:
            self._eintraege = self._laden()
            self._stand = stand

    def nach_token(self, token: str) -> tuple[Person, bool] | None:
        """Person und ob ihr Zugang aktiv ist. Eine unlesbare Datei sperrt alle, statt alte Rechte weiterzugeben."""
        try:
            self._auffrischen()
        except Exception:
            log.exception("Personen-Datei nicht lesbar")
            self._stand, self._eintraege = None, {}
        # Gesucht wird über den SHA-256: Zeitunterschiede verraten höchstens etwas über den Hash, nie über das Token
        return self._eintraege.get(token_hash(token))


class Anmeldung:
    """ASGI-Schicht vor dem ganzen Dienst. Offen ist nur `/gesund`."""

    def __init__(
        self,
        app: Starlette,
        erlaubte_hosts: Sequence[str],
        verzeichnis: Verzeichnis,
        je_minute: int = 120,
    ):
        self.app = app
        self.verzeichnis = verzeichnis
        self.erlaubte_hosts = frozenset(h.lower() for h in erlaubte_hosts)
        self.je_minute = je_minute
        self._aufrufe: dict[str, deque[float]] = {}
        self._gemeldet: dict[tuple[str, str], float] = {}

    def _melden(self, scope: Scope, status: int, grund: str) -> None:
        """Jede Ablehnung ins Log, gleiche Fälle höchstens einmal je Minute. Nie das Token."""
        ip = str((scope.get("client") or ("?", 0))[0])
        jetzt = time.monotonic()
        if jetzt - self._gemeldet.get((ip, grund), float("-inf")) < 60:
            return
        if len(self._gemeldet) > 1000:
            self._gemeldet.clear()
        self._gemeldet[(ip, grund)] = jetzt
        log.warning("Abgelehnt %s: %s (IP %s)", status, grund, ip)

    def _zu_viele(self, kennung: str) -> bool:
        jetzt = time.monotonic()
        fenster = self._aufrufe.setdefault(kennung, deque())
        while fenster and jetzt - fenster[0] > 60:
            fenster.popleft()
        if len(fenster) >= self.je_minute:
            return True
        fenster.append(jetzt)
        return False

    async def _antworten(self, send: Send, status: int, daten: dict, *kopf: tuple[bytes, bytes]) -> None:
        rumpf = json.dumps(daten, ensure_ascii=False).encode()
        koepfe = [(b"content-type", b"application/json; charset=utf-8"), (b"content-length", str(len(rumpf)).encode()), *kopf]
        await send({"type": "http.response.start", "status": status, "headers": koepfe})
        await send({"type": "http.response.body", "body": rumpf})

    async def _ablehnen(self, scope: Scope, send: Send, status: int, text: str, grund: str, *kopf: tuple[bytes, bytes]) -> None:
        self._melden(scope, status, grund)
        await self._antworten(send, status, {"fehler": text}, *kopf)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            return  # keine WebSockets
        kopf = dict(scope.get("headers") or [])
        host = kopf.get(b"host", b"").decode("latin-1").lower()
        if host not in self.erlaubte_hosts:
            await self._ablehnen(scope, send, 421, "Unbekannter Host.", "unbekannter Host")
            return
        if scope["path"] == "/gesund":
            await self.app(scope, receive, send)
            return
        art, _, token = kopf.get(b"authorization", b"").decode("latin-1").partition(" ")
        token = token.strip() if art.lower() == "bearer" else ""
        gefunden = self.verzeichnis.nach_token(token) if token else None
        if gefunden is None:
            grund = "Token unbekannt" if token else "Token fehlt"
            await self._ablehnen(scope, send, 401, "Token fehlt oder ist ungültig.", grund, (b"www-authenticate", b"Bearer"))
            return
        person, aktiv = gefunden
        if not aktiv:
            await self._ablehnen(scope, send, 403, "Zugang gesperrt.", f"Zugang von {person.kennung} gesperrt")
            return
        if self._zu_viele(person.kennung):
            await self._ablehnen(
                scope,
                send,
                429,
                "Zu viele Aufrufe, bitte kurz warten.",
                f"zu viele Aufrufe von {person.kennung}",
                (b"retry-after", b"30"),
            )
            return
        marke = aktuelle_person.set(person)
        marke_spur = aktuelle_spur.set(spur_aus_kopfzeile(kopf.get(b"traceparent", b"").decode("latin-1")))
        try:
            await self.app(scope, receive, send)
        finally:
            aktuelle_spur.reset(marke_spur)
            aktuelle_person.reset(marke)
