"""Runs the stages one after another and says where it stopped."""

import signal
import sys
import time
import traceback
from collections.abc import Callable, Sequence
from types import FrameType

# These two call a website. They only run with --collect.
SITES = ("collect", "scrape")
# The archive comes early. It saves the raw files before anything is built from them.
LOCAL = (
    "documents",
    "scans",
    "images",
    "audio",
    "video",
    "archive",
    "reread",
    "clean",
    "index",
    "market",
)

MINUTE = 60
HOUR = 3600


class CtrlC:
    """Notes each Ctrl+C. A stage can finish although it was pressed."""

    def __init__(self) -> None:
        self.pressed = False

    def __enter__(self) -> CtrlC:
        self._before = signal.signal(signal.SIGINT, self._note)
        return self

    def __exit__(self, *_: object) -> None:
        signal.signal(signal.SIGINT, self._before)

    def _note(self, _number: int, _frame: FrameType | None) -> None:
        self.pressed = True
        raise KeyboardInterrupt


def time_words(seconds: float) -> str:
    """The time as words. The words name seconds under a minute and minutes after that."""
    whole = max(round(seconds), 1)
    if whole < MINUTE:
        return _counted(whole, "second")
    minutes = round(seconds / MINUTE)
    hours, rest = divmod(minutes, HOUR // MINUTE)
    words = [_counted(hours, "hour")] if hours else []
    if rest:
        words.append(_counted(rest, "minute"))
    return " ".join(words)


def _counted(number: int, word: str) -> str:
    return f"{number} {word}" if number == 1 else f"{number} {word}s"


def stop_lines(names: Sequence[str], done: int) -> list[str]:
    """Where the run stopped and how to go on.

    Going on never starts a second sweep. So --collect is only named while the sweep is open.
    """
    name = names[done]
    where = f"run all stopped at {name}."
    if name == "collect":
        return [where, "Run datapipeline run all --collect again to go on."]
    if name == "scrape":
        return [
            f"{where} The sweep before it is done.",
            "Run datapipeline run scrape again. Run datapipeline run all after it.",
        ]
    if done == 1:
        where += " The stage before it is done."
    elif done:
        where += f" The {done} stages before it are done."
    return [where, "Run datapipeline run all again to go on."]


class RunAll:
    def __init__(
        self,
        names: Sequence[str],
        stage: Callable[[str], bool],
        ready: Callable[[], bool],
        *,
        out: Callable[[str], None] = print,
        err: Callable[[str], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """stage runs the stage of a name. It returns True when the stage is complete.

        ready checks what the stages need and prints a line for each missing thing.
        """
        self.names = names
        self.stage = stage
        self.ready = ready
        self.out = out
        self.err = err or (lambda line: print(line, file=sys.stderr))
        self.clock = clock

    def run(self) -> bool:
        """True once every stage is done."""
        start = self.clock()
        checked = False
        done = 0
        with CtrlC() as ctrl_c:
            try:
                checked = self.ready()
                while checked and not ctrl_c.pressed and done < len(self.names):
                    if done:
                        self.out("")
                    self.out(f"[{done + 1} of {len(self.names)}] run {self.names[done]}")
                    if not self.stage(self.names[done]):
                        break
                    done += 1
            except KeyboardInterrupt:
                pass
            except Exception:  # A crash shows its traceback. The last lines still follow.
                traceback.print_exc()
        if not checked:
            self.err(
                "Stopped by hand. No stage was run." if ctrl_c.pressed else "No stage was run."
            )
            return False
        self.out("")
        if done == len(self.names):
            took = time_words(self.clock() - start)
            self.out(f"All {done} stages are done. They took {took}.")
            return True
        for line in stop_lines(self.names, done):
            self.out(line)
        return False
