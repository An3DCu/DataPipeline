"""`run all` with stand-ins for its stages. No site, store or model is reached."""

import functools
import shutil
import signal
from pathlib import Path

import pytest

from conftest import no_ctrl_c_gets_out
from datapipeline import cli
from datapipeline.run_all import LOCAL, SITES, RunAll, stop_lines, time_words

ROOT = Path(__file__).parents[1]
KEYS = {
    "MONGO_APP_PASSWORD": "made-up-password",
    "MYSQL_APP_PASSWORD": "made-up-password",
    "ARCHIVE_ACCESS_KEY": "made-up-key",
    "ARCHIVE_SECRET_KEY": "made-up-key",
}
ADZUNA = {"ADZUNA_APP_ID": "made-up-id", "ADZUNA_APP_KEY": "made-up-key"}
NAMES = ("documents", "index", "market")


def chain(stage, names=NAMES, ready=lambda: True, seconds=42):
    """A run whose clock moves by `seconds`. It also gives the lines and the errors."""
    lines, errors = [], []
    ticks = iter((100.0, 100.0 + seconds))
    run = RunAll(names, stage, ready, out=lines.append, err=errors.append, clock=ticks.__next__)
    return run, lines, errors


def test_the_order():
    assert SITES == ("collect", "scrape")
    assert LOCAL == (
        "documents",
        "scans",
        "images",
        "audio",
        "video",
        "archive",
        "reread",
        "clean",
        "index",
        "market",
    )
    # A stage that gets added later has to be placed here too.
    assert set(SITES + LOCAL) == set(cli.STAGES)


def test_each_stage_gets_a_heading_and_the_end_gives_the_time():
    def stage(name):
        lines.append(f"({name} prints this)")
        return True

    run, lines, errors = chain(stage)
    assert run.run() is True
    assert lines == [
        "[1 of 3] run documents",
        "(documents prints this)",
        "",
        "[2 of 3] run index",
        "(index prints this)",
        "",
        "[3 of 3] run market",
        "(market prints this)",
        "",
        "All 3 stages are done. They took 42 seconds.",
    ]
    assert errors == []


@pytest.mark.parametrize("failing", range(len(LOCAL)))
def test_a_stage_that_fails_ends_the_run(failing):
    ran = []

    def stage(name):
        ran.append(name)
        return name != LOCAL[failing]

    run, lines, _ = chain(stage, LOCAL)
    assert run.run() is False
    assert ran == list(LOCAL[: failing + 1])
    assert lines[-3] == ""
    assert lines[-2].startswith(f"run all stopped at {LOCAL[failing]}.")
    assert lines[-1] == "Run datapipeline run all again to go on."


@pytest.mark.parametrize(
    ("done", "expected"),
    [
        (0, "run all stopped at documents."),
        (1, "run all stopped at scans. The stage before it is done."),
        (7, "run all stopped at clean. The 7 stages before it are done."),
    ],
)
def test_the_stop_names_the_stage(done, expected):
    assert stop_lines(LOCAL, done) == [expected, "Run datapipeline run all again to go on."]


@pytest.mark.parametrize(
    ("done", "expected"),
    [
        # The sweep is open. Collect goes on with it.
        (0, ["run all stopped at collect.", "Run datapipeline run all --collect again to go on."]),
        (
            1,
            [
                "run all stopped at scrape. The sweep before it is done.",
                "Run datapipeline run scrape again. Run datapipeline run all after it.",
            ],
        ),
        (
            2,
            [
                "run all stopped at documents. The 2 stages before it are done.",
                "Run datapipeline run all again to go on.",
            ],
        ),
    ],
)
def test_going_on_never_starts_a_second_sweep(done, expected):
    assert stop_lines(SITES + LOCAL, done) == expected


def test_no_stage_runs_when_the_check_fails():
    run, lines, errors = chain(pytest.fail, ready=lambda: False)
    assert run.run() is False
    assert (lines, errors) == ([], ["No stage was run."])


def press_ctrl_c():
    signal.raise_signal(signal.SIGINT)


def test_ctrl_c_during_the_check():
    run, lines, errors = chain(pytest.fail, ready=press_ctrl_c)
    with no_ctrl_c_gets_out():
        assert run.run() is False
    assert (lines, errors) == ([], ["Stopped by hand. No stage was run."])


def test_ctrl_c_in_a_stage_ends_the_run():
    run, lines, _ = chain(lambda name: press_ctrl_c())
    with no_ctrl_c_gets_out():
        assert run.run() is False
    assert lines == [
        "[1 of 3] run documents",
        "",
        "run all stopped at documents.",
        "Run datapipeline run all again to go on.",
    ]


def test_a_ctrl_c_that_a_stage_holds_back_still_ends_the_run():
    """The index finishes when Ctrl+C comes while it tidies up."""

    def stage(name):
        if name == "index":
            try:
                press_ctrl_c()
            except KeyboardInterrupt:
                lines.append("The search index is ready.")
        return True

    run, lines, _ = chain(stage)
    with no_ctrl_c_gets_out():
        assert run.run() is False
    assert lines[1:] == [
        "",
        "[2 of 3] run index",
        "The search index is ready.",
        "",
        "run all stopped at market. The 2 stages before it are done.",
        "Run datapipeline run all again to go on.",
    ]


def test_a_crash_shows_its_traceback_and_then_the_last_lines(capsys):
    def stage(name):
        raise RuntimeError("the store went away")

    run, lines, _ = chain(stage)
    assert run.run() is False
    assert "RuntimeError: the store went away" in capsys.readouterr().err
    assert lines[-2:] == [
        "run all stopped at documents.",
        "Run datapipeline run all again to go on.",
    ]


def test_ctrl_c_works_as_before_after_the_run():
    before = signal.getsignal(signal.SIGINT)
    chain(lambda name: True)[0].run()
    assert signal.getsignal(signal.SIGINT) is before


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0.2, "1 second"),
        (42, "42 seconds"),
        (59.4, "59 seconds"),
        (59.6, "1 minute"),
        (180, "3 minutes"),
        (3599, "1 hour"),
        (3900, "1 hour 5 minutes"),
        (7260, "2 hours 1 minute"),
    ],
)
def test_the_time_as_words(seconds, expected):
    assert time_words(seconds) == expected


@pytest.fixture
def stages(monkeypatch):
    """Every stage's function gives its name away. `bad` holds the ones that fail."""
    ran, bad = [], set()
    functions = {
        "collect": "collect",
        "scrape": "scrape",
        "documents": "read_documents",
        "scans": "read_scans",
        "images": "read_images",
        "audio": "read_audio",
        "video": "read_video",
        "archive": "archive",
        "reread": "reread",
        "clean": "clean",
        "index": "index",
        "market": "show_market",
    }

    def stand_in(name, *_, **__):
        ran.append(name)
        return 1 if name in bad else 0

    for name, function in functions.items():
        monkeypatch.setattr(cli, function, functools.partial(stand_in, name))
    monkeypatch.setattr(cli, "load_settings", dict)

    def ready(values, *, sites):
        ran.append(f"check with sites {sites}")
        return True

    monkeypatch.setattr(cli, "all_ready", ready)
    return ran, bad


def test_run_all_calls_no_site(stages, capsys):
    ran, _ = stages
    assert cli.main(["run", "all"]) == 0
    assert ran == ["check with sites False", *LOCAL]
    assert "[10 of 10] run market" in capsys.readouterr().out


def test_collect_puts_the_sweep_and_the_crawl_in_front(stages, capsys):
    ran, _ = stages
    assert cli.main(["run", "all", "--collect"]) == 0
    assert ran == ["check with sites True", "collect", "scrape", *LOCAL]
    assert "All 12 stages are done." in capsys.readouterr().out


def test_the_exit_code_is_1_when_a_stage_fails(stages):
    ran, bad = stages
    bad.add("clean")
    assert cli.main(["run", "all"]) == 1
    assert ran[-1] == "clean"


@pytest.mark.parametrize(
    ("arguments", "line"),
    [
        (["clean", "--collect"], "--collect only goes with run all."),
        (["all", "--fresh"], "--fresh only goes with run index."),
        (["all", "--country", "de"], "--country only goes with run market."),
        (["all", "--folder", "x"], "--folder only goes with run documents and run scans."),
    ],
)
def test_options_that_dont_go_together(arguments, line, capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["run", *arguments])
    assert exit_info.value.code == 2
    assert line in capsys.readouterr().err


class Opened:
    """A store that answers. It notes whether its connection was closed."""

    def __init__(self):
        self.connection = self
        self.closed = False

    def close(self):
        self.closed = True


@pytest.fixture
def check(monkeypatch):
    """The check with every file in place and every store answering."""
    opened = Opened()
    monkeypatch.setattr(cli, "missing_files", lambda values, project: [])
    for name in ("open_store", "open_tables", "open_archive"):
        monkeypatch.setattr(cli, name, lambda settings: opened)

    class Counter:
        full = None

        def __init__(self, store, client, limit):
            assert client is None

        def no_room(self):
            return self.full

    monkeypatch.setattr(cli, "Collector", Counter)
    return monkeypatch, opened, Counter


def test_the_check_passes_without_adzunas_settings(check, capsys):
    assert cli.all_ready(KEYS, sites=False) is True
    assert capsys.readouterr().err == ""
    assert check[1].closed


def test_collect_needs_adzunas_settings(check, capsys):
    assert cli.all_ready(KEYS, sites=True) is False
    assert capsys.readouterr().err == "".join(
        f"{name} is empty. Copy .env.example to .env and fill it in.\n"
        for name in ("ADZUNA_APP_ID", "ADZUNA_APP_KEY", "ADZUNA_MONTHLY_CALLS")
    )


def test_a_monthly_limit_that_isnt_a_number(check, capsys):
    assert cli.all_ready({**KEYS, **ADZUNA, "ADZUNA_MONTHLY_CALLS": "many"}, sites=True) is False
    assert capsys.readouterr().err == "ADZUNA_MONTHLY_CALLS must be a whole number above 0.\n"


def test_a_month_without_room_for_the_sweep(check, capsys):
    _, _, counter = check
    counter.full = "This sweep needs 496 calls. The month has 300 left. Nothing was called."
    values = {**KEYS, **ADZUNA, "ADZUNA_MONTHLY_CALLS": "1500"}
    assert cli.all_ready(values, sites=True) is False
    assert capsys.readouterr().err == counter.full + "\n"
    # Without --collect the sweep doesn't matter.
    assert cli.all_ready(values, sites=False) is True


def test_every_empty_setting_is_named(check, capsys):
    check[0].setattr(cli, "open_store", pytest.fail)
    check[0].setattr(cli, "open_tables", pytest.fail)
    check[0].setattr(cli, "open_archive", pytest.fail)
    assert cli.all_ready({}, sites=False) is False
    assert [line.split()[0] for line in capsys.readouterr().err.splitlines()] == list(KEYS)


@pytest.mark.parametrize("name", ["open_store", "open_tables", "open_archive"])
def test_each_store_has_to_answer(check, name):
    check[0].setattr(cli, name, lambda settings: None)
    assert cli.all_ready(KEYS, sites=False) is False


def test_every_store_is_asked_after_a_problem(check):
    asked = []
    check[0].setattr(cli, "missing_files", lambda values, project: ["A file is missing."])
    for name in ("open_store", "open_tables", "open_archive"):
        check[0].setattr(cli, name, lambda settings, name=name: asked.append(name))
    assert cli.all_ready(KEYS, sites=False) is False
    assert asked == ["open_store", "open_tables", "open_archive"]


def test_stores_that_dont_answer_are_all_named(monkeypatch, capsys):
    # Nothing listens on port 1.
    monkeypatch.setattr(cli, "missing_files", lambda values, project: [])
    ports = {"MONGO_PORT": "1", "MYSQL_PORT": "1", "ARCHIVE_PORT": "1"}
    assert cli.all_ready({**KEYS, **ports}, sites=False) is False
    assert capsys.readouterr().err == (
        "MongoDB isn't answering on 127.0.0.1:1. Start it with docker compose up -d.\n"
        "MySQL isn't answering on 127.0.0.1:1. Start it with docker compose up -d.\n"
        "The archive isn't answering on 127.0.0.1:1. Start it with docker compose up -d.\n"
    )


def test_every_missing_file_is_named(tmp_path):
    (tmp_path / "media").mkdir()
    shutil.copy(ROOT / "media" / "manifest.toml", tmp_path / "media")
    values = {"TESSERACT_CMD": str(tmp_path / "tesseract.exe")}
    starts = [problem.split(":")[0] for problem in cli.missing_files(values, tmp_path)]
    assert starts == [
        "samples/documents doesn't exist. Nothing was read.",
        "samples/scans doesn't exist. Nothing was read.",
        # The rest of this line is a path. It can hold a colon.
        next(start for start in starts if start.startswith("Tesseract didn't answer at ")),
        "7 listed photos aren't in media/images",
        "4 listed audio files aren't in media/audio",
        "4 listed films aren't in media/video",
        "The whisper.cpp model isn't in models/",
        "2 search files aren't in models/",
    ]


def test_the_packs_of_the_sample_scans_are_checked(tmp_path, monkeypatch):
    (tmp_path / "media").mkdir()
    shutil.copy(ROOT / "media" / "manifest.toml", tmp_path / "media")
    shutil.copytree(ROOT / "samples", tmp_path / "samples")
    monkeypatch.setattr(cli.ocr, "tesseract_answers", lambda command: True)
    problems = cli.missing_files({"TESSERACT_CMD": "made-up"}, tmp_path)
    assert problems[0] == (
        "tessdata/ is missing the deu, eng, fra, ita, nld and pol packs. "
        "uv run python scripts/get_tessdata.py fetches the packs."
    )


def test_without_tesseract_on_path_the_check_says_so(tmp_path, monkeypatch):
    (tmp_path / "media").mkdir()
    shutil.copy(ROOT / "media" / "manifest.toml", tmp_path / "media")
    monkeypatch.setattr("datapipeline.config.shutil.which", lambda name: None)
    assert "Tesseract wasn't found. Put it on PATH or set TESSERACT_CMD in .env." in (
        cli.missing_files({}, tmp_path)
    )
