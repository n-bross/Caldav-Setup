import importlib.util
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "configure_ha", ROOT / "scripts" / "configure_home_assistant_package.py"
)
configure_ha = importlib.util.module_from_spec(spec)
spec.loader.exec_module(configure_ha)

PACKAGE = (ROOT / "home-assistant" / "packages" / "todo_kalender.yaml").read_text()


def test_reconfigure_updates_url_and_notify_targets(tmp_path):
    package = tmp_path / "pkg.yaml"
    package.write_text(PACKAGE)

    configure_ha.update_package(package, "http://a:8100", "notify.mobile_app_one")
    configure_ha.update_package(package, "https://b.example", "notify.mobile_app_two")
    text = package.read_text()

    assert 'initial: "https://b.example"' in text
    assert "http://a:8100" not in text
    assert "notify.mobile_app_one" not in text
    assert "action: notify.mobile_app_REPLACE_ME" not in text
    assert text.count("action: notify.mobile_app_two") == PACKAGE.count(
        "action: notify.mobile_app_REPLACE_ME"
    )


def test_legacy_webhook_gets_header_even_if_sensor_has_one(tmp_path):
    legacy = PACKAGE.replace(
        "{{ event_type }}\n",
        "{{ event_type }}?secret={{ states('input_text.todo_kalender_webhook_secret') }}\n",
    ).replace(
        "    headers:\n"
        '      X-Todo-Kalender-Secret: "'
        "{{ states('input_text.todo_kalender_webhook_secret') }}\"\n"
        '    payload: "{{ payload }}"',
        '    payload: "{{ payload }}"',
    )
    assert "?secret=" in legacy
    package = tmp_path / "pkg.yaml"
    package.write_text(legacy)

    configure_ha.update_package(package, "http://a:8100", None)
    text = package.read_text()
    start, end = configure_ha.yaml_block(text, "todo_kalender_webhook", 2)
    webhook = text[start:end]
    assert "?secret=" not in webhook
    assert "X-Todo-Kalender-Secret" in webhook


def test_secrets_rotation_handles_quoted_key_and_permissions(tmp_path):
    secrets = tmp_path / "secrets.yaml"
    configure_ha.update_secrets(secrets, "first")
    assert stat.S_IMODE(secrets.stat().st_mode) == 0o600

    secrets.write_text('other: 1\n"todo_kalender_webhook_secret": "old"\n')
    secrets.chmod(0o640)
    configure_ha.update_secrets(secrets, "new")
    text = secrets.read_text()
    assert "old" not in text
    assert text.count("todo_kalender_webhook_secret") == 1
    assert stat.S_IMODE(secrets.stat().st_mode) == 0o640


@pytest.mark.parametrize("value", ["not*base64!", "//8="])  # invalid chars / invalid UTF-8
def test_invalid_base64_secret_is_rejected(tmp_path, monkeypatch, capsys, value):
    package = tmp_path / "packages" / "pkg.yaml"
    package.parent.mkdir()
    package.write_text(PACKAGE)
    monkeypatch.setenv("HA_SECRET_B64", value)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "configure",
            "--package-path",
            str(package),
            "--secrets-path",
            str(tmp_path / "secrets.yaml"),
            "--api-url",
            "http://a",
            "--secret-base64-env",
            "HA_SECRET_B64",
        ],
    )
    assert configure_ha.main() == 1
    assert "HA_SECRET_B64" in capsys.readouterr().err
    assert not (tmp_path / "secrets.yaml").exists()
