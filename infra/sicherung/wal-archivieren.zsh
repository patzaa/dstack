#!/bin/zsh
# Von Postgres aufgerufen (archive_command): <zstd> <Zielordner> %p %f
# Legt jedes fertige Stück des Änderungsprotokolls komprimiert ab, erst unter anderem Namen, dann umbenannt. Exit ≠ 0: Postgres
# behält das Stück und versucht es erneut. Vorhandenes wird nie überschrieben.
# Postgres ruft die KOPIE im Archiv auf, damit ein Umbau dieses Ordners die Sicherung nicht unterbricht.
set -euo pipefail
zstd=$1 ziel=$2 quelle=$3 name=$4
[[ -d "$ziel" ]]   # fehlt die Platte, nicht still daneben schreiben
if [[ -f "$ziel/$name.zst" ]]; then
  # Nach einem Absturz bietet Postgres dasselbe Stück noch einmal an: gleich ist gut, anders ist ein Fehler
  "$zstd" -dc "$ziel/$name.zst" | cmp -s - "$quelle"
  exit $?
fi
neu="$ziel/.$name.$$.tmp"
trap 'rm -f "${neu:?}"' EXIT
"$zstd" -q -3 -f -o "$neu" "$quelle"
mv "$neu" "$ziel/$name.zst"
