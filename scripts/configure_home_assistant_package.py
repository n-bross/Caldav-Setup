from __future__ import annotations

import argparse
import base64
import binascii
import json
import os
import re
import shutil
import sys
import tempfile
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


class ConfigError(Exception):
    pass


SECRET_KEY = "todo_kalender_webhook_secret"
# Matches the top-level key in plain, single- or double-quoted YAML form.
SECRET_KEY_RE = re.compile(rf"""^(["']?){SECRET_KEY}\1\s*:""")


def write_private(path: Path, text: str) -> None:
    """Write atomically; new files get mode 0600, existing files keep their mode."""
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def update_secrets(path: Path, secret: str) -> None:
    secret_line = f"{SECRET_KEY}: {json.dumps(secret)}"
    text = path.read_text() if path.exists() else ""
    lines = text.splitlines()

    matches = [index for index, line in enumerate(lines) if SECRET_KEY_RE.match(line)]
    if matches:
        lines[matches[0]] = secret_line
        # Drop duplicate definitions so no old secret survives.
        for index in reversed(matches[1:]):
            del lines[index]
    elif lines and not lines[-1].strip():
        lines[-1] = secret_line
    else:
        lines.append(secret_line)

    write_private(path, "\n".join(lines) + "\n")


def yaml_block(text: str, header: str, indent: int) -> tuple[int, int]:
    """Return (start, end) offsets of the mapping entry ``header`` at ``indent`` spaces."""
    match = re.search(rf"^{' ' * indent}{re.escape(header)}:[ \t]*\n", text, re.M)
    if not match:
        raise ConfigError(f"Could not find '{header}' in the package")
    end = match.end()
    child = re.compile(rf"^(?:{' ' * (indent + 1)}.*|\s*)$")
    for line in text[match.end() :].splitlines(keepends=True):
        if not child.match(line.rstrip("\n")):
            break
        end += len(line)
    return match.start(), end


def update_package(path: Path, api_url: str, notify_service: str | None) -> None:
    text = path.read_text()

    # Always (re)set the API URL, not only while it still has a placeholder value.
    start, end = yaml_block(text, "todo_kalender_api_url", 2)
    block, count = re.subn(
        r"^(    initial:).*$", rf"\g<1> {json.dumps(api_url)}", text[start:end], flags=re.M
    )
    if count != 1:
        raise ConfigError("Could not find input_text.todo_kalender_api_url initial value")
    text = text[:start] + block + text[end:]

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

    # The webhook command itself must send the header (other entries may already do).
    start, end = yaml_block(text, "todo_kalender_webhook", 2)
    block = text[start:end]
    if "X-Todo-Kalender-Secret" not in block:
        if "secret=" in block:
            raise ConfigError("Webhook URL still uses a query secret; migrate it manually")
        header = (
            "    headers:\n"
            "      X-Todo-Kalender-Secret: "
            '"{{ states(\'input_text.todo_kalender_webhook_secret\') }}"\n'
        )
        if re.search(r"^    headers:", block, re.M):
            raise ConfigError("Webhook command has headers without the secret header")
        payload = re.search(r"^    payload:", block, re.M)
        if not payload:
            raise ConfigError("Could not add the secret header to rest_command webhook")
        block = block[: payload.start()] + header + block[payload.start() :]
        text = text[:start] + block + text[end:]

    if notify_service:
        if not re.fullmatch(r"notify\.[a-z0-9_]+", notify_service):
            raise ConfigError("--notify-service must look like notify.mobile_app_<device>")
        # Re-target every notification, including previously configured devices.
        text, count = re.subn(
            r"(action:\s*)notify\.mobile_app_[A-Za-z0-9_]+", rf"\g<1>{notify_service}", text
        )
        if count == 0:
            raise ConfigError("Could not find any notify.mobile_app_* targets in the package")

    path.write_text(text)


def backup(path: Path, backup_dir: Path, stamp: str) -> None:
    if path.exists():
        shutil.copy2(path, backup_dir / f"{path.name}.{stamp}")


def main() -> int:
    args = parse_args()
    package_path = Path(args.package_path)
    secrets_path = Path(args.secrets_path)
    secret_var = args.secret_base64_env or args.secret_env
    raw_secret = os.environ.get(secret_var, "")
    secret = raw_secret
    if args.secret_base64_env and raw_secret:
        try:
            secret = base64.b64decode(raw_secret.strip(), validate=True).decode("utf-8")
        except (binascii.Error, ValueError):  # UnicodeDecodeError is a ValueError
            print(f"Invalid base64/UTF-8 value in env var: {secret_var}", file=sys.stderr)
            return 1

    if not package_path.exists():
        print(f"Package file does not exist: {package_path}", file=sys.stderr)
        return 1
    if not secret:
        print(f"Missing webhook secret env var: {secret_var}", file=sys.stderr)
        return 1

    backup_dir = package_path.parent.parent / ".todo_kalender_backups"
    backup_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup(package_path, backup_dir, stamp)
    backup(secrets_path, backup_dir, stamp)

    try:
        update_package(package_path, args.api_url, args.notify_service)
    except ConfigError as exc:
        print(f"Package not updated: {exc}", file=sys.stderr)
        return 1
    update_secrets(secrets_path, secret)
    print("Todo-Kalender Home Assistant package updated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
