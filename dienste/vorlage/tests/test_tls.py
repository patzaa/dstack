from __future__ import annotations

import asyncio
import ssl

import pytest

from vorlage.bausteine import tls

SEED = "s" * 40


def test_gleicher_seed_gleiche_stelle():
    assert tls.stelle_pem("probe", SEED) == tls.stelle_pem("probe", SEED)
    assert tls.stelle_pem("probe", SEED) != tls.stelle_pem("andere", SEED)
    assert "PRIVATE" not in tls.stelle_pem("probe", SEED)
    with pytest.raises(ValueError, match="32 Zeichen"):
        tls.stelle_pem("probe", "kurz")


async def test_nur_die_eigene_stelle_wird_anerkannt():
    kette, schluessel = tls.server_material("probe", SEED, "127.0.0.1", ["dienst.test"])
    seite = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    seite.load_cert_chain(tls.als_pipe(kette), tls.als_pipe(schluessel))
    server = await asyncio.start_server(lambda _, w: w.close(), "127.0.0.1", 0, ssl=seite)
    port = server.sockets[0].getsockname()[1]
    async with server:
        for name in ("127.0.0.1", "dienst.test"):
            kunde = ssl.create_default_context(cadata=tls.stelle_pem("probe", SEED))
            _, w = await asyncio.open_connection("127.0.0.1", port, ssl=kunde, server_hostname=name)
            w.close()
        for stelle, name in ((tls.stelle_pem("andere", SEED), "127.0.0.1"), (tls.stelle_pem("probe", SEED), "fremd.test")):
            with pytest.raises(ssl.SSLCertVerificationError):
                kunde = ssl.create_default_context(cadata=stelle)
                await asyncio.open_connection("127.0.0.1", port, ssl=kunde, server_hostname=name)
