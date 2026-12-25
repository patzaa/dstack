---
name: dstack-dienst
description: Einen eigenen Dienst mit Werkzeugen für Claude aus der DStack-Vorlage anlegen.
---

# Eigener Dienst

1. Klären: Welche Aufgabe, welche Rollen, welche Aktionen brauchen das Ja eines Menschen?
2. `scripts/neuer_dienst.py <name> <zielordner>`. Die Tests der Vorlage laufen dort sofort.
3. In `src/<name>/werkzeuge.py` Tabellen und Werkzeuge ersetzen. Die Migrationen der Bausteine bleiben am Anfang.
   - Je Werkzeug die kleinste Rollenliste. Die Beschreibung beginnt mit der Tätigkeit und nennt Grenzen und Folgen.
   - Listen begrenzen und einen passenden Index anlegen.
   - Ändern über `journal`. Löschen und alles mit Wirkung nach außen über `freigabe`.
   - Zusammengehöriges bekommt ein `modul`, damit eine Instanz es abschalten kann.
4. `skills/nutzung/SKILL.md` für den neuen Dienst schreiben.
5. Tests: je Rolle erlaubt und verboten, je Freigabe die geänderte Vorschau, je Stufe der Fehlerfall.
6. In `instanz.toml` `dienst = "<pfad>"` eintragen und aufbauen.
7. Mit Claude verbinden und eine Aufgabe stellen, ohne das Werkzeug zu nennen. Findet Claude es nicht, die Beschreibung verbessern.
