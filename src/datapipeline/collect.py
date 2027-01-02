"""One sweep of Adzuna into the raw store. The collector also prints the summary."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from datapipeline.budget import calls_left, fits
from datapipeline.config import RESULTS_PER_PAGE
from datapipeline.raw.mongo import RawStore
from datapipeline.runs import COMPLETE, PARTIAL
from datapipeline.sources.adzuna import Answer, Unreachable, plan_sweep

PACE_SECONDS = 1.0
RETRY_WAITS = (5, 10, 20, 40)
TRIES = len(RETRY_WAITS) + 1

KEY_TURNED_DOWN = (
    "Adzuna turned the id or key down. Check ADZUNA_APP_ID and ADZUNA_APP_KEY in .env."
)


class Stop(Exception):
    """Ends a sweep early. The message is the reason the summary prints."""


@dataclass
class Tally:
    calls: int = 0
    ads: int = 0
    new: int = 0
    seen_again: int = 0

    def add(self, other: Tally) -> None:
        self.calls += other.calls
        self.ads += other.ads
        self.new += other.new
        self.seen_again += other.seen_again


def number(n: int) -> str:
    return f"{n:,}"


def plural(n: int, word: str, words: str) -> str:
    return f"{number(n)} {word if n == 1 else words}"


def place(request: dict[str, Any]) -> str:
    return f"{request['country']} / {request['category']} page {request['page']}"


HEADER = f"{'country':<7}{'calls':>7}{'ads':>7}{'new':>7}{'seen again':>12}"


def table_row(name: str, tally: Tally) -> str:
    return (
        f"{name:<7}{number(tally.calls):>7}{number(tally.ads):>7}"
        f"{number(tally.new):>7}{number(tally.seen_again):>12}"
    )


def wait_before_retry(tries_made: int, retry_after: float | None) -> float:
    """The wait before the next try. A Retry-After that asks for longer wins."""
    return max(RETRY_WAITS[tries_made - 1], retry_after or 0)


def _page_key(request: dict[str, Any]) -> tuple[str, str, int]:
    return (request["country"], request["category"], request["page"])


def remaining_requests(
    plan: list[dict[str, Any]], done: list[tuple[dict[str, Any], int]]
) -> list[dict[str, Any]]:
    """The pages of the plan a run still needs.

    A page it holds is skipped. A short page it holds ends its category.
    """
    have = {_page_key(request) for request, _ in done}
    ended = {
        (request["country"], request["category"])
        for request, ad_count in done
        if ad_count < RESULTS_PER_PAGE
    }
    return [
        request
        for request in plan
        if _page_key(request) not in have and (request["country"], request["category"]) not in ended
    ]


class Collector:
    def __init__(
        self,
        store: RawStore,
        client: Any,
        limit: int,
        *,
        plan: list[dict[str, Any]] | None = None,
        out: Callable[[str], None] = print,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.store = store
        self.client = client
        self.limit = limit
        self.plan = plan_sweep() if plan is None else plan
        self.out = out
        self.sleep = sleep
        self.now = now or (lambda: datetime.now(UTC))
        self._calls_made = 0

    def run(self) -> str | None:
        """Runs a new sweep or resumes an unfinished one.

        Returns the run's state at the end. None means nothing was called.
        """
        unfinished = self.store.unfinished_run()
        todo = self._todo(unfinished)
        used = self.store.calls_used(self.now())
        problem = self._no_room(len(todo), used)
        if problem is not None:
            self.out(problem)
            return None

        if unfinished:
            run_id = unfinished["_id"]
            self.store.reopen_run(run_id)
            where = f" at {place(todo[0])}" if todo else ""
            calls = plural(len(todo), "call", "calls")
            self.out(f"Resuming run {run_id}{where}: {calls} left in it.")
        else:
            run_id = self.store.start_run(self.now())
            countries = len({request["country"] for request in todo})
            categories = len({request["category"] for request in todo})
            self.out(
                f"Collecting run {run_id}: {plural(countries, 'country', 'countries')}, "
                f"{plural(categories, 'category', 'categories')}, "
                f"{plural(len(todo), 'call', 'calls')}."
            )
        left = number(calls_left(used, self.limit))
        self.out(f"Calls left this month: {left} of {number(self.limit)}.")
        self.out("")
        self.out(HEADER)

        total = Tally()
        tally = Tally()
        current = todo[0] if todo else None
        ended: set[tuple[str, str]] = set()
        try:
            for country in dict.fromkeys(request["country"] for request in todo):
                tally = Tally()
                for request in todo:
                    if request["country"] != country:
                        continue
                    if (country, request["category"]) in ended:
                        continue
                    current = request
                    self._collect_page(run_id, request, tally, ended)
                self.out(table_row(country, tally))
                total.add(tally)
                tally = Tally()
        except (Stop, KeyboardInterrupt) as stop:
            reason = "It was stopped by hand." if isinstance(stop, KeyboardInterrupt) else str(stop)
            if tally.calls:
                self.out(table_row(current["country"], tally))
                total.add(tally)
            self.out(table_row("all", total))
            self.out("")
            self.store.finish_run(run_id, PARTIAL, self.now(), stopped_at=dict(current))
            self.out(f"The batch is partial. It stopped at {place(current)}.")
            self.out(reason)
            self.out(f"Run collect again to finish it. Calls left this month: {self._left()}.")
            return PARTIAL

        self.out(table_row("all", total))
        self.out("")
        self.store.finish_run(run_id, COMPLETE, self.now())
        self.out(f"The batch is complete. Calls left this month: {self._left()}.")
        return COMPLETE

    def no_room(self) -> str | None:
        """The words when the month's calls can't cover the sweep. None when they can."""
        todo = self._todo(self.store.unfinished_run())
        return self._no_room(len(todo), self.store.calls_used(self.now()))

    def _todo(self, unfinished: dict[str, Any] | None) -> list[dict[str, Any]]:
        """The pages that an unfinished sweep still needs. Without one it's the whole plan."""
        if unfinished is None:
            return list(self.plan)
        return remaining_requests(self.plan, self.store.pages_done(unfinished["_id"]))

    def _no_room(self, needed: int, used: int) -> str | None:
        if fits(needed, used, self.limit):
            return None
        return (
            f"This sweep needs {number(needed)} calls. "
            f"The month has {number(calls_left(used, self.limit))} left. Nothing was called."
        )

    def _left(self) -> str:
        return number(calls_left(self.store.calls_used(self.now()), self.limit))

    def _collect_page(
        self,
        run_id: str,
        request: dict[str, Any],
        tally: Tally,
        ended: set[tuple[str, str]],
    ) -> None:
        answer = self._fetch(run_id, request, tally)
        at = self.now()
        try:
            page_id, sha, parsed = self.store.save_page(run_id, request, answer.body, at)
        except ValueError:
            raise Stop("Adzuna's answer wasn't JSON.") from None
        results = parsed.get("results", [])
        counts = self.store.record_ads(run_id, page_id, sha, request, results, at)
        tally.ads += len(results)
        tally.new += counts["new"]
        tally.seen_again += counts["seen_again"]
        if len(results) < RESULTS_PER_PAGE:
            ended.add((request["country"], request["category"]))

    def _fetch(self, run_id: str, request: dict[str, Any], tally: Tally) -> Answer:
        """One page. It's tried up to five times. Every try counts as a call."""
        last_status: int | None = None
        retry_after: float | None = None
        for tries_made in range(TRIES):
            if tries_made:
                self.sleep(wait_before_retry(tries_made, retry_after))
            elif self._calls_made:
                self.sleep(PACE_SECONDS)
            if not fits(1, self.store.calls_used(self.now()), self.limit):
                raise Stop("The month's calls ran out.")
            at = self.now()
            try:
                answer = self.client.fetch(request)
            except Unreachable:
                answer = None
            status = answer.status if answer else None
            self.store.record_call(run_id, request, status, at)
            self._calls_made += 1
            tally.calls += 1
            last_status = status
            retry_after = answer.retry_after if answer else None
            if status == 200:
                return answer
            if status in (401, 403):
                raise Stop(KEY_TURNED_DOWN)
            if status is None or status == 429 or status >= 500:
                continue
            raise Stop(f"Adzuna answered {status}.")
        if last_status == 429:
            raise Stop("Adzuna answered 429 five times.")
        raise Stop("Adzuna didn't answer after five tries.")
