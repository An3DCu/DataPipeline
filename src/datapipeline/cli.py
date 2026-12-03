"""The `datapipeline` command and its stages."""

import argparse
import functools
import sys

from pymongo.errors import ConnectionFailure, OperationFailure

from datapipeline import __version__
from datapipeline.collect import Collector
from datapipeline.config import (
    BadSetting,
    MissingSetting,
    MongoSettings,
    adzuna_keys,
    load_settings,
    mongo_settings,
    monthly_call_limit,
)
from datapipeline.raw.mongo import RawStore, connect
from datapipeline.runs import COMPLETE
from datapipeline.scrape import Scraper
from datapipeline.sources.adzuna import AdzunaClient

STAGES = ("collect", "scrape")

# The code MongoDB answers with when a password is wrong.
AUTHENTICATION_FAILED = 18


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
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.stage == "scrape":
        return scrape(load_settings())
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
