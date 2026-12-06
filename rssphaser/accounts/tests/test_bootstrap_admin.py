import bcrypt
import pytest
from django.contrib.auth import authenticate
from django.core.management import call_command
from django.core.management.base import CommandError

from rssphaser.accounts.models import User


def _bcrypt(password):
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=4)).decode()


def test_creates_admin_from_v1_bcrypt_hash(db, monkeypatch, capsys):
    hashed = _bcrypt("correct horse battery staple")
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", hashed)
    call_command("bootstrap_admin")
    user = User.objects.get(username="admin")
    assert user.is_superuser and user.is_staff
    assert user.password == "bcrypt$" + hashed
    assert "Administrator admin created." in capsys.readouterr().out
    assert authenticate(username="admin", password="correct horse battery staple") == user
    user.refresh_from_db()
    assert user.password.startswith("pbkdf2_sha256$")  # upgraded at first login
    assert user.personal_workspace.kind == "personal"


def test_creates_admin_from_password_file(db, monkeypatch, tmp_path):
    secret = tmp_path / "admin-password"
    secret.write_text("file-based-password-1\n")
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_EMAIL", "admin@example.org")
    monkeypatch.setenv("ADMIN_PASSWORD_FILE", str(secret))
    call_command("bootstrap_admin")
    user = authenticate(username="admin", password="file-based-password-1")
    assert user is not None and user.is_superuser
    assert user.email == "admin@example.org"


def test_second_run_changes_nothing(db, monkeypatch, capsys):
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "first-long-password")
    call_command("bootstrap_admin")
    stored = User.objects.get(username="admin").password
    monkeypatch.setenv("ADMIN_PASSWORD", "second-long-password")
    call_command("bootstrap_admin")
    assert User.objects.get(username="admin").password == stored
    assert "Administrator already exists; nothing changed." in capsys.readouterr().out


@pytest.mark.parametrize(
    "env",
    [
        {
            "ADMIN_USER": "a",
            "ADMIN_PASSWORD": "long-enough-password",
            "ADMIN_PASSWORD_HASH": "$2b$04$x",
        },
        {"ADMIN_USER": "a"},
        {"ADMIN_USER": "a", "ADMIN_PASSWORD_HASH": "plain-text"},
        {"ADMIN_USER": "a", "ADMIN_PASSWORD": "short"},
    ],
)
def test_rejects_bad_configuration(db, monkeypatch, env):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(CommandError):
        call_command("bootstrap_admin")
    assert not User.objects.exists()


def test_password_error_lists_validator_messages(db, monkeypatch):
    monkeypatch.setenv("ADMIN_USER", "a")
    monkeypatch.setenv("ADMIN_PASSWORD", "short")
    with pytest.raises(CommandError, match="too short"):
        call_command("bootstrap_admin")


def test_skips_without_admin_user(db, capsys):
    call_command("bootstrap_admin")
    assert "ADMIN_USER not set; no administrator created." in capsys.readouterr().out
    assert not User.objects.exists()
