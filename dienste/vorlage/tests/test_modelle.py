"""Eigene Modelle: abschreiben und vorschlagen, gegen ein nachgestelltes Ollama."""

from __future__ import annotations

import base64
import io
import json
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from psycopg_pool import AsyncConnectionPool

from conftest import Zugang, abfrage, als, einstellungen
from test_dateien import einlesen, gruende, pdf
from vorlage import main
from vorlage import werkzeuge as w
from vorlage.bausteine import bilanz, modelle
from vorlage.bausteine.instanz import InstanzFehler
from vorlage.bausteine.protokoll import Ablehnung


class Nachbau:
    """Antwortet wie Ollama. `antwort` bekommt die Anfrage und liefert Text oder (Text, done_reason)."""

    def __init__(self) -> None:
        self.anfragen: list[dict[str, Any]] = []
        self.antwort: Callable[[dict[str, Any]], str | tuple[str, str]] = lambda anfrage: "KEIN TEXT"
        self.modelle: list[dict[str, str]] = [{"name": "leser:latest"}]
        aussen = self

        class Griff(BaseHTTPRequestHandler):
            def _senden(self, daten: dict) -> None:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(daten).encode())

            def do_GET(self) -> None:
                self._senden({"models": aussen.modelle})

            def do_POST(self) -> None:
                anfrage = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                aussen.anfragen.append(anfrage)
                a = aussen.antwort(anfrage)
                text, grund = a if isinstance(a, tuple) else (a, "stop")
                self._senden({"message": {"content": text}, "done": True, "done_reason": grund})

            def log_message(self, *args: object) -> None: ...

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Griff)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.modell = modelle.Modell("leser", f"http://127.0.0.1:{self.server.server_port}")


@pytest.fixture
def ollama() -> Iterator[Nachbau]:
    n = Nachbau()
    yield n
    n.server.shutdown()
    n.server.server_close()


def tiff(seiten: int) -> bytes:
    bilder = [Image.new("1", (3000, 4000 + n), 1) for n in range(seiten)]
    puffer = io.BytesIO()
    bilder[0].save(puffer, "TIFF", save_all=True, append_images=bilder[1:])
    return puffer.getvalue()


async def test_scans_werden_seite_fuer_seite_abgeschrieben(
    pool: AsyncConnectionPool, bereit: Zugang, tmp_path: Path, ollama: Nachbau
):
    (tmp_path / "gemischt.pdf").write_bytes(pdf("Eiche", None))
    (tmp_path / "scanner.tif").write_bytes(tiff(3))
    (tmp_path / "text.txt").write_text("Eiche")
    antworten = iter(["```markdown\nEiche vom Bild\n```", "Eiche eins", "KEIN TEXT", "Eiche drei"])
    ollama.antwort = lambda anfrage: next(antworten)
    with als("bearbeiten"):
        await w.thema_anlegen(kennung="baum", titel="Baum", stichwort="Eiche")
        ergebnis, _ = await einlesen(pool, tmp_path, texterkennung=modelle.Texterkennung(ollama.modell))
        assert ergebnis == bilanz.Ergebnis(None), gruende(bereit)
        funde = {f["schluessel"]: f["erkannt_mit"] for f in await w.dateien_suchen(worte="Eiche")}
    assert funde == {"gemischt.pdf": "leser", "scanner.tif": "leser", "text.txt": None}
    assert abfrage(bereit.migration, "SELECT text, erkannte_seiten FROM datei WHERE art <> 'text' ORDER BY schluessel") == [
        ("Eiche\fEiche vom Bild", [2]),
        ("Eiche eins\f\fEiche drei", [1, 2, 3]),
    ]
    for anfrage in ollama.anfragen:
        bild = Image.open(io.BytesIO(base64.b64decode(anfrage["messages"][0]["images"][0])))
        assert bild.format == "PNG" and max(bild.size) == modelle.KANTE


@pytest.mark.parametrize(
    ("antwort", "grund"), [(("Eiche und da", "length"), "nicht fertig"), ("", "nichts geantwortet"), (None, "nicht erreichbar")]
)
async def test_halbe_seiten_gelten_nie_als_gelesen(
    pool: AsyncConnectionPool, bereit: Zugang, tmp_path: Path, ollama: Nachbau, antwort: Any, grund: str
):
    (tmp_path / "scan.pdf").write_bytes(pdf(None))
    ollama.antwort = lambda anfrage: antwort
    modell = ollama.modell if antwort is not None else modelle.Modell("leser", "http://127.0.0.1:9")
    ergebnis, _ = await einlesen(pool, tmp_path, texterkennung=modelle.Texterkennung(modell))
    assert ergebnis == bilanz.Ergebnis("text", fehler=1)
    assert grund in gruende(bereit)["scan.pdf"] and not abfrage(bereit.migration, "SELECT 1 FROM datei")


async def test_vorschlag_entscheidet_nie_und_wird_nur_einmal_geholt(
    pool: AsyncConnectionPool, bereit: Zugang, tmp_path: Path, ollama: Nachbau, monkeypatch: pytest.MonkeyPatch
):
    (tmp_path / "brief.txt").write_text("Der Bach\nist über die Ufer getreten")
    ollama.antwort = lambda anfrage: json.dumps({"ziel": "wasser", "stelle": "bach ist über"})
    offen = []
    echt = modelle.vorschlagen

    async def vorschlagen(*angaben: Any) -> dict[str, str] | None:
        async with pool.connection() as conn:
            zeile = await conn.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND state = 'idle in transaction'"
            )
            offen.append((await zeile.fetchone())[0])
        return await echt(*angaben)

    monkeypatch.setattr(modelle, "vorschlagen", vorschlagen)
    with als("bearbeiten"):
        await w.thema_anlegen(kennung="wasser", titel="Wasser", stichwort="Fluss")
        for _ in range(2):
            ergebnis, _stand = await einlesen(pool, tmp_path, modell=ollama.modell)
            assert ergebnis == bilanz.Ergebnis("zuordnung", offen=1), "ein Mensch muss entscheiden"
            [fall] = (await w.dienst.werkzeuge["pruefliste"].funktion())["faelle"]
            assert [(v["antwort"], v["modell"]) for v in fall["vorschlaege"]] == [("wasser", "leser")]
    assert len(ollama.anfragen) == 1 and ollama.anfragen[0]["format"]["properties"]["ziel"]["enum"] == ["wasser", ""]
    assert offen == [0], "während das Modell liest, bleibt keine Transaktion offen"
    assert not abfrage(bereit.migration, "SELECT 1 FROM zuordnung")


@pytest.mark.parametrize(
    "antwort",
    [
        {"ziel": "wasser", "stelle": "steht nicht im Text"},
        {"ziel": "erfunden", "stelle": "Der Bach"},
        {"ziel": "", "stelle": ""},
        {"ziel": "wasser", "stelle": None},
        "kein JSON",
    ],
)
async def test_unbelegte_vorschlaege_fallen_weg(ollama: Nachbau, antwort: Any):
    ollama.antwort = lambda anfrage: antwort if isinstance(antwort, str) else json.dumps(antwort)
    assert await modelle.vorschlagen(ollama.modell, "Wohin?", "Der Bach steigt", {"wasser": "Wasser"}) is None


def test_nur_modelle_auf_diesem_rechner(tmp_path: Path, ollama: Nachbau):
    with pytest.raises(InstanzFehler, match="nur dieser Rechner"):
        einstellungen(tmp_path, modelle={"adresse": "http://10.0.0.5:11434"})
    with pytest.raises(InstanzFehler, match="Name eines Modells"):
        einstellungen(tmp_path, modelle={"texterkennung": "a b"})
    assert main._modell(einstellungen(tmp_path), "texterkennung") is None
    i = einstellungen(tmp_path, modelle={"texterkennung": "leser", "adresse": ollama.modell.adresse, "kontext": 4096})
    assert main._modell(i, "texterkennung") == modelle.Modell("leser", ollama.modell.adresse, 4096)
    ollama.modelle = [{"name": "leser:latest", "remote_host": "https://anderswo.test"}]
    with pytest.raises(Ablehnung, match="nicht auf diesem Rechner"):
        main._modell(i, "texterkennung")
    ollama.modelle = []
    with pytest.raises(Ablehnung, match="fehlt"):
        main._modell(i, "texterkennung")


def test_kaputtes_bild_wird_gemeldet(ollama: Nachbau):
    with pytest.raises(Ablehnung, match="nicht öffnen"):
        modelle.Texterkennung(ollama.modell).bildseiten(b"\x89PNG kaputt")
