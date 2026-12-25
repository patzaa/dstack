#!/bin/zsh
# Stellt den Stand zu einem Zeitpunkt in einem ZWEITEN Postgres her: eigener Ordner, nur über einen Socket erreichbar. Die laufende
# Datenbank wird nicht angefasst. Aus dem zweiten holt man mit pg_dump zurück, was fehlt.
#   --zeit "JJJJ-MM-TT HH:MM[:SS]"   Stand herstellen und stehen lassen
#   --stoppen                        zweites Postgres beenden und entfernen
#   --probe                          wöchentliche Prüfung: Stand von jetzt, Zeilen vergleichen, wieder entfernen
source "${0:A:h}/gemeinsam.zsh"
ordner="$DSTACK_SICHERUNG/zurueck"
port=5440
zeit="" probe=0
zweit() { psql -h "$ordner/s" -p "$port" -d "$1" -AtX -v ON_ERROR_STOP=1 -c "$2"; }
anhalten() {
  [[ ! -f "$ordner/daten/postmaster.pid" ]] || pg_ctl -D "$ordner/daten" -m fast -w stop >/dev/null 2>&1 || true
  rm -rf "${DSTACK_SICHERUNG:?}/zurueck"
}
case "${1:-}" in
  --zeit) zeit=${2:?Zeitpunkt fehlt} ;;
  --probe) probe=1 ;;
  --stoppen) anhalten; log "entfernt: $ordner"; exit 0 ;;
  *) print -u2 '--zeit "JJJJ-MM-TT HH:MM" | --stoppen | --probe'; exit 2 ;;
esac
gescheitert() {
  # Ohne das Log des zweiten Postgres wäre die Ursache nach dem Aufräumen nicht mehr zu finden
  [[ ! -f "$ordner/postgres.log" ]] || cp "$ordner/postgres.log" "$DSTACK_SICHERUNG/zurueck-fehler.log" || true
  melden "Rückspielung gescheitert" "Zeile $1. Log des zweiten Postgres: $DSTACK_SICHERUNG/zurueck-fehler.log"
  (( ! probe )) || anhalten
}
trap 'gescheitert $LINENO' ERR

zaehlen="SELECT count(*) FROM $DSTACK_PROBE_TABELLE WHERE am <= "
if (( probe )); then
  # Danach noch eine Transaktion und ein neues Stück, damit das Archiv den Zeitpunkt sicher enthält
  zeit=$(sql "SELECT to_char(clock_timestamp(), 'YYYY-MM-DD HH24:MI:SS.USOF')")
  soll=$(psql -d "$DSTACK_DB" -AtX -v ON_ERROR_STOP=1 -c "$zaehlen '$zeit'")
  sleep 1
  sql "SELECT pg_current_xact_id()" >/dev/null
  stueck=$(sql "SELECT pg_walfile_name(pg_switch_wal())")
  for i in {1..120}; do [[ ! -f "$ARCHIV/wal/$stueck.zst" ]] || break; sleep 1; done
  [[ -f "$ARCHIV/wal/$stueck.zst" ]] || { log "Stück $stueck kam nicht im Archiv an"; false; }
fi

basis=""   # jüngste Vollsicherung, die vor dem Zeitpunkt fertig war
for d in "$ARCHIV"/basis/*(N/On); do
  [[ -s "$d/fertig" ]] || continue
  if [[ "$(sql "SELECT '$(<"$d/fertig")'::timestamptz <= '$zeit'::timestamptz")" == t ]]; then basis=$d; break; fi
done
[[ -n "$basis" ]] || { log "Keine Vollsicherung vor $zeit"; false; }

anhalten
mkdir -p "$ordner/daten" "$ordner/s"
chmod 700 "$ordner" "$ordner/daten"
log "Vollsicherung ${basis:t}, Änderungen bis $zeit"
"$ZSTD" -dc "$basis/base.tar.zst" | tar -xf - -C "$ordner/daten"
cat >> "$ordner/daten/postgresql.auto.conf" <<KONF
archive_mode = 'off'
listen_addresses = ''
unix_socket_directories = '$ordner/s'
port = $port
restore_command = 'test -f "$ARCHIV/wal/%f.zst" && "$ZSTD" -q -dc "$ARCHIV/wal/%f.zst" > "%p"'
recovery_target_time = '$zeit'
recovery_target_action = 'promote'
KONF
touch "$ordner/daten/recovery.signal"
pg_ctl -D "$ordner/daten" -l "$ordner/postgres.log" -w -t 600 start >/dev/null
for i in {1..600}; do [[ "$(zweit postgres "SELECT pg_is_in_recovery()" 2>/dev/null || true)" != f ]] || break; sleep 1; done
[[ "$(zweit postgres "SELECT pg_is_in_recovery()")" == f ]] || { log "nicht fertig geworden"; false; }

if (( probe )); then
  ist=$(zweit "$DSTACK_DB" "$zaehlen '$zeit'")
  [[ "$ist" == "$soll" ]] || { log "Zeilen bis $zeit: Original $soll, zurückgeholt $ist"; false; }
  anhalten
  log "Probe gelungen: Stand $zeit zurückgeholt, $ist Zeilen in $DSTACK_PROBE_TABELLE stimmen"
else
  log "bereit: psql -h $ordner/s -p $port -d $DSTACK_DB   (beenden: scripts/dstack zurueck $DSTACK_KUERZEL --stoppen)"
fi
