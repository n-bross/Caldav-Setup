#!/usr/bin/env bash
set -euo pipefail

VPS_HOST="${VPS_HOST:-vps-contabo}"
VPS_DIR="${VPS_DIR:-/srv/projects/todo-kalender}"
PROJECT_NAME="${PROJECT_NAME:-todo-kalender}"

# These values end up in a remote shell command: only allow plain paths and names.
if ! [[ "$VPS_DIR" =~ ^/[A-Za-z0-9._/-]+$ ]] || [[ "$VPS_DIR" == *..* ]]; then
  echo "VPS_DIR must be an absolute path of [A-Za-z0-9._/-] without '..'" >&2
  exit 1
fi
if ! [[ "$PROJECT_NAME" =~ ^[a-z0-9][a-z0-9_-]*$ ]]; then
  echo "PROJECT_NAME must match ^[a-z0-9][a-z0-9_-]*$ (Compose project name)" >&2
  exit 1
fi

# Always sync the checkout that contains this script, regardless of the caller's cwd.
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

rsync -av \
  --exclude .env \
  --exclude .git \
  --exclude .venv \
  --exclude .pytest_cache \
  --exclude .ruff_cache \
  --exclude __pycache__ \
  --exclude 'todo_kalender.db*' \
  --exclude radicale/htpasswd \
  "${REPO_ROOT}/" "${VPS_HOST}:${VPS_DIR}/"

# The remote script is fixed text (quoted heredoc); values are passed as arguments.
ssh "$VPS_HOST" bash -s -- "$VPS_DIR" "$PROJECT_NAME" <<'REMOTE'
set -euo pipefail
umask 077
vps_dir="$1"
project_name="$2"
cd "$vps_dir"

# Read a KEY=value line from .env as data (never executed), stripping optional quotes.
dotenv_get() {
  local line value
  line="$(grep -E "^[[:space:]]*(export[[:space:]]+)?$1=" .env | tail -n 1 || true)"
  value="${line#*=}"
  value="${value%$'\r'}"
  if [[ "$value" =~ ^\"(.*)\"$ ]] || [[ "$value" =~ ^\'(.*)\'$ ]]; then
    value="${BASH_REMATCH[1]}"
  fi
  printf '%s' "$value"
}

htpasswd_changed=""
if [ -f .env ]; then
  caldav_user="$(dotenv_get TODO_KALENDER_CALDAV_USER)"
  caldav_password="$(dotenv_get TODO_KALENDER_CALDAV_PASSWORD)"
  caldav_user="${caldav_user:-tasks}"
  if ! [[ "$caldav_user" =~ ^[A-Za-z0-9._-]+$ ]]; then
    echo "TODO_KALENDER_CALDAV_USER contains unsupported characters" >&2
    exit 1
  fi
  case "$(printf '%s' "$caldav_password" | tr '[:upper:]' '[:lower:]')" in
    "" | changeme | change-me)
      echo "Set a real TODO_KALENDER_CALDAV_PASSWORD in ${vps_dir}/.env" >&2
      exit 1
      ;;
  esac
  if [[ "$caldav_password" == *$'\n'* ]]; then
    echo "TODO_KALENDER_CALDAV_PASSWORD must not contain newlines" >&2
    exit 1
  fi

  # Private temp file (umask 077), then atomic replace: Radicale never sees a partial file.
  tmp="$(mktemp radicale/.htpasswd.XXXXXX)"
  printf '%s:%s\n' "$caldav_user" "$caldav_password" > "$tmp"
  chmod 600 "$tmp"
  if [ -f radicale/htpasswd ] && cmp -s "$tmp" radicale/htpasswd; then
    rm -f "$tmp"
  else
    mv -f "$tmp" radicale/htpasswd
    htpasswd_changed=1
  fi
fi

# Compose bind-mounts this path as a file; if it is missing Docker would create a directory.
if [ ! -f radicale/htpasswd ] || [ ! -s radicale/htpasswd ]; then
  echo "radicale/htpasswd is missing; create ${vps_dir}/.env with CalDAV credentials first" >&2
  exit 1
fi

docker compose --project-name "$project_name" up -d --build
if [ -n "$htpasswd_changed" ]; then
  # Single-file bind mounts keep the old inode; recreate Radicale to pick up the new file.
  docker compose --project-name "$project_name" up -d --force-recreate --no-deps radicale
fi
REMOTE
