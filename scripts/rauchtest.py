"""Alles einmal in echt:  uv run --project dienste/vorlage python scripts/rauchtest.py

Baut mit scripts/dstack eine Instanz von null auf und benutzt sie, wie Menschen und Claude es tun: Erweiterung, Verschlüsselung,
Einlesen, Prüfliste, Freigabe am Terminal, Dashboard, Sicherung und Rückspielung. Alles liegt in einem Wegwerf-Ordner.
"""

from __future__ import annotations

import asyncio
import json
import os
import pty
import re
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

import httpx
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

WURZEL = Path(__file__).resolve().parents[1]
DSTACK = str(WURZEL / "scripts/dstack")


def freier_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ok(text: str) -> None:
    print(f"ok  {text}", flush=True)


class Probe:
    def __init__(self, arbeit: Path):
        self.arbeit = arbeit
        self.ordner = arbeit / "instanzen/probe"
        self.token = secrets.token_urlsafe(32)
        self.lokal, self.lan, self.dashboard = freier_port(), freier_port(), freier_port()
        self.umgebung = os.environ | {
            "DSTACK_INSTANZEN": str(arbeit / "instanzen"),
            "PROBE_SEED": secrets.token_urlsafe(48),
            "SICHERUNG_PROBE": "immer",
        }

    def ruf(self, *befehl: str, eingabe: str = "", exit_: int = 0) -> str:
        r = subprocess.run([DSTACK, *befehl], env=self.umgebung, input=eingabe, capture_output=True, text=True, timeout=300)
        if r.returncode != exit_:
            sys.exit(f"dstack {' '.join(befehl)}: Exit {r.returncode} statt {exit_}\n{r.stdout[-3000:]}\n{r.stderr[-3000:]}")
        return r.stdout + r.stderr

    def am_terminal(self, *befehl: str, antwort: str) -> None:
        """Ein echtes Terminal: Eine Freigabe ohne lehnt der Dienst ab."""
        nr, fd = pty.fork()
        if nr == 0:
            os.execve(DSTACK, [DSTACK, *befehl], self.umgebung)  # noqa: S606
        gelesen, geantwortet = b"", False
        while True:
            try:
                teil = os.read(fd, 4096)
            except OSError:
                break
            if not teil:
                break
            gelesen += teil
            if b"(ja/nein)" in gelesen and not geantwortet:
                os.write(fd, f"{antwort}\n".encode())
                geantwortet = True
        assert os.waitstatus_to_exitcode(os.waitpid(nr, 0)[1]) == 0, gelesen.decode()

    def einstellen(self) -> None:
        datei = self.ordner / "instanz.toml"
        text = datei.read_text()
        text = re.sub(r'^lokal = "[^"]*"', f'lokal = "127.0.0.1:{self.lokal}"', text, flags=re.M)
        text = re.sub(r'^lan = ""', f'lan = "127.0.0.1:{self.lan}"', text, flags=re.M)
        text = re.sub(r"^dashboard_port = \d+", f"dashboard_port = {self.dashboard}", text, flags=re.M)
        text = text.replace("[quellen]", f'[quellen]\neingang = "{self.arbeit}/eingang"\n#', 1)
        text = text.replace("[geheimnisse]", '[geheimnisse]\ntls = "env:PROBE_SEED"', 1)
        text += f'\n[ordner]\nbetrieb = "{self.arbeit}/b"\nsicherung = "{self.arbeit}/s"\n'
        datei.write_text(text)

    def bruecke(self) -> Client:
        umgebung = {"PATH": os.environ["PATH"], "DSTACK_TOKEN": self.token, "DSTACK_NICHT_OEFFNEN": "1"}
        skript = str(self.arbeit / "erweiterung/server/index.js")
        return Client(stdio_client(StdioServerParameters(command="node", args=[skript], env=umgebung)))


def erweiterung_bauen(p: Probe) -> None:
    os.environ["DSTACK_INSTANZEN"] = str(p.arbeit / "instanzen")
    lader = SourceFileLoader("dstack_befehl", DSTACK)
    befehl = module_from_spec(spec_from_loader(lader.name, lader))
    lader.exec_module(befehl)
    befehl.erweiterung(befehl.eine("probe"), p.arbeit / "erweiterung")


async def warten(p: Probe, dienst: subprocess.Popen) -> None:
    async with httpx.AsyncClient() as h:
        for _ in range(150):
            if dienst.poll() is not None:
                sys.exit("Der Dienst ist beim Start ausgestiegen")
            try:
                if (await h.get(f"http://127.0.0.1:{p.lokal}/gesund")).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            await asyncio.sleep(0.1)
        else:
            sys.exit("Der Dienst wurde nicht gesund")
        assert (await h.post(f"http://127.0.0.1:{p.lokal}/mcp")).status_code == 401
        try:
            await h.get(f"https://127.0.0.1:{p.lan}/gesund")
        except httpx.ConnectError:
            pass
        else:
            raise AssertionError("fremde Zertifikate dürfen nicht als bekannt gelten")
    ok("Dienst läuft, verlangt ein Token und zeigt im Netz nur das eigene Zertifikat")


async def werkzeug(c: Client, name: str, **angaben: object) -> object:
    antwort = await c.call_tool(name, angaben)
    text = antwort.content[0].text if antwort.content else "null"
    assert not antwort.is_error, f"{name}: {text}"
    if antwort.structured_content is not None:
        inhalt = antwort.structured_content
        return inhalt["result"] if set(inhalt) == {"result"} else inhalt
    return json.loads(text)


async def benutzen(p: Probe) -> None:
    async with p.bruecke() as c:
        namen = {t.name for t in (await c.list_tools()).tools}
        assert {"notizen", "dateien_suchen", "pruefliste", "dashboard_oeffnen", "skill_vorschlagen"} <= namen
        ok(f"Erweiterung verbunden, {len(namen)} Werkzeuge")

        nr = (await werkzeug(c, "notiz_anlegen", titel="alt"))["id"]
        await werkzeug(c, "notiz_aendern", notiz=nr, feld="titel", neu="neu", bisher="alt", grund="Rauchtest")
        antrag = (await werkzeug(c, "notiz_loeschen_beantragen", notiz=nr))["freigabe"]
        assert (await c.call_tool("notiz_loeschen", {"notiz": nr, "freigabe_nr": antrag})).is_error
        p.ruf("freigabe", "probe", antrag, "rauchtest", eingabe="ja\n", exit_=1)
        await asyncio.to_thread(p.am_terminal, "freigabe", "probe", antrag, "rauchtest", antwort="ja")
        await werkzeug(c, "notiz_loeschen", notiz=nr, freigabe_nr=antrag)
        ok("ändern mit Journal; löschen erst nach dem Ja am Terminal")

        eingang = p.arbeit / "eingang"
        eingang.mkdir()
        (eingang / "klar.txt").write_text("Alles über den Baum")
        (eingang / "unklar.txt").write_text("Baum am Fluss")
        (eingang / "plan.xyz").write_bytes(b"\x00\x01")
        await werkzeug(c, "thema_anlegen", kennung="wald", titel="Wald", stichwort="Baum")
        await werkzeug(c, "thema_anlegen", kennung="wasser", titel="Wasser", stichwort="Fluss")
        assert "Hält an bei „text“: 1 gescheitert" in p.ruf("kette", "probe", exit_=1)
        p.ruf("ausnehmen", "probe", "text", "eingang", "plan.xyz", "rauchtest", "ohne Inhalt")
        assert "Hält an bei „zuordnung“: 0 gescheitert, 1 offen" in p.ruf("kette", "probe", exit_=1)
        fall = (await werkzeug(c, "pruefliste"))["faelle"][0]
        await werkzeug(c, "fall_entscheiden", nr=fall["nr"], antwort="wald")
        assert "Alles erledigt" in p.ruf("kette", "probe")
        assert len(await werkzeug(c, "dateien_suchen", worte="Baum")) == 2
        ok("Kette hält bei jeder Lücke an und geht nach Ausnahme und Entscheidung auf")

        assert "geoeffnet" in str((await c.call_tool("dashboard_oeffnen", {})).content)
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{p.dashboard}") as h:
            seite = await h.get("/dashboard")
            assert seite.status_code == 200 and "Bilanz" in seite.text and p.token not in seite.text
            assert (await h.get("/dashboard", headers={"host": "boese.test"})).status_code == 421
            assert (await h.get("/mcp")).status_code == 404 and (await h.post("/dashboard")).status_code == 405
        (p.arbeit / "dashboard.html").write_text(seite.text)
        ok("Dashboard im Browser, ohne dass der Browser das Token kennt")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="ds-") as ordner:
        p = Probe(Path(ordner))
        p.ruf("neu", "probe", "Probe")
        p.einstellen()
        p.ruf("pruefen")
        p.ruf("aufbauen", "probe")
        dienst = None
        try:
            assert "0 neue Schritte" in p.ruf("aufbauen", "probe"), "ein zweites Mal ändert nichts"
            p.ruf("person", "probe", "anlegen", "rauchtest", "bearbeiten", eingabe=p.token + "\n")
            p.ruf("person", "probe", "anlegen", "kurz", "lesen", eingabe="abc\n", exit_=1)
            assert p.token not in (p.arbeit / "b/personen.toml").read_text()
            p.ruf("tls", "probe")
            erweiterung_bauen(p)
            ok("Instanz von null aufgebaut, wiederholbar")
            dienst = subprocess.Popen([DSTACK, "start", "probe"], env=p.umgebung, stderr=subprocess.DEVNULL)
            asyncio.run(warten(p, dienst))
            asyncio.run(benutzen(p))
            if ziel := os.environ.get("RAUCHTEST_DASHBOARD"):
                Path(ziel).write_text((p.arbeit / "dashboard.html").read_text())
            beginn = time.monotonic()
            dienst.send_signal(signal.SIGTERM)
            dienst.wait(timeout=25)
            ok(f"Dienst beendet nach {time.monotonic() - beginn:.1f} s")
            p.ruf("sichern", "probe", "einrichten")
            p.ruf("postgres", "probe", "neustart")
            p.ruf("sichern", "probe", "voll")
            assert "Probe gelungen" in p.ruf("sichern", "probe", "nacht")
            assert "Probe gelungen" in p.ruf("sichern", "probe", "probe")
            ok("Nachtsicherung und Rückkehr zu einem Zeitpunkt, beide zurückgespielt und verglichen")
        finally:
            if dienst and dienst.poll() is None:
                dienst.kill()
            p.ruf("postgres", "probe", "stop")


if __name__ == "__main__":
    main()
