import pytest
from django.core.exceptions import ImproperlyConfigured

from rssphaser.core.env import (
    EXAMPLE_SECRET_KEYS,
    Env,
    database_config,
    mailers_config,
    public_url_parts,
    v1_database_config,
    validate_secret_key,
)


def test_bool_accepts_common_spellings_and_rejects_others():
    assert Env({"X": "yes"}).bool("X", False) is True
    assert Env({"X": "0"}).bool("X", True) is False
    assert Env({}).bool("X", True) is True
    with pytest.raises(ImproperlyConfigured):
        Env({"X": "maybe"}).bool("X", False)


def test_secret_reads_file_and_strips_newline(tmp_path):
    f = tmp_path / "s"
    f.write_text("abc\n")
    assert Env({"S_FILE": str(f)}).secret("S") == "abc"


def test_secret_set_twice_is_an_error(tmp_path):
    f = tmp_path / "s"
    f.write_text("abc")
    with pytest.raises(ImproperlyConfigured):
        Env({"S": "x", "S_FILE": str(f)}).secret("S")


@pytest.mark.parametrize("value", [None, "", "x" * 49, *sorted(EXAMPLE_SECRET_KEYS)])
def test_validate_secret_key_rejects(value):
    with pytest.raises(ImproperlyConfigured):
        validate_secret_key(value)


def test_validate_secret_key_accepts_long_value():
    assert validate_secret_key("k" * 50) == "k" * 50


def test_database_config_mariadb_defaults():
    env = Env({"DB_HOST": "db", "DB_NAME": "n", "DB_USER": "u", "DB_PASSWORD": "p"})
    cfg = database_config(env)["default"]
    assert cfg["ENGINE"] == "django.db.backends.mysql"
    assert cfg["OPTIONS"] == {"charset": "utf8mb4"}
    assert cfg["PORT"] == "3306"
    assert cfg["CONN_HEALTH_CHECKS"] is True


def test_database_config_postgresql_port():
    cfg = database_config(Env({"DB_ENGINE": "postgresql", "DB_NAME": "n"}))["default"]
    assert cfg["ENGINE"] == "django.db.backends.postgresql"
    assert cfg["PORT"] == "5432"


def test_database_config_rejects_unknown_engine():
    with pytest.raises(ImproperlyConfigured):
        database_config(Env({"DB_ENGINE": "oracle"}))


def test_mailers_without_host():
    assert mailers_config(Env({}), debug=True)["default"]["BACKEND"].endswith(
        "console.EmailBackend"
    )
    assert mailers_config(Env({}), debug=False)["digests"]["BACKEND"].endswith("dummy.EmailBackend")


def test_mailers_with_host():
    opts = mailers_config(Env({"EMAIL_HOST": "smtp.example.org"}), debug=False)["default"][
        "OPTIONS"
    ]
    assert opts["host"] == "smtp.example.org"
    assert opts["port"] == 587
    assert opts["use_tls"] is True


def test_public_url_parts():
    assert public_url_parts("https://news.example.org/") == (
        "https://news.example.org",
        "news.example.org",
        True,
    )
    with pytest.raises(ImproperlyConfigured):
        public_url_parts("news.example.org")


@pytest.mark.parametrize(
    "url",
    [
        "",
        "news.example.org",
        "ftp://news.example.org",
        "javascript://news.example.org",
        "https://",
        "https://user:secret@news.example.org",
        "https://user@news.example.org",
        "https://news.example.org?x=1",
        "https://news.example.org/?x=1",
        "https://news.example.org/#frag",
        "https://news.example.org:notaport",
    ],
)
def test_public_url_parts_rejects_unusable_urls(url):
    with pytest.raises(ImproperlyConfigured):
        public_url_parts(url)


def test_public_url_parts_keeps_port_and_http():
    assert public_url_parts("http://localhost:8000") == (
        "http://localhost:8000",
        "localhost",
        False,
    )


def test_secret_list_reads_variable_or_file(tmp_path):
    assert Env({"K": "a, b ,,c"}).secret_list("K") == ["a", "b", "c"]
    f = tmp_path / "k"
    f.write_text("old-one,old-two\n")
    assert Env({"K_FILE": str(f)}).secret_list("K") == ["old-one", "old-two"]
    assert Env({}).secret_list("K") == []
    with pytest.raises(ImproperlyConfigured):
        Env({"K": "a", "K_FILE": str(f)}).secret_list("K")


def test_v1_database_config_is_empty_without_a_name():
    assert v1_database_config(Env({"DB_ENGINE": "mariadb", "DB_NAME": "n"})) == {}


def test_v1_database_config_defaults_to_the_v2_server_but_not_its_name():
    env = Env(
        {"DB_HOST": "db", "DB_NAME": "v2", "DB_USER": "u", "DB_PASSWORD": "p", "V1_DB_NAME": "old"}
    )
    cfg = v1_database_config(env)["v1"]
    assert cfg["ENGINE"] == "django.db.backends.mysql"
    assert (cfg["NAME"], cfg["HOST"], cfg["USER"], cfg["PASSWORD"], cfg["PORT"]) == (
        "old",
        "db",
        "u",
        "p",
        "3306",
    )


def test_v1_database_config_own_values_win_and_read_the_password_file(tmp_path):
    secret = tmp_path / "pw"
    secret.write_text("filepw\n")
    env = Env(
        {
            "DB_HOST": "db",
            "DB_USER": "u",
            "DB_PASSWORD": "p",
            "V1_DB_NAME": "old",
            "V1_DB_HOST": "other",
            "V1_DB_PORT": "3307",
            "V1_DB_USER": "r",
            "V1_DB_PASSWORD_FILE": str(secret),
        }
    )
    cfg = v1_database_config(env)["v1"]
    assert (cfg["HOST"], cfg["PORT"], cfg["USER"], cfg["PASSWORD"]) == (
        "other",
        "3307",
        "r",
        "filepw",
    )


def test_v1_database_config_sqlite_is_for_tests():
    env = Env({"V1_DB_NAME": "x.sqlite3", "V1_DB_ENGINE": "sqlite"})
    assert v1_database_config(env)["v1"]["ENGINE"] == "django.db.backends.sqlite3"


def test_v1_database_config_rejects_other_engines():
    with pytest.raises(ImproperlyConfigured):
        v1_database_config(Env({"V1_DB_NAME": "x", "V1_DB_ENGINE": "postgresql"}))
