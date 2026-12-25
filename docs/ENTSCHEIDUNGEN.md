# Entscheidungen

Warum DStack so gebaut ist. Neue Entscheidungen unten anhängen.

| Entscheidung | Grund |
| --- | --- |
| **Bausteine werden kopiert, nicht eingebunden** | Ein Dienst bleibt lauffähig und verständlich, auch wenn sich der Baustein ändert. Prüfsummen zeigen jede Abweichung |
| **Je Instanz eigenes Postgres, eigener Dienst, eigene Schlüssel** | Ein Fehler in einer Abfrage kann so nie Daten einer anderen Instanz zeigen. Jede lässt sich einzeln sichern, zurückspielen und abgeben |
| **Echte Instanzen in einem eigenen Repository** | Der Baukasten bleibt neutral und lässt sich teilen |
| **Persönliches Token** | Jeder Aufruf gehört zu einem Menschen. Kein Mailversand, keine Sitzungen, sofort sperrbar |
| **Freigabe nur am Terminal** | Das Ja kann nicht aus dem Gespräch kommen, auch nicht aus einem eingelesenen Text |
| **Freigabe gebunden an die Vorschau** | Zugestimmt wird dem, was zu sehen war, nicht dem, was später daraus wurde |
| **Eine Kette und eine Bilanz für alle Quellen** | Mit einem Skript je Quelle fällt still heraus, was keines kennt |
| **„Offen“ wird ausgerechnet** | Einen Zustand, den jemand schreiben muss, kann jemand vergessen |
| **Dashboard ohne JavaScript** | Weniger, was kaputtgehen kann, und eine strenge Sicherheitsregel im Browser |
| **Modelle nur auf diesem Rechner** | Abgeschrieben wird alles, auch Vertrauliches. Eine Adresse im Netz oder ein Cloud-Modell lehnt der Dienst ab |
| **Ein Modell schlägt vor, ein Mensch entscheidet** | Text in einer Datei kann ein Modell zu einer falschen Antwort verleiten |
| **Prüfungen laufen lokal** | Keine laufenden Kosten, und dieselbe Prüfung vor jedem Push |

## Bewusst nicht gebaut

- **Alle Instanzen in einer Datenbank.** Spart wenig und macht jede Abfrage zum Risiko.
- **Weboberfläche zum Bearbeiten.** Gearbeitet wird in Claude, das Dashboard zeigt nur den Stand.
- **Ton und Video abschreiben.** Die Bilanz meldet solche Dateien. Eine Stufe dafür kommt, wenn sie jemand braucht.
- **Dauerbetrieb auf Linux.** Erst, wenn ihn jemand braucht.
