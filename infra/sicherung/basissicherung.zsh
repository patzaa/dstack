#!/bin/zsh
# Tägliche Vollsicherung des ganzen Postgres, Startpunkt für die Rückkehr zu einem Zeitpunkt. Räumt danach alte Vollsicherungen und
# nicht mehr gebrauchte Archivstücke weg.
#   Umgebung: BASIS_TAGE (Aufbewahrung, 7), BASIS_JETZT (Stempel, für Tests), ARCHIV_MAX_GB (Warnung ab, 60)
source "${0:A:h}/gemeinsam.zsh"
stempel="${BASIS_JETZT:-$(date +%Y-%m-%d_%H%M%S)}"
tage="${BASIS_TAGE:-7}"
trap 'melden "Vollsicherung gescheitert" "Zeile $LINENO, Stempel $stempel"' ERR

[[ "$(sql "SHOW archive_mode")" == on ]] || { log "Archiv ist aus, erst: scripts/dstack sichern $DSTACK_KUERZEL einrichten"; false; }
ziel="$ARCHIV/basis/$stempel"
rm -rf "${ziel:?}.neu"
log "Vollsicherung nach $ziel"
pg_basebackup -D "$ziel.neu" -Ft --compress=client-zstd:3 -X fetch -c fast -l "$DSTACK_KUERZEL $stempel"
pg_verifybackup -n "$ziel.neu" >/dev/null
# Ab diesem Stück wird das Archiv gebraucht, und ab dieser Zeit ist die Sicherung nutzbar
"$ZSTD" -dc "$ziel.neu/base.tar.zst" | tar -xOf - backup_label |
  sed -n 's/^START WAL LOCATION: .*(file \([0-9A-F]*\))$/\1/p' > "$ziel.neu/start_wal"
[[ -s "$ziel.neu/start_wal" ]] || { log "Startstück nicht lesbar"; false; }
sql "SELECT to_char(now(), 'YYYY-MM-DD HH24:MI:SSOF')" > "$ziel.neu/fertig"
mv "$ziel.neu" "$ziel"

# Aufbewahren: die letzten Tage, mindestens die zwei jüngsten
alle=("$ARCHIV"/basis/<->-<->-<->_<->(N/))
grenze=$(date -j -v-${tage}d -f %Y-%m-%d_%H%M%S "$stempel" +%Y-%m-%d_%H%M%S)
behalten=()
for d in $alle; do
  if [[ "${d:t}" > "$grenze" || ${alle[(Ie)$d]} -gt $(( ${#alle} - 2 )) ]]; then
    behalten+=("$d")
  else
    log "entferne ${d:t}"
    rm -rf "${ARCHIV:?}/basis/${d:t}"
  fi
done
pg_archivecleanup -x .zst "$ARCHIV/wal" "$(cat "${behalten[1]}/start_wal")"

if [[ "$(sql "SELECT coalesce(last_failed_time > coalesce(last_archived_time, '-infinity'), false) FROM pg_stat_archiver")" == t ]]; then
  melden "Archiv nimmt nichts mehr an" "Postgres hebt alles auf, bis die Platte voll ist. Ordner prüfen: $ARCHIV"
fi
gb=$(( $(du -sk "$ARCHIV" | cut -f1) / 1048576 ))
(( gb < ${ARCHIV_MAX_GB:-60} )) || melden "Archiv belegt ${gb} GB" "$ARCHIV"
log "fertig ($(du -sh "$ziel" | cut -f1), ${#behalten} Vollsicherungen)"
