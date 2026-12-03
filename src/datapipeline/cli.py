"""The `datapipeline` command. The stages arrive with the issues that build them."""

import argparse

from datapipeline import __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="datapipeline",
        description="Collects job ads and keeps the trail of every ad.",
    )
    parser.add_argument("--version", action="version", version=f"datapipeline {__version__}")
    parser.parse_args(argv)
    parser.print_help()
    return 0
