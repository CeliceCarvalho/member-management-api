#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $# -lt 1 || $# -gt 2 ]]; then
  echo "Uso: bash scripts/backup.sh BUCKET_PRIVADO [REGIAO]" >&2
  exit 1
fi

project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
compose=(docker compose -f "$project_dir/docker-compose.yml")
backup_code=$(cat "$project_dir/scripts/backup.py")
work_dir=$(mktemp -d)
trap 'rm -f -- "$work_dir/inventory.json" "$work_dir/database.dump"; rmdir -- "$work_dir"' EXIT

# Capture as fotos antes do dump para detectar alteracoes durante o backup.
"${compose[@]}" exec -T api python -c "$backup_code" inventory "$1" "${2:-}" > "$work_dir/inventory.json"
"${compose[@]}" exec -T db sh -c 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc --no-owner --no-acl' > "$work_dir/database.dump"
"${compose[@]}" exec -T db pg_restore --exit-on-error --file=/dev/null < "$work_dir/database.dump"

{
  cat "$work_dir/inventory.json"
  cat "$work_dir/database.dump"
} | "${compose[@]}" exec -T api python -c "$backup_code" upload "$1" "${2:-}"
