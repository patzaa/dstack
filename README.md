<p align="center">
  <img src="docs/kopf.svg" alt="DStack: zentrale Wissensdatenbank zum Zusammenführen, Bearbeiten und Transkribieren verschiedener Datentypen, im Zusammenspiel mehrerer Agenten über MCP. Für Unternehmen, Abteilungen oder Teams" width="100%">
</p>

**DStack ist eine zentrale Wissensdatenbank zum Zusammenführen, Bearbeiten und Transkribieren verschiedener Datentypen, im Zusammenspiel
mehrerer Agenten über MCP. Für Unternehmen, Abteilungen oder Teams.**

PDFs, Office-Dateien, Mails, Archive und Scans landen in einem gemeinsamen Postgres auf dem eigenen Rechner. Dort werden sie an einer
Stelle ausgewertet: Agenten arbeiten über feste Werkzeuge, Unklares kommt auf eine Prüfliste, ein Dashboard zeigt den Stand. Gebaut ist das
als Baukasten aus kleinen, geprüften Teilen.

- **Mehrere Agenten, ein Wissen:** Claude Desktop über die mitgelieferte Erweiterung, andere Agenten direkt über MCP. Jeder Zugang hat ein
  eigenes Token und eine eigene Rolle.
- **Eigene Texterkennung und lokale Modelle:** Scans und Bilder schreibt ein Modell auf demselben Rechner ab. Bei unklaren Dateien schlägt
  es ein Ziel vor. Dafür verlässt kein Inhalt den Rechner.
- **Modular:** 15 Bausteine, die man einzeln kopiert. Der Code gehört danach dem Dienst.
- **Getrennt:** Jedes Unternehmen, jede Abteilung oder jedes Team bekommt eine eigene Instanz mit eigener Datenbank, eigenen Schlüsseln und
  eigener Sicherung. Der Code ist für alle derselbe.
- **Nachvollziehbar:** Jeder Aufruf gehört zu einer Person und steht im Protokoll. Änderungen lassen sich zurücknehmen.
- **Vollständig:** Keine Datei geht still verloren. Eine Bilanz zählt nach jeder Stufe nach.

[Aufbau](#aufbau) · [Schnellstart](#schnellstart) · [Bausteine](#bausteine) · [Weg einer Anfrage](#weg-einer-anfrage) ·
[Dateien einlesen](#dateien-einlesen) · [Lokale Modelle](#lokale-modelle) · [Eigener Dienst](#eigener-dienst) · [Betrieb](#betrieb)

## Aufbau

![Ein gemeinsamer Baukasten, darunter getrennte Instanzen mit eigener Kette, Datenbank, Sicherung und eigenem Dienst](docs/aufbau.svg)

Eine **Instanz** kann ein Unternehmen, eine Abteilung oder ein Team sein. Technisch ist sie ein Ordner mit einer Datei, `instanz.toml`.
Darin stehen Name, Adressen, Module und Quellen, nie ein Geheimnis.

## Schnellstart

Voraussetzungen: macOS oder Linux, [uv](https://docs.astral.sh/uv/) und Postgres 18. Node wird nur für die Erweiterung und die Prüfungen
gebraucht, [Ollama](https://ollama.com) nur für lokale Modelle. Dauerbetrieb und Sicherung sind für macOS geschrieben.

```bash
export DSTACK_INSTANZEN=~/meine-instanzen     # eigener, privater Ordner

scripts/dstack neu beispiel "Beispiel"        # legt instanz.toml an, wählt freie Ports
scripts/dstack aufbauen beispiel              # Postgres, Rollen, Tabellen
scripts/dstack person beispiel anlegen anna bearbeiten    # fragt das Token verdeckt ab
scripts/dstack start beispiel                 # Dienst im Vordergrund
```

Danach unter `[quellen]` einen Ordner eintragen und `scripts/dstack kette beispiel` aufrufen. `scripts/dstack` ohne Angaben zeigt alle
Befehle.

## Bausteine

![Fünfzehn Bausteine in den Gruppen Grundlage, Ändern, Dateien und Sehen, dazu Brücke, Sicherung und Befehl](docs/bausteine.svg)

| Baustein | Aufgabe |
| --- | --- |
| [`db`](registry/db) | Ein Schema und zwei Rollen je Dienst. Migrationen mit Prüfsumme |
| [`kern`](registry/kern) | Werkzeuge und Seiten mit erzwungener Rollenprüfung, Transaktion und Protokollzeile |
| [`anmeldung`](registry/anmeldung) | Ein Token je Person, im Dienst nur der Hash. Sperren wirkt sofort |
| [`instanz`](registry/instanz) | Einstellungsdatei, Platzhalter, Prüfung auf Zusammenstöße |
| [`tls`](registry/tls) | Verschlüsselung im eigenen Netz aus einem einzigen Geheimnis |
| [`journal`](registry/journal) | Ändern mit Begründung, einzeln rücknehmbar |
| [`freigabe`](registry/freigabe) | Ein Ja je Aktion, gebunden an die gezeigte Vorschau |
| [`skills`](registry/skills) | Arbeitsanweisungen für Claude vorschlagen, freigeben, verteilen |
| [`ereignisse`](registry/ereignisse) | Andere Systeme benachrichtigen, unterschrieben und mit Wiederholung |
| [`bilanz`](registry/bilanz) | Eine Kette für alle Quellen, jede Stufe wird nachgezählt |
| [`auslesen`](registry/auslesen) | Text aus PDF, Office, Mail, HTML und Archiv, aus Bildern mit eigener Texterkennung |
| [`modelle`](registry/modelle) | Lokale Modelle: Scans abschreiben, Vorschläge für die Prüfliste machen |
| [`zuordnung`](registry/zuordnung) | Dateien nach Regeln einem Ziel zuordnen, mit Belegen |
| [`pruefliste`](registry/pruefliste) | Offene Fragen mit Vorschlägen, von Menschen entschieden |
| [`dashboard`](registry/dashboard) | Bilanz, Prüfliste und Aufrufe im Browser, ohne JavaScript |

Bausteine werden **kopiert, nicht eingebunden**. Ein Dienst läuft deshalb weiter, auch wenn sich hier etwas ändert.

```bash
scripts/bausteine.py kopieren ../mein-dienst journal    # einen Baustein holen
scripts/bausteine.py pruefen  ../mein-dienst            # aktuell | veraltet | angepasst | fehlt
```

## Weg einer Anfrage

![Von Claude Desktop über Brücke, Anmeldung und Aufruf zu Postgres; Lesen, Ändern und Unumkehrbares haben getrennte Wege](docs/anfrage.svg)

Claude kann beantragen, aber nicht zustimmen. Das Ja gibt ein Mensch am Terminal, und es gilt nur für genau die gezeigte Vorschau.

## Dateien einlesen

![Alle Quellen laufen durch Bestand, Auspacken, Text und Zuordnung; die Bilanz kennt ok, bewusst, fehler und offen](docs/kette.svg)

„Offen“ wird nie geschrieben, sondern ausgerechnet: Bestand minus alles, was einen Zustand hat. Eine vergessene Datei fällt deshalb immer
auf. Was keine Regel sicher zuordnet, entscheidet ein Mensch auf der Prüfliste.

## Lokale Modelle

In `instanz.toml` steht, welches Modell welche Aufgabe hat. Ohne Eintrag läuft alles wie zuvor, und Scans bleiben als Lücke sichtbar.

```toml
[modelle]
texterkennung = "…"     # schreibt Scans und Bilder ab, Seite für Seite; muss Bilder verstehen
vorschlaege = "…"       # schlägt auf der Prüfliste ein Ziel vor
```

- **Auf dem eigenen Rechner:** Erlaubt ist nur Ollama auf derselben Maschine. Modelle, die Ollama in die Cloud weiterreicht, werden
  abgelehnt.
- **Nichts Halbes:** Bricht ein Modell mitten in einer Seite ab, gilt die Datei als gescheitert und nicht als gelesen.
- **Nachvollziehbar:** An jeder Datei steht, welches Modell welche Seiten abgeschrieben hat.
- **Vorschlagen, nicht entscheiden:** Ein Vorschlag zählt nur mit einer Stelle, die wörtlich im Text steht. Das letzte Wort hat ein Mensch.

Ton und Video schreibt DStack noch nicht ab. Solche Dateien meldet die Bilanz als Lücke.

## Eigener Dienst

```bash
scripts/neuer_dienst.py lager ../lager        # Vorlage kopieren, Tests laufen sofort
```

Die Fachlogik steht in einer Datei, `src/lager/werkzeuge.py`. Ein Werkzeug sieht so aus:

```python
@dienst.werkzeug("Artikel lesen", "lesen", ROLLEN, modul="bestand")
async def artikel(a: Aufruf, anzahl: Annotated[int, Field(ge=1, le=200)] = 50) -> list[dict[str, Any]]:
    """Listet die neuesten Artikel, höchstens 200."""
    async with a.sql.cursor(row_factory=dict_row) as cur:
        await cur.execute("SELECT id, titel FROM artikel ORDER BY id DESC LIMIT %s", (anzahl,))
        return await cur.fetchall()
```

Rollenprüfung, Transaktion und Protokollzeile kommen vom Baustein `kern`. Welcher Dienst läuft, sagt `dienst = "…"` in `instanz.toml`.

## Betrieb

| Schritt | Befehl | Fertig, wenn |
| --- | --- | --- |
| 1. Anlegen | `scripts/dstack neu <kürzel> "<Name>"` | `scripts/dstack pruefen` meldet keinen Fehler |
| 2. Aufbauen | `scripts/dstack aufbauen <kürzel>` | ein zweiter Lauf ändert nichts |
| 3. Sichern | `scripts/dstack sichern <kürzel> einrichten`, dann `voll` und `probe` | die Rückspielprobe gelingt |
| 4. Personen | `scripts/dstack person <kürzel> anlegen …` | jede Person steht mit Rolle in der Liste |
| 5. Einlesen | `scripts/dstack kette <kürzel>` | die Bilanz hat keine Lücke |
| 6. Anbinden | `scripts/dstack paket <kürzel>` | jede Person hat selbst gelesen und geschrieben |
| 7. Dauerbetrieb | `scripts/dstack dienste <kürzel> --einschalten` | das Dashboard zeigt keine Lücke |

Zurück zu einem Zeitpunkt: `scripts/dstack zurueck <kürzel> --zeit "2027-01-15 14:30"`. Das spielt in eine Kopie, nie über den Bestand.

## Ordner

```text
registry/     Bausteine und die Brücke für Claude Desktop
dienste/      Vorlage für einen Dienst, mit Tests
instanzen/    Muster einer Instanz; echte Instanzen gehören in ein eigenes, privates Repository
infra/        Sicherung und Rückspielen
scripts/      dstack, bausteine.py, neuer_dienst.py, pruefen.sh, rauchtest.py
skills/       Anleitungen für Agenten, die mit diesem Repository arbeiten
docs/         Architektur, Entscheidungen, Zeichnungen
```

## Mitarbeiten

```bash
git config core.hooksPath .githooks           # prüft vor jedem Push
scripts/pruefen.sh                            # alle Prüfungen, lokal und gleichzeitig
```

Der Rauchtest darin baut eine ganze Instanz auf, fragt sie über die echte Erweiterung ab, liest Dateien ein, sichert und spielt zurück.
Regeln für Agenten: [`AGENTS.md`](AGENTS.md). Mehr: [Architektur](docs/ARCHITEKTUR.md) · [Entscheidungen](docs/ENTSCHEIDUNGEN.md).

## Lizenz

[MIT](LICENSE). Die Arbeitsweise mit kopierten Bausteinen stammt von [mstack](https://github.com/markustripp/mstack), siehe
[LIZENZEN.md](LIZENZEN.md).
