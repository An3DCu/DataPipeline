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
    adzuna_keys,
    load_settings,
    mongo_settings,
    monthly_call_limit,
)
from datapipeline.raw.mongo import RawStore, connect
from datapipeline.runs import COMPLETE
from datapipeline.sources.adzuna import AdzunaClient

STAGES = ("collect",)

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
    db = connect(mongo)
    try:
        db.command("ping")
    except ConnectionFailure:
        print(
            f"MongoDB isn't answering on {mongo.host}:{mongo.port}. "
            "Start it with docker compose up -d.",
            file=sys.stderr,
        )
        return 1
    except OperationFailure as problem:
        if problem.code != AUTHENTICATION_FAILED:
            raise
        print(
            "MongoDB turned the app account down. Check MONGO_APP_PASSWORD in .env.",
            file=sys.stderr,
        )
        return 1
    store = RawStore(db)
    store.ensure_indexes()
    out = functools.partial(print, flush=True)
    state = Collector(store, AdzunaClient(keys), limit, out=out).run()
    return 0 if state == COMPLETE else 1
