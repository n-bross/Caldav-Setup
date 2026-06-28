#!/usr/bin/env bash
set -euo pipefail

VPS_HOST="${VPS_HOST:-vps-contabo}"
VPS_DIR="${VPS_DIR:-/srv/projects/todo-kalender}"
PROJECT_NAME="${PROJECT_NAME:-todo-kalender}"

rsync -av \
  --exclude .env \
  --exclude .git \
  --exclude .venv \
  --exclude .pytest_cache \
  --exclude .ruff_cache \
  --exclude __pycache__ \
  --exclude todo_kalender.db \
  --exclude radicale/htpasswd \
  ./ "${VPS_HOST}:${VPS_DIR}/"

ssh "$VPS_HOST" "
  set -euo pipefail
  cd '$VPS_DIR'
  if [ -f .env ]; then
    set -a
    . ./.env
    set +a
    printf '%s:%s\n' \"\$TODO_KALENDER_CALDAV_USER\" \"\$TODO_KALENDER_CALDAV_PASSWORD\" > radicale/htpasswd
    chmod 600 radicale/htpasswd
  fi
  docker compose --project-name '$PROJECT_NAME' up -d --build
"
