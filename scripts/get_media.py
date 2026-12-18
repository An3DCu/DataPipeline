"""Fetches the media files and the whisper.cpp model listed in media/manifest.toml.

Each file is checked against the sha1 its source lists and the sha256 in the manifest.
A file already in place with both hashes right is kept.
Git ignores the fetched files in media/ and models/.
`uv run python scripts/get_media.py` fetches them all. `--kind image` fetches the photos only.
"""

import argparse
import functools
import sys
from pathlib import Path

from datapipeline.media import KINDS, MANIFEST, Fetcher, read_manifest

ROOT = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="get_media.py",
        description="Fetches the media files and the whisper.cpp model listed in "
        "media/manifest.toml.",
    )
    parser.add_argument("--kind", choices=KINDS, help="Fetches only this kind of file.")
    args = parser.parse_args(argv)
    kinds = KINDS if args.kind is None else (args.kind,)
    out = functools.partial(print, flush=True)
    return Fetcher(ROOT, out=out).run(read_manifest(ROOT / MANIFEST), kinds)


if __name__ == "__main__":
    sys.exit(main())
