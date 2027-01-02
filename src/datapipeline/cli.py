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
    load_settings,
    mongo_settings,
    monthly_call_limit,
    mysql_settings,
    project_folder,
    tesseract_command,
)
from datapipeline.fill_archive import Archiver
from datapipeline.media import FOLDERS, MANIFEST, read_manifest
from datapipeline.raw import s3
from datapipeline.raw.mongo import RawStore, connect
from datapipeline.read_audio import AudioReader, model_problem
from datapipeline.read_documents import DocumentReader
from datapipeline.read_images import ImageReader
from datapipeline.read_scans import ScanReader
from datapipeline.read_video import VideoReader
from datapipeline.reread import Rereader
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
    run = commands.add_parser(
        "run", help="Runs one stage of the pipeline.", description="Runs one stage of the pipeline."
    )
    run.add_argument("stage", choices=STAGES)
    run.add_argument("--folder", help="The folder run documents or run scans reads.")
    run.add_argument("--country", choices=COUNTRIES, help="The country run market shows.")
    run.add_argument("--fresh", action="store_true", help="Makes run index embed every text again.")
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
    if args.stage == "scrape":
        return scrape(load_settings())
    if args.stage == "documents":
        return read_documents(load_settings(), args.folder)
    if args.stage == "scans":
        return read_scans(load_settings(), args.folder)
    if args.stage == "images":
        return read_images(load_settings())
    if args.stage == "audio":
        return read_audio(load_settings())
    if args.stage == "video":
        return read_video(load_settings())
    if args.stage == "reread":
        return reread(load_settings())
    if args.stage == "clean":
        return clean(load_settings())
    if args.stage == "market":
        return show_market(load_settings(), args.country)
    if args.stage == "archive":
        return archive(load_settings())
    if args.stage == "index":
        return index(load_settings(), fresh=args.fresh)
    return collect(load_settings())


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
        if not ocr.tesseract_answers(command):
            if values.get("TESSERACT_CMD", "").strip():
                return f"Tesseract didn't answer at {command}. Check TESSERACT_CMD in .env."
            return "Tesseract wasn't found. Put it on PATH or set TESSERACT_CMD in .env."
        return missing_packs(tessdata, packs)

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
    model = next(entry for entry in entries if entry.kind == "model")
    model_path = project / FOLDERS["model"] / model.name
    shown_model = f"{FOLDERS['model'].as_posix()}/{model.name}"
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
    model = next(entry for entry in entries if entry.kind == "model")
    model_path = project / FOLDERS["model"] / model.name
    shown_model = f"{FOLDERS['model'].as_posix()}/{model.name}"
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
