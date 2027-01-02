"""Loads the clean tables into MySQL.

New tables are filled beside the old ones. One statement then swaps their names. A rebuild that
fails before the swap leaves the old tables as they were.
"""

import contextlib
from collections.abc import Callable, Mapping, Sequence
from typing import NamedTuple

import pymysql
from pymysql.connections import Connection

from datapipeline.config import MySQLSettings
from datapipeline.tables.schema import TABLES

NEW = "_new"
OLD = "_old"
BATCH = 1000
# PyMySQL's codes for a server that can't be reached or drops the login.
NO_ANSWER = (2003, 2013)
# Where the clean ad's id stands in a row of ad_copies.
AD_ID = 1


class AlreadyRunning(Exception):
    """Another rebuild holds the lock."""


def connect(settings: MySQLSettings) -> Connection:
    """Opens the pipeline's database with the app account."""
    return pymysql.connect(
        host=settings.host,
        port=settings.port,
        user=settings.user,
        password=settings.password,
        database=settings.database,
        charset="utf8mb4",
        connect_timeout=3,
    )


class NewRows(NamedTuple):
    """What the new tables hold before the swap. MongoDB's copy is compared with it."""

    ads: Sequence[tuple]
    copies: Sequence[str]
    skills: Sequence[tuple[str, str]]


class CleanTables:
    """The tables' names start with `prefix`. The store tests use one of their own."""

    def __init__(self, connection: Connection, prefix: str = "") -> None:
        self.connection = connection
        self.prefix = prefix

    def _name(self, table: str, suffix: str = "") -> str:
        return f"`{self.prefix}{table}{suffix}`"

    def rebuild(
        self,
        rows: Mapping[str, Sequence[tuple]],
        before_swap: Callable[[NewRows], None] = lambda new: None,
        after_swap: Callable[[], None] = lambda: None,
    ) -> None:
        """Replaces all five tables. What a failed rebuild left behind goes first.

        `before_swap` can still stop the rebuild with an exception. `after_swap` can't undo it.
        Both run while no other rebuild can.
        """
        with self.connection.cursor() as cursor:
            lock = f"{self.connection.db.decode()}.{self.prefix}clean"
            cursor.execute("SELECT GET_LOCK(%s, 0)", (lock,))
            if cursor.fetchone() != (1,):
                raise AlreadyRunning
            try:
                self._drop(cursor, NEW)
                self._drop(cursor, OLD)
                for table in TABLES:
                    self._create(cursor, table)
                    self._fill(cursor, table, rows[table])
                self.connection.commit()
                before_swap(self._new_rows(cursor))
                self._swap(cursor)
            except BaseException:
                self._release(cursor, lock)
                raise
            # The new tables are in place. Nothing MySQL does from here on may count as a failure.
            try:
                after_swap()
            finally:
                with contextlib.suppress(pymysql.MySQLError, KeyboardInterrupt):
                    # The next rebuild drops an old table that stays.
                    self._drop(cursor, OLD)
                with contextlib.suppress(KeyboardInterrupt):
                    self._release(cursor, lock)

    def _read(self, query: str, value: str) -> tuple[tuple, ...]:
        with self.connection.cursor() as cursor:
            cursor.execute(query, (value,))
            return cursor.fetchall()

    def ad_of(self, raw_id: str) -> str | None:
        """The clean ad that a raw ad went into."""
        query = f"SELECT ad_id FROM {self._name('ad_copies')} WHERE raw_id = %s"  # noqa: S608
        return next((ad_id for (ad_id,) in self._read(query, raw_id)), None)

    def reason_of(self, raw_id: str) -> str | None:
        """Why a raw ad was dropped."""
        query = f"SELECT reason FROM {self._name('dropped_ads')} WHERE raw_id = %s"  # noqa: S608
        return next((reason for (reason,) in self._read(query, raw_id)), None)

    def copies_of(self, ad_id: str) -> tuple[tuple, ...]:
        """A clean ad's copies with their steps. A copy without a step gives one row.

        One statement reads both tables. A rebuild can't swap them in between.
        """
        query = (
            "SELECT c.raw_id, c.source, c.first_run, c.posted_at, c.kept, c.merged_by, "  # noqa: S608
            "s.rule, s.field, s.before_value, s.after_value, s.from_id "
            f"FROM {self._name('ad_copies')} c LEFT JOIN {self._name('ad_steps')} s "
            "ON s.raw_id = c.raw_id WHERE c.ad_id = %s ORDER BY c.raw_id, s.step"
        )
        return self._read(query, ad_id)

    def _new_rows(self, cursor) -> NewRows:
        cursor.execute(f"TABLE {self._name('ads', NEW)}")
        ads = cursor.fetchall()
        cursor.execute(f"TABLE {self._name('ad_copies', NEW)}")
        copies = [row[AD_ID] for row in cursor.fetchall()]
        cursor.execute(f"TABLE {self._name('ad_skills', NEW)}")
        return NewRows(ads, copies, [row[:2] for row in cursor.fetchall()])

    def _release(self, cursor, lock: str) -> None:
        # A lost connection has let go of the lock already.
        with contextlib.suppress(pymysql.MySQLError):
            cursor.execute("SELECT RELEASE_LOCK(%s)", (lock,))

    def _drop(self, cursor, suffix: str) -> None:
        for table in reversed(TABLES):
            cursor.execute(f"DROP TABLE IF EXISTS {self._name(table, suffix)}")

    def _create(self, cursor, table: str) -> None:
        columns = TABLES[table].format(p=self.prefix, s=NEW)
        cursor.execute(
            f"CREATE TABLE {self._name(table, NEW)} ({columns}) "
            "ENGINE=InnoDB CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_as_cs"
        )

    def _fill(self, cursor, table: str, rows: Sequence[tuple]) -> None:
        for start in range(0, len(rows), BATCH):
            batch = rows[start : start + BATCH]
            marks = ", ".join(["%s"] * len(batch[0]))
            # The table's name comes from TABLES. Every value goes through a mark.
            insert = f"INSERT INTO {self._name(table, NEW)} VALUES ({marks})"  # noqa: S608
            cursor.executemany(insert, batch)

    def _swap(self, cursor) -> None:
        cursor.execute("SHOW TABLES")
        there = {name for (name,) in cursor.fetchall()}
        moves = [
            f"{self._name(table)} TO {self._name(table, OLD)}"
            for table in TABLES
            if f"{self.prefix}{table}" in there
        ]
        moves += [f"{self._name(table, NEW)} TO {self._name(table)}" for table in TABLES]
        cursor.execute("RENAME TABLE " + ", ".join(moves))
