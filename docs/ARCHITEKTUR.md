# Architektur

## Begriffe

| Begriff | Bedeutung |
| --- | --- |
| **Baustein** | Ein kleines Modul in `registry/`, das in einen Dienst kopiert wird |
| **Dienst** | Ein Programm aus Bausteinen und eigener Fachlogik. Die Vorlage liegt in `dienste/vorlage` |
| **Instanz** | Ein Unternehmen, eine Abteilung oder ein Team: ein laufender Dienst mit eigenen Daten, beschrieben in `instanz.toml` |
| **Modul** | Eine Gruppe von Werkzeugen und Seiten, die eine Instanz ein- oder ausschaltet |
| **Quelle** | Ein Ordner, der eingelesen wird |
| **Stufe** | Ein Schritt der Kette. Nach jeder Stufe wird gezählt |

## Aufbau

![Aufbau](aufbau.svg)

- Ein Prozess bedient genau eine Instanz. Er kennt nur deren `instanz.toml` (`DSTACK_INSTANZ`).
- Jede Instanz hat einen eigenen Postgres-Server ohne Netzwerk-Anschluss, erreichbar nur über einen Socket im Betriebsordner.
- `scripts/dstack pruefen` findet doppelte Ports, Namen und Ordner, bevor etwas startet.

## Datenbank

Je Dienst ein Schema `app_<dienst>` und zwei Rollen:

| Rolle | Darf |
| --- | --- |
| `migrate_<dienst>` | Tabellen anlegen und ändern, nur beim Aufbauen |
| `laufzeit_<dienst>` | Zeilen lesen und schreiben. Keine Tabellen ändern, `protokoll`, `journal` und `skill_fassung` nur ergänzen |

Der Dienst startet nicht, wenn er mit mehr Rechten verbunden ist.

## Weg einer Anfrage

![Weg einer Anfrage](anfrage.svg)

1. Die **Brücke** läuft als Erweiterung in Claude Desktop. Sie trägt das Token und vertraut nur dem Zertifikat dieser Instanz.
2. Die **Anmeldung** prüft Hostnamen, Token, Sperre und Aufrufgrenze. Gespeichert ist nur der SHA-256 des Tokens.
3. Der **Kern** prüft die Rolle und öffnet eine Transaktion. Lesende Werkzeuge laufen schreibgeschützt.
4. Die **Protokollzeile** nennt Person, Werkzeug, Ziel und Ergebnis, nie den Inhalt. Bei Änderungen steht sie in derselben Transaktion.

## Ändern und Freigeben

- **Journal:** Wer ändert, nennt den zuletzt gesehenen Wert und einen Grund. Hat inzwischen jemand anders geändert, wird abgelehnt.
- **Freigabe:** Claude beantragt mit einer Vorschau. Ein Mensch sieht sie mit `scripts/dstack freigabe` am Terminal und entscheidet. Das Ja
  gilt einmal und nur, solange die Vorschau unverändert ist.
- **Skills:** Auch neue Arbeitsanweisungen gehen über eine Freigabe, denn sie steuern, was Claude bei allen tut.
- **Ereignisse:** Die Meldung an andere Systeme entsteht in derselben Transaktion wie die Änderung und wird danach unterschrieben zugestellt.

## Dateien

![Kette mit Bilanz](kette.svg)

1. **Bestand:** Jede Datei jeder Quelle wird gemeldet, auch unbekannte Arten.
2. **Auspacken:** Archive und Mails werden geöffnet. Jedes Teil kommt als eigener Eintrag dazu (`archiv.zip!teil.pdf`).
3. **Text:** PDF, Office, Mail, HTML und Text werden gelesen. Bilder und Scans schreibt ein lokales Modell ab,
   wenn eines eingestellt ist. Modell und Seitennummern stehen danach an der Datei.
4. **Zuordnung:** Regeln sammeln Punkte und Belege. Ab 100 Punkten und mit klarem Abstand zum zweiten Ziel wird zugeordnet, sonst entscheidet
   ein Mensch auf der **Prüfliste**. Ein lokales Modell kann dort etwas vorschlagen, bekommt aber keine Punkte. Agenten dürfen nicht im
   eigenen Namen entscheiden.

Eine weitere Stufe ist ein weiterer Eintrag in `kette()` in `werkzeuge.py`. Bilanz, Dashboard und Anhalten gelten dann auch für sie.

## Dashboard

`/dashboard` zeigt Bilanz, Prüfliste und die Aufrufe der letzten 24 Stunden: nur Zahlen, keine Inhalte, kein JavaScript, strenge
Sicherheitsregel im Browser. Geöffnet wird es über die Brücke, die das Token beisteuert. Im Browser taucht das Token nie auf.

## Sicherung

| Was | Wann | Wofür |
| --- | --- | --- |
| Änderungsprotokoll von Postgres | laufend, spätestens alle 2 Minuten | Rückkehr zu einem beliebigen Zeitpunkt |
| Dump | täglich | einzelne Tabellen, anderer Rechner |
| Vollsicherung | täglich | Ausgangspunkt für das Rückspielen |
| Rückspielprobe | sonntags | Beweis, dass die Sicherung taugt |

Die Sicherung gehört auf eine andere Platte als der Betriebsordner (`[ordner]` in `instanz.toml`).

## Dauerbetrieb

`scripts/dstack dienste <kürzel> --einschalten` richtet launchd ein: Postgres und Dienst dauernd, Einlesen und Sicherung nach Uhrzeit.
Auf Linux gibt es noch keine Entsprechung.

**Auf dem Rechner die automatische Abmeldung ausschalten** (Systemeinstellungen, Datenschutz & Sicherheit, Weitere Optionen). Sonst beendet
macOS nach der eingestellten Zeit alle Dienste. Bricht ein Programm die Abmeldung ab, startet launchd abgestürzte Dienste und Aufträge mit
festem Abstand nicht mehr von selbst, bis sich jemand neu anmeldet. Im Systemprotokoll steht dann bei launchd „domain in on-demand-only mode“.
Bis dahin startet `launchctl kickstart gui/$(id -u)/dstack.<kürzel>.dienst` von Hand. Von außen auf `/gesund` prüfen.
