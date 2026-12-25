#!/bin/zsh
# Schaltet die fortlaufende Sicherung ein: Jede Änderung landet spätestens nach zwei Minuten im Archiv. Zusammen mit der täglichen
# Vollsicherung lässt sich damit jeder Zeitpunkt zurückholen. Wiederholbar; sagt, ob noch ein Neustart von Postgres nötig ist.
source "${0:A:h}/gemeinsam.zsh"

mkdir -p "$ARCHIV/wal" "$ARCHIV/basis" "$ARCHIV/bin"
chmod 700 "$DSTACK_SICHERUNG" "$ARCHIV"
install -m 700 "${0:A:h}/wal-archivieren.zsh" "$ARCHIV/bin/wal-archivieren.zsh"

sql "ALTER SYSTEM SET archive_mode = 'on'"
sql "ALTER SYSTEM SET archive_command = '/bin/zsh \"$ARCHIV/bin/wal-archivieren.zsh\" \"$ZSTD\" \"$ARCHIV/wal\" \"%p\" \"%f\"'"
sql "ALTER SYSTEM SET archive_timeout = '120s'"
sql "ALTER SYSTEM SET wal_compression = 'zstd'"
sql "SELECT pg_reload_conf()" >/dev/null
if [[ "$(sql "SHOW archive_mode")" == on ]]; then
  log "Archiv läuft: $ARCHIV"
else
  log "Eingerichtet. Noch nötig: scripts/dstack postgres $DSTACK_KUERZEL neustart"
fi
