"""robots.txt is read the way RFC 9309 says.

The longest matching rule wins. An Allow wins a tie. Any 4xx means the file is
unavailable. Every path is then allowed. A 5xx, no answer or more than five
redirects stops the crawl.
"""

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, unquote, urljoin

import requests

MAX_BYTES = 500 * 1024
MAX_REDIRECTS = 5
TIMEOUT_SECONDS = 30

# Characters that keep their meaning in a path or a rule. Everything else is percent-encoded.
_SAFE = "/:@!$&'()*+,;=?#[]~-._%"


@dataclass(frozen=True)
class Rule:
    allow: bool
    pattern: str


@dataclass(frozen=True)
class Group:
    agents: tuple[str, ...]
    rules: tuple[Rule, ...]
    crawl_delay: float | None


def _normalize(path: str) -> str:
    """Percent-encodes what needs it. Escapes that were already there are written in capitals."""
    encoded = quote(unquote(path), safe=_SAFE)
    return re.sub(r"%[0-9a-f]{2}", lambda m: m.group(0).upper(), encoded)


def parse(text: str) -> list[Group]:
    """The groups in a robots.txt. Lines before the first user-agent line are ignored."""
    groups: list[Group] = []
    agents: list[str] = []
    rules: list[Rule] = []
    delay: float | None = None
    in_rules = False

    def close() -> None:
        if agents:
            groups.append(Group(tuple(agents), tuple(rules), delay))

    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if in_rules:
                close()
                agents, rules, delay, in_rules = [], [], None, False
            agents.append(value.lower())
        elif key in ("allow", "disallow") and agents:
            in_rules = True
            if value:
                rules.append(Rule(allow=key == "allow", pattern=_normalize(value)))
        elif key == "crawl-delay" and agents:
            in_rules = True
            try:
                delay = float(value)
            except ValueError:
                delay = None
    close()
    return groups


@dataclass(frozen=True)
class Policy:
    """The rules one crawler follows on one site."""

    rules: tuple[Rule, ...]
    crawl_delay: float | None

    def allows(self, path: str) -> bool:
        """Whether a path may be fetched. Its query counts as part of it."""
        if path.split("?", 1)[0] == "/robots.txt":
            return True
        target = _normalize(path)
        best: Rule | None = None
        for rule in self.rules:
            if not _matches(rule.pattern, target):
                continue
            longer = best is None or len(rule.pattern) > len(best.pattern)
            tie_won = best is not None and len(rule.pattern) == len(best.pattern) and rule.allow
            if longer or tie_won:
                best = rule
        return best is None or best.allow


ALLOW_ALL = Policy(rules=(), crawl_delay=None)


def _matches(pattern: str, path: str) -> bool:
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = ".*".join(re.escape(piece) for piece in body.split("*"))
    return re.match(regex + (r"\Z" if anchored else ""), path) is not None


def policy_for(groups: list[Group], product_token: str) -> Policy:
    """The rules for a product token.

    Every group that names it counts. With none, every `*` group counts.
    """
    token = product_token.lower()
    chosen = [group for group in groups if token in group.agents]
    if not chosen:
        chosen = [group for group in groups if "*" in group.agents]
    rules = tuple(rule for group in chosen for rule in group.rules)
    delays = [group.crawl_delay for group in chosen if group.crawl_delay is not None]
    return Policy(rules=rules, crawl_delay=max(delays) if delays else None)


def pace_seconds(policy: Policy, pace: float) -> float:
    """The wait between requests. A longer Crawl-delay wins."""
    return max(pace, policy.crawl_delay or 0)


@dataclass(frozen=True)
class RobotsFetch:
    """One fetch of a site's robots.txt and what it decides."""

    url: str
    status: int | None
    body: bytes
    policy: Policy | None
    stop: str | None


def fetch(site: str, user_agent: str, product_token: str, session: Any = None) -> RobotsFetch:
    """Fetches robots.txt from a site like https://www.example.com.

    When the crawl has to stop, `policy` is None. `stop` says why.
    """
    session = session or requests.Session()
    url = urljoin(site, "/robots.txt")
    for _ in range(MAX_REDIRECTS + 1):
        try:
            response = session.get(
                url,
                headers={"User-Agent": user_agent},
                timeout=TIMEOUT_SECONDS,
                allow_redirects=False,
                stream=True,
            )
        except requests.RequestException:
            return RobotsFetch(url, None, b"", None, "unreachable")
        if response.status_code in (301, 302, 303, 307, 308) and "Location" in response.headers:
            url = urljoin(url, response.headers["Location"])
            continue
        body = response.raw.read(MAX_BYTES, decode_content=True) or b""
        status = response.status_code
        if 200 <= status < 300:
            policy = policy_for(parse(body.decode("utf-8", errors="replace")), product_token)
            return RobotsFetch(url, status, body, policy, None)
        if 400 <= status < 500:
            return RobotsFetch(url, status, body, ALLOW_ALL, None)
        return RobotsFetch(url, status, body, None, "status")
    return RobotsFetch(url, None, b"", None, "redirects")
