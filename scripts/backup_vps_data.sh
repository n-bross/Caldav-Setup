#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="${PROJECT_DIR:-/srv/projects/todo-kalender}"
PROJECT_NAME="${PROJECT_NAME:-todo-kalender}"
BACKUP_ROOT="${BACKUP_ROOT:-/root/todo-kalender-backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"

cd "$PROJECT_DIR"
set -a
. ./.env
set +a

timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
backup_dir="${BACKUP_ROOT}/${timestamp}"
mkdir -p "$backup_dir"
chmod 700 "$backup_dir"

docker compose --project-name "$PROJECT_NAME" exec -T postgres \
  pg_dump -U "$POSTGRES_USER" -d todo_kalender > "${backup_dir}/postgres.sql"

docker compose --project-name "$PROJECT_NAME" exec -T radicale \
  tar -czf - -C /data collections > "${backup_dir}/radicale_data.tgz"

cp .env "${backup_dir}/env.backup"
chmod 600 "${backup_dir}/env.backup"

find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -mtime "+${RETENTION_DAYS}" -exec rm -rf {} +

echo "Backup written to ${backup_dir}"
