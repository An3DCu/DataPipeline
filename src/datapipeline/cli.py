"""The `datapipeline` command and its stages."""

import argparse
import functools
import sys
from pathlib import Path

import pymysql
from botocore.exceptions import BotoCoreError, ClientError
from pymongo.errors import ConnectionFailure, OperationFailure

from datapipeline import __version__
from datapipeline.analytics.clean_ads import CleanAds
from datapipeline.build_index import Indexer
from datapipeline.build_tables import Cleaner
from datapipeline.collect import Collector
from datapipeline.config import (
    COUNTRIES,
    SAMPLE_DOCUMENTS,
    SAMPLE_SCANS,
    TESSDATA,
    ArchiveSettings,
    BadSetting,
    MissingSetting,
    MongoSettings,
    MySQLSettings,
    adzuna_keys,
    archive_settings,
    empty_line,
    load_settings,
    mongo_settings,
    monthly_call_limit,
    mysql_settings,
    project_folder,
    tesseract_command,
)
from datapipeline.fill_archive import Archiver
from datapipeline.media import FOLDERS, MANIFEST, Entry, read_manifest
from datapipeline.raw import s3
from datapipeline.raw.mongo import RawStore, connect
from datapipeline.read_audio import AudioReader, model_problem
from datapipeline.read_audio import missing_line as missing_audio
from datapipeline.read_documents import DocumentReader
from datapipeline.read_documents import folder_problem as documents_problem
from datapipeline.read_images import ImageReader
from datapipeline.read_images import missing_line as missing_photos
from datapipeline.read_scans import ScanReader, packs_of
from datapipeline.read_scans import folder_problem as scans_problem
from datapipeline.read_video import VideoReader
from datapipeline.read_video import missing_line as missing_films
from datapipeline.reread import Rereader
from datapipeline.run_all import LOCAL, SITES, RunAll
from datapipeline.runs import COMPLETE
from datapipeline.scrape import Scraper
from datapipeline.search.index import IndexFolder
from datapipeline.search.model import Model, files_problem, model_entries, model_name
from datapipeline.show_market import Market
from datapipeline.show_search import Search
from datapipeline.sources import audio, ocr
from datapipeline.sources.adzuna import AdzunaClient
from datapipeline.tables import mysql
from datapipeline.web.ads import AdReader
from datapipeline.web.app import create_app
from datapipeline.web.market import MarketReader
from datapipeline.web.search import Searcher
from datapipeline.web.server import HOST, PORT, PortProblem, listen, port_number
from datapipeline.web.server import serve as run_server
from datapipeline.web.views import Views, sample_hashes

STAGES = (
    "collect",
    "scrape",
    "documents",
    "scans",
    "images",
    "audio",
    "video",
    "reread",
    "clean",
    "market",
    "archive",
    "index",
)

# Git ignores this folder.
SEARCH = Path("data") / "search"

# The code MongoDB answers with when a password is wrong.
AUTHENTICATION_FAILED = 18
# MySQL answers with this code when a password is wrong.
ACCESS_DENIED = 1045
# The archive answers with one of these when a key is wrong.
WRONG_KEYS = ("InvalidAccessKeyId", "SignatureDoesNotMatch", "AccessDenied")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="datapipeline",
        description="Collects job ads and keeps the trail of every ad.",
    )
    parser.add_argument("--version", action="version", version=f"datapipeline {__version__}")
    commands = parser.add_subparsers(dest="command")
    about = "Runs one stage of the pipeline or all of them."
    run = commands.add_parser("run", help=about, description=about)
    run.add_argument("stage", choices=(*STAGES, "all"))
    run.add_argument("--folder", help="The folder run documents or run scans reads.")
    run.add_argument("--country", choices=COUNTRIES, help="The country run market shows.")
    run.add_argument("--fresh", action="store_true", help="Makes run index embed every text again.")
    run.add_argument(
        "--collect",
        action="store_true",
        help="Makes run all sweep Adzuna and crawl Working Nomads first.",
    )
    about = "Searches the job ads, films and photos."
    finder = commands.add_parser("search", help=about, description=about)
    finder.add_argument("words", nargs="*", help="What to search for.")
    finder.add_argument(
        "--older", action="store_true", help="Adds the ads that the newest runs didn't see."
    )
    about = "Serves the page and the same data as JSON."
    server = commands.add_parser("serve", help=about, description=about)
    server.add_argument(
        "--port",
        type=port_number,
        default=PORT,
        help=f"The port the server uses. It's {PORT} without this.",
    )
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "search":
        return search(load_settings(), " ".join(args.words), older=args.older)
    if args.command == "serve":
        return serve(load_settings(), args.port)
    if args.folder is not None and args.stage not in ("documents", "scans"):
        run.error("--folder only goes with run documents and run scans.")
    if args.country is not None and args.stage != "market":
        run.error("--country only goes with run market.")
    if args.fresh and args.stage != "index":
        run.error("--fresh only goes with run index.")
    if args.collect and args.stage != "all":
        run.error("--collect only goes with run all.")
    if args.stage == "all":
        return run_all(load_settings(), sites=args.collect)
    return run_stage(
        args.stage, load_settings(), folder=args.folder, country=args.country, fresh=args.fresh
    )


def run_stage(
    name: str,
    values: dict[str, str],
    *,
    folder: str | None = None,
    country: str | None = None,
    fresh: bool = False,
) -> int:
    """One stage by its name."""
    if name == "scrape":
        return scrape(values)
    if name == "documents":
        return read_documents(values, folder)
    if name == "scans":
        return read_scans(values, folder)
    if name == "images":
        return read_images(values)
    if name == "audio":
        return read_audio(values)
    if name == "video":
        return read_video(values)
    if name == "reread":
        return reread(values)
    if name == "clean":
        return clean(values)
    if name == "market":
        return show_market(values, country)
    if name == "archive":
        return archive(values)
    if name == "index":
        return index(values, fresh=fresh)
    return collect(values)


def run_all(values: dict[str, str], *, sites: bool) -> int:
    """`run all`. sites is True with --collect."""
    chain = RunAll(
        (*SITES, *LOCAL) if sites else LOCAL,
        lambda name: run_stage(name, values) == 0,
        lambda: all_ready(values, sites=sites),
        out=functools.partial(print, flush=True),
    )
    return 0 if chain.run() else 1


def all_ready(values: dict[str, str], *, sites: bool) -> bool:
    """Whether every stage of run all can start. Each missing thing gets its line.

    No site is called. Edge and robots.txt are checked when the crawl starts.
    """
    needed = [
        "MONGO_APP_PASSWORD",
        "MYSQL_APP_PASSWORD",
        "ARCHIVE_ACCESS_KEY",
        "ARCHIVE_SECRET_KEY",
    ]
    if sites:
        needed = ["ADZUNA_APP_ID", "ADZUNA_APP_KEY", "ADZUNA_MONTHLY_CALLS", *needed]
    empty = {name for name in needed if not values.get(name, "").strip()}
    problems = [empty_line(name) for name in needed if name in empty]
    limit = None
    if sites and "ADZUNA_MONTHLY_CALLS" not in empty:
        try:
            limit = monthly_call_limit(values)
        except BadSetting as problem:
            problems.append(str(problem))
    problems += missing_files(values, project_folder() or Path.cwd())
    for line in problems:
        print(line, file=sys.stderr)

    ready = not problems
    if "MONGO_APP_PASSWORD" not in empty:
        store = open_store(mongo_settings(values))
        ready = ready and store is not None
        if store is not None and limit is not None:
            # The client isn't used. Counting the calls needs none.
            full = Collector(store, None, limit).no_room()
            if full is not None:
                print(full, file=sys.stderr)
                ready = False
    if "MYSQL_APP_PASSWORD" not in empty:
        tables = open_tables(mysql_settings(values))
        if tables is None:
            ready = False
        else:
            tables.connection.close()
    if not empty & {"ARCHIVE_ACCESS_KEY", "ARCHIVE_SECRET_KEY"}:
        ready = open_archive(archive_settings(values)) is not None and ready
    return ready


def missing_files(values: dict[str, str], project: Path) -> list[str]:
    """A line for each file, folder or program that a stage of run all would miss."""
    entries = read_manifest(project / MANIFEST)
    scans = project / SAMPLE_SCANS
    problems = [
        documents_problem(project / SAMPLE_DOCUMENTS, SAMPLE_DOCUMENTS.as_posix()),
        scans_problem(scans, SAMPLE_SCANS.as_posix()),
    ]
    try:
        problems.append(tesseract_problem(values, tesseract_command(values)))
    except MissingSetting as problem:
        problems.append(str(problem))
    if scans.is_dir():
        readable = [path for path in scans.iterdir() if path.suffix.lower() in ocr.KINDS]
        problems.append(missing_packs(project / TESSDATA, packs_of(readable)))
    for kind, line in (
        ("image", missing_photos),
        ("audio", missing_audio),
        ("video", missing_films),
    ):
        folder = FOLDERS[kind]
        names = [entry.name for entry in entries if entry.kind == kind]
        missing = sorted(name for name in names if not (project / folder / name).is_file())
        problems.append(line(missing, folder.as_posix()) if missing else None)
    model, path, shown = whisper_model(entries, project)
    problems.append(model_problem(path, model, shown))
    problems.append(files_problem(project / FOLDERS["search"], model_entries(entries)))
    return [problem for problem in problems if problem is not None]


def whisper_model(entries: list[Entry], project: Path) -> tuple[Entry, Path, str]:
    """The whisper.cpp model's entry, its file and the file's name in the project."""
    model = next(entry for entry in entries if entry.kind == "model")
    folder = FOLDERS["model"]
    return model, project / folder / model.name, f"{folder.as_posix()}/{model.name}"


def collect(values: dict[str, str]) -> int:
    """`run collect`. Every setting is checked before MongoDB or Adzuna is reached."""
    try:
        keys = adzuna_keys(values)
        limit = monthly_call_limit(values)
        mongo = mongo_settings(values)
    except (MissingSetting, BadSetting) as problem:
        print(problem, file=sys.stderr)
        return 1
    store = open_store(mongo)
    if store is None:
        return 1
    out = functools.partial(print, flush=True)
    state = Collector(store, AdzunaClient(keys), limit, out=out).run()
    return 0 if state == COMPLETE else 1


def scrape(values: dict[str, str]) -> int:
    """`run scrape`. MongoDB is checked before the site is reached."""
    try:
        mongo = mongo_settings(values)
    except MissingSetting as problem:
        print(problem, file=sys.stderr)
        return 1
    store = open_store(mongo)
    if store is None:
        return 1
    out = functools.partial(print, flush=True)
    state = Scraper(store, out=out).run()
    return 0 if state == COMPLETE else 1


def read_documents(values: dict[str, str], folder: str | None) -> int:
    """`run documents`. It reads samples/documents unless --folder names another."""
    try:
        mongo = mongo_settings(values)
    except MissingSetting as problem:
        print(problem, file=sys.stderr)
        return 1
    store = open_store(mongo)
    if store is None:
        return 1
    if folder is None:
        path = (project_folder() or Path.cwd()) / SAMPLE_DOCUMENTS
        shown = SAMPLE_DOCUMENTS.as_posix()
    else:
        path, shown = Path(folder), folder
    out = functools.partial(print, flush=True)
    state = DocumentReader(store, path, shown, out=out).run()
    return 0 if state == COMPLETE else 1


def read_scans(values: dict[str, str], folder: str | None) -> int:
    """`run scans`. It reads samples/scans unless --folder names another.

    Tesseract and the packs the files need are checked before a run starts.
    """
    try:
        mongo = mongo_settings(values)
        command = tesseract_command(values)
    except MissingSetting as problem:
        print(problem, file=sys.stderr)
        return 1
    project = project_folder() or Path.cwd()
    tessdata = project / TESSDATA
    ocr.use_tesseract(command, tessdata)
    if folder is None:
        path, shown = project / SAMPLE_SCANS, SAMPLE_SCANS.as_posix()
    else:
        path, shown = Path(folder), folder

    def ready(packs: set[str]) -> str | None:
        return tesseract_problem(values, command) or missing_packs(tessdata, packs)

    store = open_store(mongo)
    if store is None:
        return 1
    out = functools.partial(print, flush=True)
    state = ScanReader(store, path, shown, ocr.tesseract_page, ready=ready, out=out).run()
    return 0 if state == COMPLETE else 1


def read_images(values: dict[str, str]) -> int:
    """`run images`. It reads the manifest's photos in media/images."""
    try:
        mongo = mongo_settings(values)
    except MissingSetting as problem:
        print(problem, file=sys.stderr)
        return 1
    project = project_folder() or Path.cwd()
    entries = read_manifest(project / MANIFEST)
    store = open_store(mongo)
    if store is None:
        return 1
    out = functools.partial(print, flush=True)
    folder = FOLDERS["image"]
    state = ImageReader(store, project / folder, folder.as_posix(), entries, out=out).run()
    return 0 if state == COMPLETE else 1


def read_audio(values: dict[str, str]) -> int:
    """`run audio`. The model is checked before a run starts. Then the MP3s are transcribed."""
    try:
        mongo = mongo_settings(values)
    except MissingSetting as problem:
        print(problem, file=sys.stderr)
        return 1
    project = project_folder() or Path.cwd()
    entries = read_manifest(project / MANIFEST)
    model, model_path, shown_model = whisper_model(entries, project)
    store = open_store(mongo)
    if store is None:
        return 1
    out = functools.partial(print, flush=True)
    folder = FOLDERS["audio"]
    state = AudioReader(
        store,
        project / folder,
        folder.as_posix(),
        entries,
        lambda: audio.Whisper(model_path),
        out=out,
        ready=lambda: model_problem(model_path, model, shown_model),
    ).run()
    return 0 if state == COMPLETE else 1


def read_video(values: dict[str, str]) -> int:
    """`run video`. The model is checked before a run starts. Then each film's frames are taken
    and its soundtrack transcribed.
    """
    try:
        mongo = mongo_settings(values)
    except MissingSetting as problem:
        print(problem, file=sys.stderr)
        return 1
    project = project_folder() or Path.cwd()
    entries = read_manifest(project / MANIFEST)
    model, model_path, shown_model = whisper_model(entries, project)
    store = open_store(mongo)
    if store is None:
        return 1
    out = functools.partial(print, flush=True)
    folder = FOLDERS["video"]
    state = VideoReader(
        store,
        project / folder,
        folder.as_posix(),
        entries,
        lambda: audio.Whisper(model_path),
        out=out,
        ready=lambda: model_problem(model_path, model, shown_model),
    ).run()
    return 0 if state == COMPLETE else 1


def reread(values: dict[str, str]) -> int:
    """`run reread`. It reads the raw store only."""
    try:
        mongo = mongo_settings(values)
    except MissingSetting as problem:
        print(problem, file=sys.stderr)
        return 1
    store = open_store(mongo)
    if store is None:
        return 1
    out = functools.partial(print, flush=True)
    state = Rereader(store, out=out).run()
    return 0 if state == COMPLETE else 1


def clean(values: dict[str, str]) -> int:
    """`run clean`. It reads the raw store and rebuilds the clean tables and clean.ads."""
    try:
        mongo = mongo_settings(values)
        settings = mysql_settings(values)
    except MissingSetting as problem:
        print(problem, file=sys.stderr)
        return 1
    store = open_store(mongo)
    if store is None:
        return 1
    tables = open_tables(settings)
    if tables is None:
        return 1
    out = functools.partial(print, flush=True)
    done = Cleaner(store, tables, CleanAds(store.ads.database), out=out).run()
    return 0 if done else 1


def show_market(values: dict[str, str], country: str | None) -> int:
    """`run market`. It reads clean.ads and the raw pages in MongoDB."""
    try:
        mongo = mongo_settings(values)
    except MissingSetting as problem:
        print(problem, file=sys.stderr)
        return 1
    store = open_store(mongo)
    if store is None:
        return 1
    out = functools.partial(print, flush=True)
    return 0 if Market(store, CleanAds(store.ads.database), out=out).run(country) else 1


def archive(values: dict[str, str]) -> int:
    """`run archive`. It reads the raw store and copies its pages and files."""
    try:
        mongo = mongo_settings(values)
        settings = archive_settings(values)
    except MissingSetting as problem:
        print(problem, file=sys.stderr)
        return 1
    store = open_store(mongo)
    if store is None:
        return 1
    place = open_archive(settings)
    if place is None:
        return 1
    return 0 if Archiver(store, place, out=functools.partial(print, flush=True)).run() else 1


def tesseract_problem(values: dict[str, str], command: str) -> str | None:
    """The words when Tesseract doesn't answer. None when it does."""
    if ocr.tesseract_answers(command):
        return None
    if values.get("TESSERACT_CMD", "").strip():
        return f"Tesseract didn't answer at {command}. Check TESSERACT_CMD in .env."
    return "Tesseract wasn't found. Put it on PATH or set TESSERACT_CMD in .env."


def missing_packs(tessdata: Path, packs: set[str]) -> str | None:
    """The line naming every pack tessdata/ lacks. None when all of them are there."""
    missing = sorted(pack for pack in packs if not (tessdata / f"{pack}.traineddata").is_file())
    if not missing:
        return None
    if len(missing) == 1:
        named = f"the {missing[0]} pack"
    else:
        named = f"the {', '.join(missing[:-1])} and {missing[-1]} packs"
    return f"tessdata/ is missing {named}. uv run python scripts/get_tessdata.py fetches the packs."


def index(values: dict[str, str], *, fresh: bool) -> int:
    """`run index`. The model's files are checked before MongoDB is reached."""
    try:
        mongo = mongo_settings(values)
    except MissingSetting as problem:
        print(problem, file=sys.stderr)
        return 1
    project = project_folder() or Path.cwd()
    models = project / FOLDERS["search"]
    entries = model_entries(read_manifest(project / MANIFEST))
    problem = files_problem(models, entries)
    if problem:
        print(problem, file=sys.stderr)
        return 1
    store = open_store(mongo)
    if store is None:
        return 1
    clean_ads, folder = CleanAds(store.ads.database), IndexFolder(project / SEARCH)
    out = functools.partial(print, flush=True)
    indexer = Indexer(store, clean_ads, folder, Model(models, entries), out=out)
    return 0 if indexer.run(fresh=fresh) else 1


def search(values: dict[str, str], words: str, *, older: bool) -> int:
    """`search`. It reads the index on disk and asks MongoDB if the index still fits."""
    try:
        mongo = mongo_settings(values)
    except MissingSetting as problem:
        print(problem, file=sys.stderr)
        return 1
    project = project_folder() or Path.cwd()
    models = project / FOLDERS["search"]
    entries = model_entries(read_manifest(project / MANIFEST))
    problem = files_problem(models, entries)
    if problem:
        print(problem, file=sys.stderr)
        return 1
    store = open_store(mongo)
    if store is None:
        return 1
    # An ad can hold a letter that the terminal can't show.
    sys.stdout.reconfigure(errors="replace")
    finder = Search(
        store,
        CleanAds(store.ads.database),
        IndexFolder(project / SEARCH),
        model_name(entries),
        lambda: Model(models, entries),
    )
    return 0 if finder.run(words, older=older) else 1


def serve(values: dict[str, str], port: int) -> int:
    """`serve`. The stores, the model's files and the port are checked before it starts."""
    try:
        mongo = mongo_settings(values)
        settings = mysql_settings(values)
    except MissingSetting as problem:
        print(problem, file=sys.stderr)
        return 1
    project = project_folder() or Path.cwd()
    models = project / FOLDERS["search"]
    entries = model_entries(read_manifest(project / MANIFEST))
    problem = files_problem(models, entries)
    if problem:
        print(problem, file=sys.stderr)
        return 1
    store = open_store(mongo)
    if store is None:
        return 1
    tables = open_tables(settings)
    if tables is None:
        return 1
    tables.connection.close()
    try:
        taken = listen(port)
    except PortProblem as problem:
        print(problem, file=sys.stderr)
        return 1
    clean_ads = CleanAds(store.ads.database)
    searcher = Searcher(store, clean_ads, IndexFolder(project / SEARCH), Model(models, entries))
    ads = AdReader(store, clean_ads, lambda: mysql.CleanTables(mysql.connect(settings)))
    samples = sample_hashes([project / SAMPLE_DOCUMENTS, project / SAMPLE_SCANS])
    views = Views(store, clean_ads, samples)
    app = create_app(searcher, MarketReader(store, clean_ads), ads, views)
    print(f"The page is at http://{HOST}:{port}. Ctrl+C stops it.", flush=True)
    try:
        run_server(app, taken)
    finally:
        searcher.close()
    return 0


def open_store(mongo: MongoSettings) -> RawStore | None:
    """The raw store once MongoDB answers. None after saying why it can't be reached."""
    db = connect(mongo)
    try:
        db.command("ping")
    except ConnectionFailure:
        print(
            f"MongoDB isn't answering on {mongo.host}:{mongo.port}. "
            "Start it with docker compose up -d.",
            file=sys.stderr,
        )
        return None
    except OperationFailure as problem:
        if problem.code != AUTHENTICATION_FAILED:
            raise
        print(
            "MongoDB turned the app account down. Check MONGO_APP_PASSWORD in .env.",
            file=sys.stderr,
        )
        return None
    store = RawStore(db)
    store.ensure_indexes()
    return store


def open_tables(settings: MySQLSettings) -> mysql.CleanTables | None:
    """The clean tables once MySQL answers. None after saying why it can't be reached."""
    try:
        return mysql.CleanTables(mysql.connect(settings))
    except pymysql.OperationalError as problem:
        if problem.args[0] == ACCESS_DENIED:
            print(
                "MySQL turned the app account down. Check MYSQL_APP_PASSWORD in .env.",
                file=sys.stderr,
            )
        elif problem.args[0] in mysql.NO_ANSWER:
            print(
                f"MySQL isn't answering on {settings.host}:{settings.port}. "
                "Start it with docker compose up -d.",
                file=sys.stderr,
            )
        else:
            raise
        return None


def open_archive(settings: ArchiveSettings) -> s3.Archive | None:
    """The archive once it answers. None after saying why it can't be reached."""
    client = s3.connect(settings)
    try:
        client.list_buckets()
    except BotoCoreError:
        print(
            f"The archive isn't answering on {settings.host}:{settings.port}. "
            "Start it with docker compose up -d.",
            file=sys.stderr,
        )
        return None
    except ClientError as problem:
        if problem.response["Error"]["Code"] not in WRONG_KEYS:
            raise
        print(
            "The archive turned the keys down. "
            "Check ARCHIVE_ACCESS_KEY and ARCHIVE_SECRET_KEY in .env.",
            file=sys.stderr,
        )
        return None
    return s3.Archive(client)
