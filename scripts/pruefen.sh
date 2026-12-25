#!/usr/bin/env bash
# Alle Prüfungen, lokal und gleichzeitig. Es gibt absichtlich keinen Bau in der Cloud. Läuft auch vor jedem Push (.githooks/pre-push).
# Startet eigene Wegwerf-Datenbanken und fasst keine laufende Instanz an.
set -euo pipefail
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE DSTACK_INSTANZEN # ein Git-Hook vererbt sie sonst an jeden Test
cd "$(dirname "$0")/.."
arbeit=$(mktemp -d)
trap 'rm -rf "${arbeit:?}"' EXIT
uv sync -q --frozen --project dienste/vorlage
python=(uv run -q --no-sync --project dienste/vorlage)

form() {
  local skript
  "${python[@]}" ruff format --check registry dienste/vorlage scripts scripts/dstack || return 1
  "${python[@]}" ruff check registry dienste/vorlage scripts scripts/dstack || return 1
  scripts/bausteine.py pruefen dienste/vorlage || return 1
  for skript in infra/*/*.zsh; do zsh -n "$skript" || return 1; done
  node --check registry/bruecke/server/index.js
}
einstellungen() { scripts/dstack pruefen; }
bausteine() { (cd dienste/vorlage && uv run -q --no-sync pytest -q); }
rauchtest() { "${python[@]}" python scripts/rauchtest.py; }
neuer_dienst() {
  scripts/neuer_dienst.py abc_probe "$arbeit/dienst" && (cd "$arbeit/dienst" && uv run -q pytest -q && uv run -q ruff check .)
}

schritte=(form einstellungen bausteine rauchtest neuer_dienst)
pids=()
for s in "${schritte[@]}"; do
  "$s" >"$arbeit/$s.log" 2>&1 &
  pids+=($!)
done
rot=0
for i in "${!schritte[@]}"; do
  s=${schritte[$i]}
  if wait "${pids[$i]}"; then
    printf 'grün  %s\n' "$s"
  else
    rot=1
    printf 'ROT   %s\n' "$s"
    sed 's/^/      /' "$arbeit/$s.log" | tail -60
  fi
done
exit "$rot"
