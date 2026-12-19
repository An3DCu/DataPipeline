"""Fetches Tesseract's language packs for the six flyer languages into tessdata/.

The packs come from tesseract-ocr/tessdata_best at one pinned commit. They're under Apache-2.0.
A pack already in place with the right hash is kept. Git ignores the folder.
`uv run python scripts/get_tessdata.py` fetches them.
"""

import hashlib
import sys
from pathlib import Path

import requests

from datapipeline.media import TIMEOUT_SECONDS

COMMIT = "e12c65a915945e4c28e237a9b52bc4a8f39a0cec"
SOURCE = f"https://raw.githubusercontent.com/tesseract-ocr/tessdata_best/{COMMIT}"
OUT = Path(__file__).resolve().parents[1] / "tessdata"

# The SHA-256 of each pack at the pinned commit.
PACKS = {
    "eng": "8280aed0782fe27257a68ea10fe7ef324ca0f8d85bd2fd145d1c2b560bcb66ba",
    "deu": "8407331d6aa0229dc927685c01a7938fc5a641d1a9524f74838cdac599f0d06e",
    "nld": "92e7a1ad4bf8082e268de57c7823316ec024935702c6ed2a1e473b3a071aa733",
    "fra": "907743d98915c91a3906dfbf6e48b97598346698fe53aaa797e1a064ffcac913",
    "pol": "e80cc4cefbdface06e9223f43f089556b9dcf104020fbc0a200f6863c57d4405",
    "ita": "8df9c89176fb93f56bf4b2d4ede04c01c1f31d4b7697fbd76cc336df700f3f38",
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fetch(language: str, expected: str) -> str:
    """Makes sure one pack is in place. Returns what happened to it."""
    path = OUT / f"{language}.traineddata"
    if path.is_file() and sha256(path) == expected:
        return "already there"
    response = requests.get(f"{SOURCE}/{language}.traineddata", timeout=TIMEOUT_SECONDS)
    response.raise_for_status()
    if hashlib.sha256(response.content).hexdigest() != expected:
        raise SystemExit(f"{language}.traineddata didn't match its hash. Nothing was kept.")
    path.write_bytes(response.content)
    return "fetched"


def main() -> int:
    OUT.mkdir(exist_ok=True)
    for language, expected in PACKS.items():
        print(f"{language}.traineddata  {fetch(language, expected)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
