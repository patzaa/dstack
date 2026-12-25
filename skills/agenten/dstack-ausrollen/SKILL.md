---
name: dstack-ausrollen
description: Einen neuen Stand für eine laufende DStack-Instanz in Betrieb nehmen, mit Sicherung davor und Prüfung danach.
---

# Ausrollen

Jeder Schritt ändert ein laufendes System. Vorher das Ja der verantwortlichen Person einholen. Eine Instanz nach der anderen, die kleinste
zuerst.

1. `scripts/pruefen.sh` ist grün.
2. `scripts/dstack sichern <kürzel> nacht`. Weiter nur, wenn die Sicherung ohne Fehler endet.
3. Code holen: `git pull --ff-only`.
4. `scripts/dstack aufbauen <kürzel>` holt die Pakete und ergänzt neue Tabellen. Bestehende Daten bleiben unberührt.
5. `scripts/dstack dienste <kürzel>` zeigt, was laufen soll. `--einschalten` übernimmt es und startet neu.
6. Prüfen: `/gesund` antwortet, ohne Token kommt 401, ein Aufruf mit eigenem Token steht im Protokoll, das Dashboard öffnet sich.
7. Hat sich `registry/bruecke/` geändert, `scripts/dstack paket <kürzel>` und die neue Datei verteilen lassen.

**Zurück:** vorherigen Stand holen, ab Schritt 4 wiederholen. Daten nur zurückspielen, wenn sie beschädigt sind. `scripts/dstack zurueck`
spielt in eine Kopie, nicht über den Bestand.
