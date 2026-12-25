---
name: dstack-pruefung
description: Sicherheitsprüfung von DStack oder einem Dienst daraus am Quelltext, mit getrenntem Suchen und Widerlegen.
---

# Sicherheitsprüfung

Ein Befund zählt nur mit konkretem Weg: Wer schickt was und bekommt oder ändert dadurch etwas Unerlaubtes? Erst suchen, dann jeden Fund in
einem frischen Durchgang zu widerlegen versuchen. Gemeldet wird, was übrig bleibt, mit Datei, Zeile und kleinster Korrektur.

1. **Trennung:** Erreicht ein Token, ein Pfad oder eine Einstellung der einen Instanz die Daten einer anderen?
2. **Werkzeuge:** Hat jedes die kleinste Rollenliste? Bleibt es weg, wenn sein Modul aus ist?
3. **Fremde Zeilen:** Kann jemand mit einer geratenen Nummer etwas sehen oder ändern, das nicht für ihn bestimmt ist?
4. **SQL:** Nur Parameter, jede Liste begrenzt.
5. **Freigaben:** Fällt auf, wenn sich seit der Vorschau etwas geändert hat? Kann ein Agent sich selbst zustimmen?
6. **Anmeldung:** Nur der Hash liegt auf dem Rechner. Sperren wirkt sofort. Eine unlesbare Personen-Datei sperrt alle.
7. **Ausgaben:** Keine Tokens und Inhalte in Protokollen, Fehlern und Dashboard.
8. **Dateien:** Pfade aus Archiven und Mails verlassen den vorgesehenen Ordner nicht. Große und verschachtelte Archive werden begrenzt.
9. **Text aus Dateien:** Löst er ein Werkzeug mit Wirkung nach außen ohne Freigabe aus?
