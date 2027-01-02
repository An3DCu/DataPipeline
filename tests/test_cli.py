"""Each stage checks its settings before it reaches MongoDB or a source."""

import pytest

from datapipeline import config
from datapipeline.cli import (
    archive,
    clean,
    collect,
    main,
    missing_packs,
    open_archive,
    open_tables,
    read_scans,
)
from datapipeline.config import archive_settings, load_settings, mysql_settings

KEYS = {"ADZUNA_APP_ID": "made-up-id", "ADZUNA_APP_KEY": "made-up-key"}


def test_a_missing_id_stops_before_anything_is_called(capsys):
    assert collect({}) == 1
    assert capsys.readouterr().err == (
        "ADZUNA_APP_ID is empty. Copy .env.example to .env and fill it in.\n"
    )


def test_a_missing_key_says_where_to_put_it(capsys):
    assert collect({"ADZUNA_APP_ID": "made-up-id"}) == 1
    assert capsys.readouterr().err == (
        "ADZUNA_APP_KEY is empty. Copy .env.example to .env and fill it in.\n"
    )


def test_a_missing_monthly_limit_stops_the_run(capsys):
    assert collect(dict(KEYS)) == 1
    assert "ADZUNA_MONTHLY_CALLS is empty." in capsys.readouterr().err


def test_mongodb_not_running_says_how_to_start_it(capsys):
    # Nothing listens on port 1. The client gives up after its 3 second wait.
    values = {
        **KEYS,
        "ADZUNA_MONTHLY_CALLS": "1500",
        "MONGO_APP_PASSWORD": "made-up-password",
        "MONGO_PORT": "1",
    }
    assert collect(values) == 1
    assert capsys.readouterr().err == (
        "MongoDB isn't answering on 127.0.0.1:1. Start it with docker compose up -d.\n"
    )


def test_run_knows_its_stages(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["run", "everything"])
    assert exit_info.value.code == 2
    expected = (
        "invalid choice: 'everything' (choose from "
        "'collect', 'scrape', 'documents', 'scans', 'images', 'audio', 'video', 'reread', "
        "'clean', 'market', 'archive', 'index', 'all')"
    )
    assert expected in capsys.readouterr().err


def test_folder_goes_only_with_documents_and_scans(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["run", "collect", "--folder", "somewhere"])
    assert exit_info.value.code == 2
    assert "--folder only goes with run documents and run scans." in capsys.readouterr().err


def test_country_goes_only_with_market(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["run", "clean", "--country", "de"])
    assert exit_info.value.code == 2
    assert "--country only goes with run market." in capsys.readouterr().err


def test_one_missing_pack_is_named(tmp_path):
    (tmp_path / "eng.traineddata").write_bytes(b"pack")
    assert missing_packs(tmp_path, {"eng", "deu"}) == (
        "tessdata/ is missing the deu pack. "
        "uv run python scripts/get_tessdata.py fetches the packs."
    )


def test_several_missing_packs_are_listed_in_order(tmp_path):
    assert missing_packs(tmp_path / "tessdata", {"fra", "eng", "deu"}) == (
        "tessdata/ is missing the deu, eng and fra packs. "
        "uv run python scripts/get_tessdata.py fetches the packs."
    )


def test_no_line_when_every_pack_is_there(tmp_path):
    for pack in ("eng", "deu"):
        (tmp_path / f"{pack}.traineddata").write_bytes(b"pack")
    assert missing_packs(tmp_path, {"eng", "deu"}) is None


def test_scans_without_tesseract_stops_before_mongodb(capsys, monkeypatch):
    monkeypatch.setattr(config.shutil, "which", lambda name: None)
    # Port 1 has nothing on it. The message comes before MongoDB is tried.
    values = {"MONGO_APP_PASSWORD": "made-up-password", "MONGO_PORT": "1"}
    assert read_scans(values, None) == 1
    assert capsys.readouterr().err == (
        "Tesseract wasn't found. Put it on PATH or set TESSERACT_CMD in .env.\n"
    )


@pytest.mark.stores
def test_a_wrong_mongodb_password_gets_its_own_message(capsys):
    values = {
        **KEYS,
        "ADZUNA_MONTHLY_CALLS": "1500",
        "MONGO_APP_PASSWORD": "not-the-password",
        "MONGO_PORT": load_settings().get("MONGO_PORT", "27018"),
    }
    assert collect(values) == 1
    assert capsys.readouterr().err == (
        "MongoDB turned the app account down. Check MONGO_APP_PASSWORD in .env.\n"
    )


def test_clean_needs_the_mysql_password_before_it_reaches_a_database(capsys):
    assert clean({"MONGO_APP_PASSWORD": "made-up-password", "MONGO_PORT": "1"}) == 1
    assert capsys.readouterr().err == (
        "MYSQL_APP_PASSWORD is empty. Copy .env.example to .env and fill it in.\n"
    )


def test_mysql_not_running_says_how_to_start_it(capsys):
    # Nothing listens on port 1.
    settings = mysql_settings({"MYSQL_APP_PASSWORD": "made-up-password", "MYSQL_PORT": "1"})
    assert open_tables(settings) is None
    assert capsys.readouterr().err == (
        "MySQL isn't answering on 127.0.0.1:1. Start it with docker compose up -d.\n"
    )


@pytest.mark.stores
def test_a_wrong_mysql_password_gets_its_own_message(capsys):
    port = load_settings().get("MYSQL_PORT", "3307")
    settings = mysql_settings({"MYSQL_APP_PASSWORD": "not-the-password", "MYSQL_PORT": port})
    assert open_tables(settings) is None
    assert capsys.readouterr().err == (
        "MySQL turned the app account down. Check MYSQL_APP_PASSWORD in .env.\n"
    )


@pytest.mark.parametrize("name", ["ARCHIVE_ACCESS_KEY", "ARCHIVE_SECRET_KEY"])
def test_the_archive_needs_both_keys(capsys, name):
    values = {"MONGO_APP_PASSWORD": "made-up-password", "MONGO_PORT": "1"}
    keys = {"ARCHIVE_ACCESS_KEY": "made-up-key", "ARCHIVE_SECRET_KEY": "made-up-secret"}
    assert archive(values | keys | {name: ""}) == 1
    assert capsys.readouterr().err == (
        f"{name} is empty. Copy .env.example to .env and fill it in.\n"
    )


KEYS_AND_PORT = {
    "ARCHIVE_ACCESS_KEY": "made-up-key",
    "ARCHIVE_SECRET_KEY": "made-up-secret",
    "ARCHIVE_PORT": "1",
}


def test_the_archive_not_running_says_how_to_start_it(capsys):
    # Nothing listens on port 1.
    assert open_archive(archive_settings(KEYS_AND_PORT)) is None
    assert capsys.readouterr().err == (
        "The archive isn't answering on 127.0.0.1:1. Start it with docker compose up -d.\n"
    )


@pytest.mark.stores
@pytest.mark.parametrize("wrong", ["ARCHIVE_ACCESS_KEY", "ARCHIVE_SECRET_KEY"])
def test_a_wrong_archive_key_gets_its_own_message(capsys, wrong):
    values = load_settings() | {wrong: "not-the-key"}
    assert open_archive(archive_settings(values)) is None
    assert capsys.readouterr().err == (
        "The archive turned the keys down. "
        "Check ARCHIVE_ACCESS_KEY and ARCHIVE_SECRET_KEY in .env.\n"
    )
