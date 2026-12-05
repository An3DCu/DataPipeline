"""`run collect` checks every setting before it reaches MongoDB or Adzuna."""

import pytest

from datapipeline.cli import collect, main
from datapipeline.config import load_settings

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


def test_run_knows_three_stages(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["run", "clean"])
    assert exit_info.value.code == 2
    expected = "invalid choice: 'clean' (choose from 'collect', 'scrape', 'documents')"
    assert expected in capsys.readouterr().err


def test_folder_goes_only_with_documents(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["run", "collect", "--folder", "somewhere"])
    assert exit_info.value.code == 2
    assert "--folder only goes with run documents." in capsys.readouterr().err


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
