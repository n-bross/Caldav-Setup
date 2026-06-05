from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Configure the Todo-Kalender Home Assistant package."
    )
    parser.add_argument("--package-path", default="/config/packages/todo_calendar.yaml")
    parser.add_argument("--secrets-path", default="/config/secrets.yaml")
    parser.add_argument("--api-url", required=True)
    parser.add_argument("--notify-service")
    parser.add_argument(
        "--secret-env",
        default="TODO_KALENDER_HOME_ASSISTANT_WEBHOOK_SECRET",
        help="Environment variable containing the Home Assistant webhook secret.",
    )
    parser.add_argument(
        "--secret-base64-env",
        help="Environment variable containing a base64-encoded webhook secret.",
    )
    return parser.parse_args()


def update_secrets(path: Path, secret: str) -> None:
    secret_line = f"todo_kalender_webhook_secret: {json.dumps(secret)}"
    text = path.read_text() if path.exists() else ""
    lines = text.splitlines()

    for index, line in enumerate(lines):
        if line.startswith("todo_kalender_webhook_secret:"):
            lines[index] = secret_line
            break
    else:
        if lines and not lines[-1].strip():
            lines[-1] = secret_line
        else:
            lines.append(secret_line)

    path.write_text("\n".join(lines) + "\n")


def update_package(path: Path, api_url: str, notify_service: str | None) -> None:
    text = path.read_text()

    text = text.replace('initial: "http://192.168.1.190:8100"', f'initial: "{api_url}"')
    text = text.replace('initial: "http://127.0.0.1:8100"', f'initial: "{api_url}"')
    text = text.replace('initial: "https://tasks.nbross.cloud"', f'initial: "{api_url}"')
    old_webhook_url = (
        "{{ states('input_text.todo_kalender_api_url') }}"
        "/api/ha/webhook/{{ event_type }}?secret="
        "{{ states('input_text.todo_kalender_webhook_secret') }}"
    )
    new_webhook_url = (
        "{{ states('input_text.todo_kalender_api_url') }}"
        "/api/ha/webhook/{{ event_type }}"
    )
    text = text.replace(old_webhook_url, new_webhook_url)
    text = text.replace(
        '  todo_kalender_webhook_secret:\n'
        "    name: Todo-Kalender Webhook Secret\n"
        '    initial: ""',
        "  todo_kalender_webhook_secret:\n"
        "    name: Todo-Kalender Webhook Secret\n"
        "    mode: password\n"
        "    initial: !secret todo_kalender_webhook_secret",
    )
    text = text.replace(
        "  todo_kalender_webhook_secret:\n"
        "    name: Todo-Kalender Webhook Secret\n"
        "    mode: password\n"
        '    initial: ""',
        "  todo_kalender_webhook_secret:\n"
        "    name: Todo-Kalender Webhook Secret\n"
        "    mode: password\n"
        "    initial: !secret todo_kalender_webhook_secret",
    )

    if "X-Todo-Kalender-Secret" not in text:
        header_line = (
            "      X-Todo-Kalender-Secret: "
            '"{{ states(\'input_text.todo_kalender_webhook_secret\') }}"\n'
        )
        text = text.replace(
            '    content_type: "application/json"\n'
            '    payload: "{{ payload }}"',
            '    content_type: "application/json"\n'
            "    headers:\n"
            f"{header_line}"
            '    payload: "{{ payload }}"',
        )

    if notify_service:
        text = text.replace("notify.mobile_app_REPLACE_ME", notify_service)

    path.write_text(text)


def backup(path: Path, backup_dir: Path, stamp: str) -> None:
    if path.exists():
        shutil.copy2(path, backup_dir / f"{path.name}.{stamp}")


def main() -> int:
    args = parse_args()
    package_path = Path(args.package_path)
    secrets_path = Path(args.secrets_path)
    if args.secret_base64_env:
        secret_b64 = os.environ.get(args.secret_base64_env, "")
        secret = base64.b64decode(secret_b64).decode() if secret_b64 else ""
    else:
        secret = os.environ.get(args.secret_env, "")

    if not package_path.exists():
        print(f"Package file does not exist: {package_path}", file=sys.stderr)
        return 1
    if not secret:
        print(f"Missing webhook secret env var: {args.secret_env}", file=sys.stderr)
        return 1

    backup_dir = package_path.parent.parent / ".todo_kalender_backups"
    backup_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup(package_path, backup_dir, stamp)
    backup(secrets_path, backup_dir, stamp)

    update_package(package_path, args.api_url, args.notify_service)
    update_secrets(secrets_path, secret)
    print("Todo-Kalender Home Assistant package updated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
