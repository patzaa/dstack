#!/bin/zsh
# Nächtliche Sicherung der Datenbank als Datei, unabhängig vom fortlaufenden Archiv.
#   1. Dump und Rollen (ohne Kennwörter)
#   2. Prüfung: Inhalt lesbar; sonntags volle Rückspielung in eine Wegwerf-Datenbank mit Vergleich der Zeilenzahlen
#   3. Kopie in das Netz, falls [ordner] sicherung_netz gesetzt ist
#   4. Aufbewahren: 14 Tage, dazu sechs Monate lang die erste Sicherung jedes Monats
#   Umgebung (für Tests): SICHERUNG_JETZT (Stempel JJJJ-MM-TT), SICHERUNG_PROBE (immer | sonntags | nie)
source "${0:A:h}/gemeinsam.zsh"
stempel="${SICHERUNG_JETZT:-$(date +%Y-%m-%d)}"
probe="${SICHERUNG_PROBE:-sonntags}"
netz="${DSTACK_SICHERUNG_NETZ:-}"
trap 'melden "Nachtsicherung gescheitert" "Zeile $LINENO, Stempel $stempel"' ERR

lokal="$DSTACK_SICHERUNG/dump"
ziel="$lokal/$stempel"
mkdir -p "$lokal"
chmod 700 "$DSTACK_SICHERUNG"
rm -rf "${ziel:?}.neu"
mkdir -p "$ziel.neu"
log "Dump $DSTACK_DB nach $ziel"
dump() { pg_dump -d "$DSTACK_DB" -Fd -j 4 -Z zstd:3 --lock-wait-timeout=120s -f "$ziel.neu/$1"; }
if ! dump db; then
  log "Dump abgebrochen (Tabelle gesperrt?), zweiter Versuch in 60 s"
  rm -rf "${ziel:?}.neu/db"
  sleep 60
  dump db
fi
pg_dumpall --globals-only --no-role-passwords -f "$ziel.neu/rollen.sql"
(( $(pg_restore -l "$ziel.neu/db" | grep -c "TABLE DATA" || true) > 0 )) || { log "Dump ohne Daten"; false; }

if [[ "$probe" == immer || ( "$probe" == sonntags && "$(date -j -f %Y-%m-%d "$stempel" +%u)" == 7 ) ]]; then
  test_db="${DSTACK_DB}_sicherung_probe"
  dropdb --if-exists "$test_db"
  createdb -T template0 "$test_db"
  pg_restore -d "$test_db" -j 4 --no-owner --no-acl --exit-on-error "$ziel.neu/db"
  zaehlen() {
    psql -d "$1" -AtX -c "SELECT format('%s.%s=%s', n.nspname, c.relname, (xpath('/row/c/text()',
        query_to_xml(format('SELECT count(*) AS c FROM %I.%I', n.nspname, c.relname), false, true, '')))[1]::text)
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE c.relkind = 'r' AND c.relpersistence <> 't' AND n.nspname !~ '^(pg_|information_schema)' ORDER BY 1"
  }
  original=$(zaehlen "$DSTACK_DB") wieder=$(zaehlen "$test_db")
  dropdb "$test_db"
  print -r -- "$wieder" > "$ziel.neu/probe-zeilen.txt"
  if [[ "$original" == "$wieder" ]]; then
    log "Probe gelungen ($(print -r -- "$wieder" | wc -l | tr -d ' ') Tabellen)"
  else  # wer nachts schreibt, verschiebt die Zahlen: melden, die Sicherung bleibt
    melden "Nachtsicherung: Zeilenzahlen weichen ab" "Stempel $stempel. Wurde während des Dumps geschrieben?"
  fi
fi
rm -rf "${lokal:?}/${stempel:?}"
mv "$ziel.neu" "$ziel"

aufraeumen() {  # Ordner mit Unterordnern JJJJ-MM-TT
  local ordner=$1 d grenze_tag grenze_monat
  typeset -A erste
  grenze_tag=$(date -j -v-14d -f %Y-%m-%d "$stempel" +%Y-%m-%d)
  grenze_monat=$(date -j -v-6m -f %Y-%m-%d "$stempel" +%Y-%m)
  for d in "$ordner"/<->-<->-<->(N/:t); do [[ -n "${erste[${d[1,7]}]:-}" ]] || erste[${d[1,7]}]=$d; done
  for d in "$ordner"/<->-<->-<->(N/:t); do
    [[ "$d" < "$grenze_tag" ]] || continue
    [[ "${erste[${d[1,7]}]}" == "$d" && ! "${d[1,7]}" < "$grenze_monat" ]] && continue
    log "entferne $ordner/$d"
    rm -rf "${ordner:?}/${d:?}"
  done
}
aufraeumen "$lokal"

if [[ -n "$netz" ]]; then
  if [[ ! -d "${netz:h}" ]]; then
    melden "Netzlaufwerk für die Sicherung fehlt" "${netz:h} ist nicht eingebunden. Die lokale Sicherung liegt in $ziel"
    exit 3
  fi
  mkdir -p "$netz"
  rm -rf "${netz:?}/${stempel:?}.neu"
  rsync -a --delete "$ziel/" "$netz/$stempel.neu/"
  groessen() { (cd "$1" && find . -type f -exec stat -f '%N %z' {} + | sort) }
  [[ "$(groessen "$ziel")" == "$(groessen "$netz/$stempel.neu")" ]] || { log "Kopie im Netz ist unvollständig"; false; }
  rm -rf "${netz:?}/${stempel:?}"
  mv "$netz/$stempel.neu" "$netz/$stempel"
  aufraeumen "$netz"
fi
log "fertig ($(du -sh "$ziel" | cut -f1))"
