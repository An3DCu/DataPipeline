"""Settings in one place. They hold the countries, their currencies and the database connection."""

import os
import shutil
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

# Every country has the same 30 category tags. These three cut across the others.
SKIPPED_CATEGORIES = ("graduate-jobs", "part-time-jobs", "unknown")
CATEGORIES = (
    "accounting-finance-jobs",
    "admin-jobs",
    "charity-voluntary-jobs",
    "consultancy-jobs",
    "creative-design-jobs",
    "customer-services-jobs",
    "domestic-help-cleaning-jobs",
    "energy-oil-gas-jobs",
    "engineering-jobs",
    "healthcare-nursing-jobs",
    "hospitality-catering-jobs",
    "hr-jobs",
    "it-jobs",
    "legal-jobs",
    "logistics-warehouse-jobs",
    "maintenance-jobs",
    "manufacturing-jobs",
    "other-general-jobs",
    "pr-advertising-marketing-jobs",
    "property-jobs",
    "retail-jobs",
    "sales-jobs",
    "scientific-qa-jobs",
    "social-work-jobs",
    "teaching-jobs",
    "trade-construction-jobs",
    "travel-jobs",
)
# The scraper names itself to every site. robots.txt groups are matched on SCRAPER_NAME.
SCRAPER_NAME = "DataPipeline"
SCRAPER_USER_AGENT = "DataPipeline/0.3 (+https://github.com/An3DCu/DataPipeline)"

IT_CATEGORY = "it-jobs"
IT_PAGES = 10
PAGES = 2
RESULTS_PER_PAGE = 50

# A place that names one of the 8 countries gets its code. The whole name has to match.
COUNTRY_NAMES = {
    "germany": "de",
    "deutschland": "de",
    "austria": "at",
    "österreich": "at",
    "netherlands": "nl",
    "the netherlands": "nl",
    "nederland": "nl",
    "united kingdom": "gb",
    "uk": "gb",
    "great britain": "gb",
    "france": "fr",
    "poland": "pl",
    "polska": "pl",
    "italy": "it",
    "italia": "it",
    "united states": "us",
    "usa": "us",
    "us": "us",
}

# The documents stage reads this folder unless it's told another.
SAMPLE_DOCUMENTS = Path("samples") / "documents"
# The scans stage reads this folder unless it's told another.
SAMPLE_SCANS = Path("samples") / "scans"
# Tesseract's language packs. scripts/get_tessdata.py fetches them. Git ignores the folder.
TESSDATA = Path("tessdata")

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


def project_folder(start: Path | None = None) -> Path | None:
    """The nearest folder up from the start folder that holds pyproject.toml."""
    folder = (start or Path.cwd()).resolve()
    for candidate in (folder, *folder.parents):
        if (candidate / "pyproject.toml").is_file():
            return candidate
    return None


def find_env_file(start: Path | None = None) -> Path | None:
    """The .env next to the nearest pyproject.toml.

    The search starts in the start folder and goes up. A .env anywhere else is never used.
    """
    project = project_folder(start)
    if project is None:
        return None
    env = project / ".env"
    return env if env.is_file() else None


SETTING_NAMES = (
    "ARCHIVE_ACCESS_KEY",
    "ARCHIVE_SECRET_KEY",
    "ARCHIVE_PORT",
    "ADZUNA_APP_ID",
    "ADZUNA_APP_KEY",
    "ADZUNA_MONTHLY_CALLS",
    "MONGO_APP_PASSWORD",
    "MONGO_PORT",
    "MYSQL_APP_PASSWORD",
    "MYSQL_PORT",
    "TESSERACT_CMD",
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


@dataclass(frozen=True)
class AdzunaKeys:
    app_id: str
    app_key: str

    def __repr__(self) -> str:
        # Neither value reaches a log, an error or a traceback.
        return "AdzunaKeys(app_id=..., app_key=...)"


def adzuna_keys(values: dict[str, str]) -> AdzunaKeys:
    """The account's id and key. An empty one stops the run before any call."""
    for name in ("ADZUNA_APP_ID", "ADZUNA_APP_KEY"):
        if not values.get(name, "").strip():
            raise MissingSetting(f"{name} is empty. Copy .env.example to .env and fill it in.")
    return AdzunaKeys(values["ADZUNA_APP_ID"].strip(), values["ADZUNA_APP_KEY"].strip())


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


@dataclass(frozen=True)
class MySQLSettings:
    host: str
    port: int
    user: str
    password: str
    database: str

    def __repr__(self) -> str:
        # The password never reaches a log, an error or a traceback.
        return (
            f"MySQLSettings(host={self.host!r}, port={self.port}, user={self.user!r}, "
            f"database={self.database!r})"
        )


def mysql_settings(values: dict[str, str]) -> MySQLSettings:
    password = values.get("MYSQL_APP_PASSWORD", "")
    if not password:
        raise MissingSetting(
            "MYSQL_APP_PASSWORD is empty. Copy .env.example to .env and fill it in."
        )
    return MySQLSettings(
        host="127.0.0.1",
        port=int(values.get("MYSQL_PORT") or 3307),
        user=APP_USER,
        password=password,
        database=DATABASE,
    )


@dataclass(frozen=True)
class ArchiveSettings:
    host: str
    port: int
    access_key: str
    secret_key: str

    def __repr__(self) -> str:
        # Neither key reaches a log, an error or a traceback.
        return f"ArchiveSettings(host={self.host!r}, port={self.port})"


def archive_settings(values: dict[str, str]) -> ArchiveSettings:
    for name in ("ARCHIVE_ACCESS_KEY", "ARCHIVE_SECRET_KEY"):
        if not values.get(name):
            raise MissingSetting(f"{name} is empty. Copy .env.example to .env and fill it in.")
    return ArchiveSettings(
        host="127.0.0.1",
        port=int(values.get("ARCHIVE_PORT") or 7071),
        access_key=values["ARCHIVE_ACCESS_KEY"],
        secret_key=values["ARCHIVE_SECRET_KEY"],
    )


def tesseract_command(values: dict[str, str]) -> str:
    """TESSERACT_CMD when it's set. Otherwise the tesseract found on PATH."""
    command = values.get("TESSERACT_CMD", "").strip()
    if command:
        return command
    found = shutil.which("tesseract")
    if found is None:
        raise MissingSetting("Tesseract wasn't found. Put it on PATH or set TESSERACT_CMD in .env.")
    return found
