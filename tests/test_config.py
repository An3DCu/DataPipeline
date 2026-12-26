"""Reading .env and the settings built from it."""

import pytest

from datapipeline import config
from datapipeline.config import (
    BadSetting,
    MissingSetting,
    archive_settings,
    find_env_file,
    load_settings,
    mongo_settings,
    monthly_call_limit,
    mysql_settings,
    read_env_file,
    tesseract_command,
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


def test_mysql_settings_follow_the_same_rules():
    with pytest.raises(MissingSetting, match="MYSQL_APP_PASSWORD"):
        mysql_settings({})
    settings = mysql_settings({"MYSQL_APP_PASSWORD": "secret-value"})
    assert (settings.host, settings.port, settings.user, settings.database) == (
        "127.0.0.1",
        3307,
        "datapipeline",
        "datapipeline",
    )
    assert "secret-value" not in repr(settings)


def test_archive_settings_need_both_keys_and_hide_them():
    keys = {"ARCHIVE_ACCESS_KEY": "made-up-key", "ARCHIVE_SECRET_KEY": "made-up-secret"}
    for name in keys:
        with pytest.raises(MissingSetting, match=name):
            archive_settings(keys | {name: ""})
    settings = archive_settings(keys)
    assert (settings.host, settings.port) == ("127.0.0.1", 7071)
    assert "made-up" not in repr(settings)


def test_the_monthly_limit_reads_a_whole_number():
    assert monthly_call_limit({"ADZUNA_MONTHLY_CALLS": "1500"}) == 1500
    assert monthly_call_limit({"ADZUNA_MONTHLY_CALLS": " 1500 "}) == 1500


@pytest.mark.parametrize(
    "values", [{}, {"ADZUNA_MONTHLY_CALLS": ""}, {"ADZUNA_MONTHLY_CALLS": " "}]
)
def test_a_missing_monthly_limit_says_where_to_put_it(values):
    with pytest.raises(
        MissingSetting, match=r"ADZUNA_MONTHLY_CALLS is empty\. Copy \.env\.example"
    ):
        monthly_call_limit(values)


@pytest.mark.parametrize("raw", ["abc", "0", "-5", "1.5", "1,500", "\uff11\uff15"])
def test_a_monthly_limit_that_is_not_a_whole_number_above_zero_is_refused(raw):
    with pytest.raises(BadSetting, match="must be a whole number above 0"):
        monthly_call_limit({"ADZUNA_MONTHLY_CALLS": raw})


def test_tesseract_cmd_wins_over_path(monkeypatch):
    monkeypatch.setattr(config.shutil, "which", lambda name: "/usr/bin/tesseract")
    values = {"TESSERACT_CMD": " C:\\Program Files\\Tesseract-OCR\\tesseract.exe "}
    assert tesseract_command(values) == "C:\\Program Files\\Tesseract-OCR\\tesseract.exe"


def test_tesseract_on_path_is_used_without_tesseract_cmd(monkeypatch):
    monkeypatch.setattr(config.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert tesseract_command({"TESSERACT_CMD": ""}) == "/usr/bin/tesseract"


def test_no_tesseract_says_where_to_put_it(monkeypatch):
    monkeypatch.setattr(config.shutil, "which", lambda name: None)
    with pytest.raises(MissingSetting) as problem:
        tesseract_command({})
    assert str(problem.value) == (
        "Tesseract wasn't found. Put it on PATH or set TESSERACT_CMD in .env."
    )


def test_tesseract_cmd_in_the_environment_wins_over_env(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("", encoding="utf-8")
    (tmp_path / ".env").write_text("TESSERACT_CMD=one\n", encoding="utf-8")
    monkeypatch.setenv("TESSERACT_CMD", "two")
    assert load_settings(tmp_path)["TESSERACT_CMD"] == "two"
