"""Reading .env and building the MongoDB settings."""

import pytest

from datapipeline.config import (
    MissingSetting,
    find_env_file,
    load_settings,
    mongo_settings,
    read_env_file,
)


def test_env_file_skips_comments_and_blank_lines(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# a comment\n\nMONGO_PORT=27018\nnot a setting\n", encoding="utf-8")
    assert read_env_file(env) == {"MONGO_PORT": "27018"}


def test_env_value_keeps_everything_after_the_first_equals(tmp_path):
    env = tmp_path / ".env"
    env.write_text("SOME_SETTING=a=b=c\n", encoding="utf-8")
    assert read_env_file(env)["SOME_SETTING"] == "a=b=c"


def test_env_value_loses_matching_quotes(tmp_path):
    env = tmp_path / ".env"
    env.write_text('A="x y"\nB=\'z\'\nC="unmatched\n', encoding="utf-8")
    assert read_env_file(env) == {"A": "x y", "B": "z", "C": '"unmatched'}


def test_env_file_is_found_in_the_project_folder(tmp_path):
    (tmp_path / "pyproject.toml").write_text("", encoding="utf-8")
    (tmp_path / ".env").write_text("MONGO_PORT=1\n", encoding="utf-8")
    inner = tmp_path / "a" / "b"
    inner.mkdir(parents=True)
    assert find_env_file(inner) == tmp_path / ".env"


def test_env_file_above_the_project_folder_is_never_read(tmp_path):
    (tmp_path / ".env").write_text("MONGO_PORT=1\n", encoding="utf-8")
    project = tmp_path / "project"
    project.mkdir()
    (project / "pyproject.toml").write_text("", encoding="utf-8")
    assert find_env_file(project) is None


def test_the_environment_wins_over_env(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("", encoding="utf-8")
    (tmp_path / ".env").write_text("MONGO_PORT=1\n", encoding="utf-8")
    monkeypatch.setenv("MONGO_PORT", "2")
    assert load_settings(tmp_path)["MONGO_PORT"] == "2"


def test_mongo_settings_need_the_app_password():
    with pytest.raises(MissingSetting, match="MONGO_APP_PASSWORD"):
        mongo_settings({"MONGO_APP_PASSWORD": ""})


def test_mongo_settings_default_to_the_shifted_port():
    settings = mongo_settings({"MONGO_APP_PASSWORD": "secret-value"})
    assert (settings.host, settings.port, settings.user, settings.database) == (
        "127.0.0.1",
        27018,
        "datapipeline",
        "datapipeline",
    )


def test_the_password_never_shows_in_the_printed_settings():
    settings = mongo_settings({"MONGO_APP_PASSWORD": "secret-value"})
    assert "secret-value" not in repr(settings)
    assert "secret-value" not in str(settings)
