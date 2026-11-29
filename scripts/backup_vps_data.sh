#!/usr/bin/env bash
# Back up Postgres, the Radicale collections and the Compose .env.
#
# A backup is written to a private staging directory and only published as
# "${BACKUP_ROOT}/backup-<timestamp>" (with a .complete marker) after every step
# succeeded. Retention only ever deletes such completed backup directories.
set -euo pipefail
umask 077

PROJECT_DIR="${PROJECT_DIR:-/srv/projects/todo-kalender}"
PROJECT_NAME="${PROJECT_NAME:-todo-kalender}"
BACKUP_ROOT="${BACKUP_ROOT:-/root/todo-kalender-backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
# Must match radicale/config [storage] filesystem_folder and the Compose volume mount.
RADICALE_STORAGE_PARENT="/var/lib/radicale"
RADICALE_STORAGE_DIR="collections"

if ! [[ "$RETENTION_DAYS" =~ ^[0-9]+$ ]]; then
  echo "RETENTION_DAYS must be a non-negative integer" >&2
  exit 1
fi

cd "$PROJECT_DIR"
compose=(docker compose --project-name "$PROJECT_NAME")

mkdir -p "$BACKUP_ROOT"
chmod 700 "$BACKUP_ROOT"

# Serialize runs so two invocations never share or overwrite a backup.
exec 9>"${BACKUP_ROOT}/.lock"
flock -n 9 || { echo "Another backup is running" >&2; exit 1; }

staging="$(mktemp -d "${BACKUP_ROOT}/.incomplete-XXXXXX")"
radicale_paused=""
cleanup() {
  if [ -n "$radicale_paused" ]; then
    "${compose[@]}" unpause radicale >/dev/null 2>&1 || true
  fi
  if [ -n "$staging" ] && [ -d "$staging" ]; then
    rm -rf -- "$staging"
  fi
}
trap cleanup EXIT

# Use the container's effective settings instead of sourcing .env as shell code.
"${compose[@]}" exec -T postgres \
  sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > "${staging}/postgres.sql"

# Consistent Radicale snapshot: pause the server (blocks writers for a few seconds) and
# archive its volume from a short-lived helper container.
radicale_cid="$("${compose[@]}" ps -q radicale)"
if [ -z "$radicale_cid" ]; then
  echo "Radicale container is not running" >&2
  exit 1
fi
radicale_image="$(docker inspect --format '{{.Config.Image}}' "$radicale_cid")"
"${compose[@]}" pause radicale >/dev/null
radicale_paused=1
docker run --rm --network none --volumes-from "${radicale_cid}:ro" --entrypoint tar \
  "$radicale_image" -czf - -C "$RADICALE_STORAGE_PARENT" "$RADICALE_STORAGE_DIR" \
  > "${staging}/radicale_data.tgz"
"${compose[@]}" unpause radicale >/dev/null
radicale_paused=""

# Sanity check: the archive must be readable and contain the collections directory.
tar -tzf "${staging}/radicale_data.tgz" | grep -q "^${RADICALE_STORAGE_DIR}/" || {
  echo "Radicale archive does not contain ${RADICALE_STORAGE_DIR}/" >&2
  exit 1
}

cp .env "${staging}/env.backup"
chmod 600 "${staging}/env.backup"
touch "${staging}/.complete"

timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
target="${BACKUP_ROOT}/backup-${timestamp}"
suffix=0
while [ -e "$target" ]; do
  suffix=$((suffix + 1))
  target="${BACKUP_ROOT}/backup-${timestamp}-${suffix}"
done
mv -T -- "$staging" "$target"
staging=""

# Retention: only completed backups created by this script, plus stale staging dirs.
find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -name 'backup-*' \
  -mtime "+${RETENTION_DAYS}" -exec test -f '{}/.complete' ';' -print0 \
  | xargs -0 -r rm -rf --
find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -name '.incomplete-*' -mtime +1 -print0 \
  | xargs -0 -r rm -rf --

echo "Backup written to ${target}"
