"""Der ganze Weg: echter HTTP-Server, echter MCP-Client."""

from __future__ import annotations

import asyncio
import os
import socket
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
from psycopg_pool import AsyncConnectionPool

from conftest import Zugang, abfrage, einstellungen
from vorlage.bausteine.anmeldung import token_hash
from vorlage.main import app_bauen

SPUR = "00-" + "a" * 32 + "-" + "1" * 16 + "-01"


def personen_schreiben(pfad: Path, aktiv: bool = True) -> None:
    eintraege = [("anna", "bearbeiten", "tok-anna", aktiv), ("lena", "lesen", "tok-lena", True)]
    text = "".join(
        f'[[person]]\nkennung = "{k}"\nrolle = "{r}"\ntoken_sha256 = "{token_hash(t)}"\naktiv = {str(a).lower()}\n'
        for k, r, t, a in eintraege
    )
    pfad.write_text(text)
    os.utime(pfad, ns=(time.time_ns(), time.time_ns()))


@pytest.fixture
def personen(tmp_path: Path) -> Path:
    pfad = tmp_path / "personen.toml"
    personen_schreiben(pfad)
    return pfad


@asynccontextmanager
async def laufend(personen: Path, je_minute: int = 120, **abschnitte: dict) -> AsyncIterator[str]:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    host = f"127.0.0.1:{sock.getsockname()[1]}"
    i = einstellungen(personen.parent, netz={"lokal": host, "aufrufe_je_minute": je_minute}, **abschnitte)
    server = uvicorn.Server(uvicorn.Config(app_bauen(i), log_level="warning"))
    aufgabe = asyncio.create_task(server.serve(sockets=[sock]))
    while not server.started:
        if aufgabe.done():
            aufgabe.result()
        await asyncio.sleep(0.02)
    try:
        yield f"http://{host}"
    finally:
        server.should_exit = True
        await aufgabe


def client(url: str, token: str) -> Client:
    kopf = {"authorization": f"Bearer {token}", "traceparent": SPUR}
    return Client(streamable_http_client(f"{url}/mcp", http_client=create_mcp_http_client(headers=kopf)))


async def test_ganzer_weg(pool: AsyncConnectionPool, bereit: Zugang, personen: Path):
    async with laufend(personen) as url:
        async with client(url, "tok-anna") as c:
            werkzeuge = {t.name: t for t in (await c.list_tools()).tools}
            assert "a" not in werkzeuge["notiz_anlegen"].input_schema["properties"], "der Aufruf bleibt intern"
            assert werkzeuge["notizen"].annotations.read_only_hint and werkzeuge["notiz_loeschen"].annotations.destructive_hint
            assert not (await c.call_tool("notiz_anlegen", {"titel": "Hallo"})).is_error
            assert "Hallo" in str((await c.call_tool("notizen", {})).content)
            assert "Freigabe" in str((await c.call_tool("skill_laden", {"name": "nutzung"})).content)
            assert (await c.call_tool("notizen", {"anzahl": 9999})).is_error
        async with client(url, "tok-lena") as c:
            antwort = await c.call_tool("notiz_anlegen", {"titel": "darf nicht"})
            assert antwort.is_error and "darf notiz_anlegen nicht" in str(antwort.content)
    spuren = abfrage(bereit.migration, "SELECT kennung, ergebnis, spur FROM protokoll ORDER BY am, id")
    assert spuren[0] == ("anna", "ok", "a" * 32) and spuren[-1] == ("lena", "abgelehnt", "a" * 32)


async def test_tuer(pool: AsyncConnectionPool, personen: Path):
    async with laufend(personen, je_minute=3) as url, httpx.AsyncClient(base_url=url) as h:
        assert (await h.get("/gesund")).json() == {
            "ok": True,
            "dienst": "vorlage",
            "ereignisse_aufgegeben": 0,
            "bilanz_offen": 0,
            "bilanz_fehler": 0,
        }
        assert (await h.post("/mcp")).status_code == 401
        assert (await h.post("/mcp", headers={"authorization": "Bearer falsch"})).status_code == 401
        assert (await h.post("/mcp", headers={"authorization": "Basic tok-anna"})).status_code == 401
        assert (await h.get("/gesund", headers={"host": "boese.test"})).status_code == 421
        assert (await h.get("/openapi.json")).status_code == 401, "außer /gesund ist nichts offen"
        lena = {"authorization": "Bearer tok-lena"}
        stati = [(await h.post("/mcp", headers=lena)).status_code for _ in range(4)]
        assert stati[3] == 429 and 429 not in stati[:3]

        anna = {"authorization": "Bearer tok-anna"}
        assert (await h.post("/mcp", headers=anna)).status_code not in (401, 403)
        personen_schreiben(personen, aktiv=False)
        assert (await h.post("/mcp", headers=anna)).status_code == 403, "Sperre wirkt ohne Neustart"
        personen.write_text("kaputt [[")
        assert (await h.post("/mcp", headers=anna)).status_code == 401, "unlesbare Datei sperrt alle"


async def test_gesund_heisst_mit_datenbank(pool: AsyncConnectionPool, personen: Path):
    async with laufend(personen) as url, httpx.AsyncClient(base_url=url) as h:
        await pool.close()
        antwort = await h.get("/gesund")
        assert antwort.status_code == 503 and antwort.json()["ok"] is False


async def test_ausgeschaltetes_modul_gibt_es_nicht(pool: AsyncConnectionPool, personen: Path):
    async with laufend(personen, module={"dateien": True, "dashboard": False}) as url:
        async with client(url, "tok-anna") as c:
            namen = {t.name for t in (await c.list_tools()).tools}
            assert (await c.call_tool("notiz_aendern", {})).is_error
        async with httpx.AsyncClient(base_url=url, headers={"authorization": "Bearer tok-anna"}) as h:
            assert (await h.get("/dashboard")).status_code == 404
    assert "dateien_suchen" in namen and not namen & {"notiz_aendern", "dashboard_oeffnen", "pruefliste", "skill_vorschlagen"}


async def test_platzhalter_sind_ueberall_gefuellt(pool: AsyncConnectionPool, personen: Path):
    async with laufend(personen) as url:
        async with client(url, "tok-anna") as c:
            texte = [str(await c.list_tools())]
            texte += [str((await c.call_tool("skill_laden", {"name": "nutzung"})).content)]
        async with httpx.AsyncClient(base_url=url, headers={"authorization": "Bearer tok-anna"}) as h:
            texte.append((await h.get("/dashboard")).text)
    assert "Probe-Daten" in texte[2]
    assert not [t for t in texte if "⟦" in t]


async def test_dashboard_nur_angemeldet_und_nur_zahlen(pool: AsyncConnectionPool, personen: Path):
    async with laufend(personen) as url, httpx.AsyncClient(base_url=url) as h:
        assert (await h.get("/dashboard")).status_code == 401
        async with client(url, "tok-anna") as c:
            await c.call_tool("notiz_anlegen", {"titel": "Geheimer Titel"})
        antwort = await h.get("/dashboard", headers={"authorization": "Bearer tok-lena"})
    assert antwort.status_code == 200 and "notiz_anlegen" in antwort.text
    assert "Geheim" not in antwort.text and "<script" not in antwort.text and "anna" not in antwort.text
    assert "default-src 'none'" in antwort.headers["content-security-policy"]
