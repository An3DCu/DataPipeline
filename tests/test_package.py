"""The package installs and answers with the version in pyproject.toml."""

import subprocess
import sys
import tomllib
from pathlib import Path

import datapipeline

PYPROJECT = Path(__file__).parents[1] / "pyproject.toml"


def test_version_matches_pyproject():
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]
    assert datapipeline.__version__ == project["version"]


def test_module_prints_its_version():
    result = subprocess.run(
        [sys.executable, "-m", "datapipeline", "--version"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == f"datapipeline {datapipeline.__version__}"
