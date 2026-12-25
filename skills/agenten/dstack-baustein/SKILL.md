---
name: dstack-baustein
description: Einen DStack-Baustein ändern oder neu anlegen und in die Dienste übernehmen.
---

# Baustein ändern oder anlegen

**Neu nur**, wenn ein zweiter Dienst dasselbe braucht. Sonst bleibt der Code in seinem Dienst.

1. Ändern in `registry/<name>/`. Ein Baustein nennt kein Einsatzgebiet und kennt keine Instanz.
2. Der Test dazu steht in `dienste/vorlage/tests/`. Er ist ohne die Änderung rot.
3. In `dstack.json` `version` erhöhen; bei einem neuen Baustein `zweck`, `dateien`, `pakete` und `braucht` eintragen.
4. Tabellen: `MIGRATION` eines veröffentlichten Bausteins nie ändern. Eine Ergänzung ist ein neuer Schritt, den jeder Dienst anhängt.
5. `scripts/bausteine.py kopieren dienste/vorlage`, dann `scripts/pruefen.sh`.
6. In jedem Dienst: `scripts/bausteine.py pruefen <dienst>`. „veraltet“ kopieren, „angepasst“ von Hand zusammenführen.
7. README-Tabelle und Zeichnung ergänzen, wenn ein Baustein dazukommt.
