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
    ("env", "message"),
    [
        (
            {
                "ADMIN_USER": "a",
                "ADMIN_PASSWORD": "long-enough-password",
                "ADMIN_PASSWORD_HASH": "$2b$04$x",
            },
            "Set exactly one of",
        ),
        ({"ADMIN_USER": "a"}, "Set exactly one of"),
        ({"ADMIN_USER": "a", "ADMIN_PASSWORD_HASH": "plain-text"}, "complete bcrypt hash"),
        ({"ADMIN_USER": "a", "ADMIN_PASSWORD_HASH": "$2b$04$x"}, "complete bcrypt hash"),
        (
            {"ADMIN_USER": "a", "ADMIN_PASSWORD_HASH": "$2b$04$" + "a" * 52},
            "complete bcrypt hash",
        ),
        (
            {"ADMIN_USER": "a", "ADMIN_PASSWORD_HASH": "$2b$04$" + "a" * 53 + "x"},
            "complete bcrypt hash",
        ),
        ({"ADMIN_USER": "a", "ADMIN_PASSWORD": "short"}, "Invalid ADMIN_PASSWORD"),
        (
            {
                "ADMIN_USER": "a",
                "ADMIN_PASSWORD": "long-enough-password",
                "ADMIN_PASSWORD_FILE": "/x",
            },
            "Set only one of ADMIN_PASSWORD and ADMIN_PASSWORD_FILE",
        ),
        (
            {"ADMIN_USER": "a", "ADMIN_PASSWORD_FILE": "/nonexistent/admin-password"},
            "Cannot read ADMIN_PASSWORD_FILE",
        ),
    ],
)
def test_rejects_bad_configuration(db, monkeypatch, env, message):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(CommandError, match=message):
        call_command("bootstrap_admin")
    assert not User.objects.exists()


def test_creates_admin_from_hash_file(db, monkeypatch, tmp_path):
    hashed = _bcrypt("hash-file-password-1")
    secret = tmp_path / "admin-hash"
    secret.write_text(hashed + "\n")
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH_FILE", str(secret))
    call_command("bootstrap_admin")
    assert authenticate(username="admin", password="hash-file-password-1") is not None


def test_hash_with_trailing_newline_is_stored_stripped(db, monkeypatch):
    hashed = _bcrypt("newline-password-1")
    monkeypatch.setenv("ADMIN_USER", "  admin  ")
    monkeypatch.setenv("ADMIN_EMAIL", " admin@example.org ")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", f"  {hashed}\n")
    call_command("bootstrap_admin")
    user = User.objects.get(username="admin")
    assert user.password == "bcrypt$" + hashed
    assert user.email == "admin@example.org"
    assert authenticate(username="admin", password="newline-password-1") == user


@pytest.mark.parametrize(
    "env",
    [
        {"ADMIN_USER": "Taken", "ADMIN_EMAIL": "new@example.org"},
        {"ADMIN_USER": "fresh", "ADMIN_EMAIL": "TAKEN@example.org"},
    ],
)
def test_existing_non_superuser_gives_clear_error(db, monkeypatch, env):
    User.objects.create_user("taken", email="taken@example.org", password="some-long-password-1")
    for key, value in {**env, "ADMIN_PASSWORD": "long-enough-password"}.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(CommandError, match="already exists"):
        call_command("bootstrap_admin")
    assert User.objects.count() == 1


def test_password_error_lists_validator_messages(db, monkeypatch):
    monkeypatch.setenv("ADMIN_USER", "a")
    monkeypatch.setenv("ADMIN_PASSWORD", "short")
    with pytest.raises(CommandError, match="too short"):
        call_command("bootstrap_admin")


def test_skips_without_admin_user(db, capsys):
    call_command("bootstrap_admin")
    assert "ADMIN_USER not set; no administrator created." in capsys.readouterr().out
    assert not User.objects.exists()


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"ADMIN_USER": "two words"}, "username"),
        ({"ADMIN_USER": "fine", "ADMIN_EMAIL": "not-an-email"}, "email"),
    ],
)
def test_invalid_user_fields_are_a_command_error(db, monkeypatch, env, message):
    for key, value in {**env, "ADMIN_PASSWORD": "long-enough-password"}.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(CommandError, match=message):
        call_command("bootstrap_admin")
    assert not User.objects.exists()


def test_example_admin_password_is_refused(db, monkeypatch, tmp_path):
    example = "replace-me-with-a-long-password"  # the value shipped in .env.v2.example
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", example)
    with pytest.raises(CommandError, match="ADMIN_PASSWORD is still the example value"):
        call_command("bootstrap_admin")
    monkeypatch.delenv("ADMIN_PASSWORD")
    secret = tmp_path / "admin-password"
    secret.write_text(example + "\n")
    monkeypatch.setenv("ADMIN_PASSWORD_FILE", str(secret))
    with pytest.raises(CommandError, match="ADMIN_PASSWORD is still the example value"):
        call_command("bootstrap_admin")
    assert not User.objects.exists()
