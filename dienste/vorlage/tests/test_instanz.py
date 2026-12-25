from __future__ import annotations

import re
from pathlib import Path

import pytest

from conftest import einstellungen
from vorlage.bausteine import instanz
from vorlage.bausteine.instanz import InstanzFehler


@pytest.mark.parametrize(
    ("abschnitte", "meldung"),
    [
        ({"instanz": {"kuerzel": "Probe", "name": "P"}}, "kuerzel"),
        ({"instanz": {"kuerzel": "probe"}}, "name fehlt"),
        ({"instanz": {"kuerzel": "probe", "name": "a<b>"}}, "nicht erlaubt"),
        ({"instanz": {"kuerzel": "probe", "name": "P", "nmae": "x"}}, "kennt nicht: nmae"),
        ({"datenbnak": {}}, "Unbekannte Abschnitte"),
        ({"netz": {"lokal": "0.0.0.0:8865"}}, "nur 127.0.0.1"),
        ({"netz": {"lokal": "127.0.0.1"}}, "Adresse mit Port"),
        ({"netz": {"lan": "10.0.0.5:8866"}}, "nur verschlüsselt"),
        ({"geheimnisse": {"tls": "abc123"}}, "nie ein Geheimnis"),
        ({"ereignisse": {"ziel": "https://ziel.test/"}}, "gehören zusammen"),
        ({"module": {"dateien": "ja"}}, "true oder false"),
        ({"texte": {"name": "x"}}, "schon vergeben"),
    ],
)
def test_falsche_angaben_fallen_beim_laden_auf(tmp_path: Path, abschnitte: dict, meldung: str):
    with pytest.raises(InstanzFehler, match=re.escape(meldung)):
        einstellungen(tmp_path, **abschnitte)


def test_geheimnis_wird_erst_bei_bedarf_gelesen_und_nie_gezeigt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    i = einstellungen(tmp_path, geheimnisse={"tls": "env:PROBE_SEED"})
    with pytest.raises(InstanzFehler, match="nicht lesbar"):
        i.geheimnis("tls")
    monkeypatch.setenv("PROBE_SEED", "geheim")
    assert i.geheimnis("tls") == "geheim" and "PROBE_SEED" not in repr(i)


def test_platzhalter(tmp_path: Path):
    i = einstellungen(tmp_path, texte={"gruss": "Hallo"})
    assert i.einsetzen("⟦gruss⟧ von ⟦name⟧, ⟦fremd⟧") == "Hallo von Probe, ⟦fremd⟧"


def test_zwei_instanzen_duerfen_sich_nichts_teilen(tmp_path: Path):
    a = einstellungen(tmp_path / "a")
    b = einstellungen(
        tmp_path / "b", instanz={"kuerzel": "zwei", "name": "Zwei"}, netz={"lokal": "127.0.0.1:8900", "dashboard_port": 48000}
    )
    assert instanz.zusammenstoesse([a, b]) == []
    c = einstellungen(tmp_path / "a", instanz={"kuerzel": "drei", "name": "Drei"})
    was = " ".join(instanz.zusammenstoesse([a, c]))
    assert "Port des Dienstes" in was and "Betriebsordner" in was and "Kürzel" not in was
