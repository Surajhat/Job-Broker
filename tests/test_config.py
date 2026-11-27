import os

import pytest

from app.config import Settings, load_dotenv, sqlite_path


def test_settings_from_environment():
    loaded = Settings.from_env({"IDLE_TIMEOUT_S": "60", "ALLOW_CLOCK_CONTROL": "1",
                                "DATABASE_URL": ""})  # empty means "use the default"
    assert (loaded.idle_timeout_s, loaded.allow_clock_control) == (60, True)
    assert loaded.db_path == "var/broker.db"
    with pytest.raises(ValueError):
        Settings.from_env({"MAX_NODES": "11"})


def test_database_url_to_path():
    assert sqlite_path("sqlite:///var/broker.db") == "var/broker.db"
    assert sqlite_path("sqlite:////data/broker.db") == "/data/broker.db"
    assert Settings.from_env({"DATABASE_URL": "sqlite:////data/x.db"}).db_path == "/data/x.db"


@pytest.mark.parametrize("url", ["postgresql://user:secret@db/broker", "sqlite:///", "broker.db"])
def test_unsupported_database_url_is_refused_without_leaking_it(url):
    with pytest.raises(ValueError) as refused:
        Settings.from_env({"DATABASE_URL": url})
    assert "secret" not in str(refused.value)


def test_dotenv_file(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# a comment\n"
        "JB_TEST_PLAIN=300  # five minutes\n"
        'JB_TEST_QUOTED="sqlite:////data/a.db"\n'
        "JB_TEST_ALREADY_SET=from-file\n"
        "not a setting\n"
    )
    monkeypatch.setenv("JB_TEST_ALREADY_SET", "from-environment")
    for key in ("JB_TEST_PLAIN", "JB_TEST_QUOTED"):
        monkeypatch.delenv(key, raising=False)
    load_dotenv(str(env_file))
    assert os.environ["JB_TEST_PLAIN"] == "300"
    assert os.environ["JB_TEST_QUOTED"] == "sqlite:////data/a.db"
    assert os.environ["JB_TEST_ALREADY_SET"] == "from-environment"  # the real environment wins
    for key in ("JB_TEST_PLAIN", "JB_TEST_QUOTED"):
        monkeypatch.delenv(key)


def test_missing_dotenv_file_is_fine(tmp_path):
    load_dotenv(str(tmp_path / "nothing-here"))


def test_negative_timeout_is_refused():
    with pytest.raises(ValueError):
        Settings.from_env({"IDLE_TIMEOUT_S": "-1"})
