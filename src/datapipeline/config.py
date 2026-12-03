"""Settings in one place. They hold the countries, their currencies and the database connection."""

import os
from dataclasses import dataclass
from pathlib import Path

# The 8 Adzuna countries. Each maps to the currency its pay is quoted in.
CURRENCIES = {
    "de": "EUR",
    "at": "EUR",
    "nl": "EUR",
    "gb": "GBP",
    "fr": "EUR",
    "pl": "PLN",
    "it": "EUR",
    "us": "USD",
}
COUNTRIES = tuple(CURRENCIES)

DATABASE = "datapipeline"
APP_USER = "datapipeline"


def read_env_file(path: Path) -> dict[str, str]:
    """Reads KEY=value lines. Blank lines and lines starting with # are skipped.

    A value keeps everything after the first =. Matching quotes around it are removed.
    """
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def find_env_file(start: Path | None = None) -> Path | None:
    """The .env next to the nearest pyproject.toml.

    The search starts in the start folder and goes up. A .env anywhere else is never used.
    """
    folder = (start or Path.cwd()).resolve()
    for candidate in (folder, *folder.parents):
        if (candidate / "pyproject.toml").is_file():
            env = candidate / ".env"
            return env if env.is_file() else None
    return None


SETTING_NAMES = (
    "ADZUNA_APP_ID",
    "ADZUNA_APP_KEY",
    "ADZUNA_MONTHLY_CALLS",
    "MONGO_APP_PASSWORD",
    "MONGO_PORT",
    "MYSQL_APP_PASSWORD",
    "MYSQL_PORT",
)


def load_settings(start: Path | None = None) -> dict[str, str]:
    """The pipeline's settings from .env. A setting in the environment wins over .env."""
    path = find_env_file(start)
    values = read_env_file(path) if path else {}
    values.update({name: os.environ[name] for name in SETTING_NAMES if name in os.environ})
    return values


class MissingSetting(Exception):
    """A setting the pipeline needs isn't in .env or the environment."""


class BadSetting(Exception):
    """A setting holds a value the pipeline can't use."""


def monthly_call_limit(values: dict[str, str]) -> int:
    """How many Adzuna calls the account allows in a month."""
    raw = values.get("ADZUNA_MONTHLY_CALLS", "").strip()
    if not raw:
        raise MissingSetting(
            "ADZUNA_MONTHLY_CALLS is empty. Copy .env.example to .env and fill it in."
        )
    if not raw.isascii() or not raw.isdigit() or int(raw) < 1:
        raise BadSetting("ADZUNA_MONTHLY_CALLS must be a whole number above 0.")
    return int(raw)


@dataclass(frozen=True)
class MongoSettings:
    host: str
    port: int
    user: str
    password: str
    database: str

    def __repr__(self) -> str:
        # The password never reaches a log, an error or a traceback.
        return (
            f"MongoSettings(host={self.host!r}, port={self.port}, user={self.user!r}, "
            f"database={self.database!r})"
        )


def mongo_settings(values: dict[str, str]) -> MongoSettings:
    password = values.get("MONGO_APP_PASSWORD", "")
    if not password:
        raise MissingSetting(
            "MONGO_APP_PASSWORD is empty. Copy .env.example to .env and fill it in."
        )
    return MongoSettings(
        host="127.0.0.1",
        port=int(values.get("MONGO_PORT") or 27018),
        user=APP_USER,
        password=password,
        database=DATABASE,
    )
