---
name: dstack-neu
description: Eine neue DStack-Instanz aufnehmen, von den ersten Fragen bis zum laufenden Dienst mit geprüfter Bilanz.
---

# Neue Instanz

Ein Schritt beginnt erst, wenn der vorige erfüllt ist.

1. **Klären.** Name und Kürzel (es bleibt für immer). Rechner und Adresse im Netz. Wer verwaltet Personen, wer gibt frei? **Alle** Orte mit
   Dateien nennen lassen, auch die, die „niemand mehr nutzt“. Ist der Zugriff auf die Daten erlaubt?
2. **Anlegen.** `DSTACK_INSTANZEN` auf das private Repository setzen. `scripts/dstack neu <kürzel> "<Name>"`, dann `instanz.toml` ausfüllen.
   Module, die noch niemand nutzt, bleiben aus. `scripts/dstack pruefen` meldet keinen Fehler.
3. **Aufbauen.** `scripts/dstack aufbauen <kürzel>`. Ein zweiter Lauf ändert nichts.
4. **Sichern, bevor Daten kommen.** `scripts/dstack sichern <kürzel> einrichten`, dann `voll` und `probe`. Die Probe gelingt.
5. **Personen.** Jede Person bekommt ein eigenes Token aus dem Passwortspeicher und die kleinste passende Rolle. Agenten mit `--agent`.
6. **Einlesen.** Mit einer kleinen Quelle anfangen: `scripts/dstack kette <kürzel>`. Hält sie an, die Ursache beheben, auf der Prüfliste
   entscheiden lassen oder mit Grund ausnehmen. Nie die Zahl passend machen.
7. **Anbinden.** `scripts/dstack tls <kürzel>`, `scripts/dstack paket <kürzel>`, die Datei verteilen lassen. Mit einer Person zusammen lesen,
   ändern, zurücknehmen und das Dashboard öffnen.
8. **Dauerbetrieb.** `scripts/dstack dienste <kürzel> --einschalten`, erst nach dem Ja der verantwortlichen Person.
