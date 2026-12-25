# Für alle Skripte in diesem Ordner. Die Werte setzt scripts/dstack aus instanz.toml.
set -euo pipefail
: "${DSTACK_KUERZEL:?über scripts/dstack aufrufen}" "${DSTACK_DB:?}" "${DSTACK_SICHERUNG:?}" "${DSTACK_PG:?}"
export PATH="$DSTACK_PG:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
export PGOPTIONS="-c role=none"   # eine voreingestellte Rolle könnte die Sicht einschränken
ARCHIV="$DSTACK_SICHERUNG/wal"    # Vollsicherungen und fortlaufendes Archiv
ZSTD=$(command -v zstd)

log() { print -r -- "$(date '+%F %T') $*"; }
sql() { psql -d postgres -AtXq -v ON_ERROR_STOP=1 -c "$1"; }
melden() {  # Titel, Text: an das Programm aus [meldung], sonst nur ins Log
  log "MELDUNG: $1. $2"
  [[ -z "${DSTACK_MELDEN:-}" ]] || "$DSTACK_MELDEN" "$DSTACK_KUERZEL: $1" "$2" >/dev/null 2>&1 || true
}
