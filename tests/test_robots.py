"""robots.txt read as RFC 9309 says. Every answer here was worked out by hand from the RFC."""

import io

import pytest
import requests

from datapipeline.sources.robots import (
    ALLOW_ALL,
    MAX_BYTES,
    fetch,
    pace_seconds,
    parse,
    policy_for,
)

NAME = "DataPipeline"
AGENT = "DataPipeline/0.2 (+https://github.com/An3DCu/DataPipeline)"
SITE = "https://www.example.com"


def policy(text, token=NAME):
    return policy_for(parse(text), token)


def test_an_empty_disallow_allows_everything():
    rules = policy("User-agent: *\nDisallow:\n")
    assert rules.allows("/jobs")
    assert rules.allows("/jobs/some-job-123")


def test_the_longest_match_wins_over_an_earlier_allow():
    # A file like EURAXESS's. A first-match parser would allow /jobs/123.
    rules = policy("User-agent: *\nAllow: /jobs\nDisallow: /jobs/*\n")
    assert rules.allows("/jobs")
    assert not rules.allows("/jobs/123")
    assert not rules.allows("/jobs/search")


def test_a_longer_allow_wins_over_a_shorter_disallow():
    rules = policy("User-agent: *\nDisallow: /\nAllow: /jobs/\n")
    assert rules.allows("/jobs/123")
    assert not rules.allows("/companies")


def test_an_allow_wins_a_tie_of_the_same_length():
    rules = policy("User-agent: *\nDisallow: /jobs\nAllow: /jobs\n")
    assert rules.allows("/jobs")
    assert rules.allows("/jobs/123")


def test_a_star_matches_any_run_of_characters():
    rules = policy("User-agent: *\nDisallow: /*?__hstc\n")
    assert not rules.allows("/jobs?__hstc=12")
    assert rules.allows("/jobs")
    assert rules.allows("/jobs?page=2")


def test_a_dollar_anchors_the_end():
    rules = policy("User-agent: *\nDisallow: /*.pdf$\n")
    assert not rules.allows("/files/flyer.pdf")
    assert rules.allows("/files/flyer.pdf?download=1")
    assert rules.allows("/files/flyer.pdfx")


def test_rules_match_from_the_start_of_the_path():
    rules = policy("User-agent: *\nDisallow: /private\n")
    assert not rules.allows("/private/notes")
    assert rules.allows("/jobs/private")


def test_my_own_group_wins_over_star_whatever_the_case():
    text = "User-agent: *\nDisallow: /\n\nUser-agent: datapipeline\nDisallow: /admin\n"
    rules = policy(text)
    assert rules.allows("/jobs")
    assert not rules.allows("/admin")


def test_groups_for_the_same_agent_are_merged():
    text = "User-agent: DataPipeline\nDisallow: /a\n\nUser-agent: DataPipeline\nDisallow: /b\n"
    rules = policy(text)
    assert not rules.allows("/a")
    assert not rules.allows("/b")
    assert rules.allows("/c")


def test_lines_of_user_agents_share_one_group():
    text = (
        "User-agent: HTTrack\nUser-agent: puf\nDisallow: /\n\nUser-agent: *\nDisallow: /webstats/\n"
    )
    assert not policy(text, "puf").allows("/jobs")
    assert policy(text).allows("/jobs")
    assert not policy(text).allows("/webstats/")


def test_no_group_for_me_or_star_allows_everything():
    assert policy("User-agent: OtherBot\nDisallow: /\n").allows("/jobs")


def test_comments_and_case_in_keys_are_ignored():
    rules = policy("# a comment\nUSER-AGENT: * # me too\nDISALLOW: /drafts # and here\n")
    assert not rules.allows("/drafts/x")


def test_robots_txt_itself_is_always_allowed():
    assert policy("User-agent: *\nDisallow: /\n").allows("/robots.txt")


def test_paths_and_rules_meet_after_percent_encoding():
    # ツ is E3 83 84 in UTF-8. RFC 9309 matches the character and its escapes alike.
    rules = policy("User-agent: *\nDisallow: /foo/ツ\n")
    assert not rules.allows("/foo/%E3%83%84")
    assert not rules.allows("/foo/%e3%83%84")
    assert not policy("User-agent: *\nDisallow: /foo/%E3%83%84\n").allows("/foo/ツ")


def test_a_longer_crawl_delay_wins_over_the_pace():
    assert pace_seconds(policy("User-agent: *\nCrawl-delay: 10\n"), 5.0) == 10.0
    assert pace_seconds(policy("User-agent: *\nCrawl-delay: 1\n"), 5.0) == 5.0
    assert pace_seconds(policy("User-agent: *\nCrawl-delay: soon\n"), 5.0) == 5.0


class FakeResponse:
    def __init__(self, status, body=b"", location=None):
        self.status_code = status
        self.headers = {"Location": location} if location else {}
        self.raw = io.BytesIO(body)
        self.raw.read = self._read

    def _read(self, amount, decode_content=False):
        return io.BytesIO.read(self.raw, amount)


class FakeSession:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked = []

    def get(self, url, headers, timeout, allow_redirects, stream):
        self.asked.append((url, headers["User-Agent"]))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_a_200_gives_the_file_rules_and_asks_with_my_user_agent():
    session = FakeSession(FakeResponse(200, b"User-agent: *\nDisallow: /admin\n"))
    result = fetch(SITE, AGENT, NAME, session)
    assert session.asked == [("https://www.example.com/robots.txt", AGENT)]
    assert (result.status, result.stop) == (200, None)
    assert not result.policy.allows("/admin")
    assert result.body == b"User-agent: *\nDisallow: /admin\n"


@pytest.mark.parametrize("status", [401, 403, 404, 410])
def test_any_4xx_allows_every_path(status):
    result = fetch(SITE, AGENT, NAME, FakeSession(FakeResponse(status)))
    assert (result.policy, result.stop) == (ALLOW_ALL, None)


@pytest.mark.parametrize("status", [500, 503])
def test_a_5xx_stops_the_crawl(status):
    result = fetch(SITE, AGENT, NAME, FakeSession(FakeResponse(status)))
    assert (result.status, result.policy, result.stop) == (status, None, "status")


def test_no_answer_stops_the_crawl():
    result = fetch(SITE, AGENT, NAME, FakeSession(requests.ConnectionError("down")))
    assert (result.status, result.policy, result.stop) == (None, None, "unreachable")


def test_five_redirects_are_followed():
    hops = [FakeResponse(301, location=f"/moved-{n}.txt") for n in range(1, 6)]
    session = FakeSession(*hops, FakeResponse(200, b"User-agent: *\nDisallow: /x\n"))
    result = fetch(SITE, AGENT, NAME, session)
    assert result.url == "https://www.example.com/moved-5.txt"
    assert len(session.asked) == 6
    assert not result.policy.allows("/x")


def test_a_sixth_redirect_stops_the_crawl():
    hops = [FakeResponse(302, location=f"/moved-{n}.txt") for n in range(1, 7)]
    result = fetch(SITE, AGENT, NAME, FakeSession(*hops))
    assert (result.policy, result.stop) == (None, "redirects")


def test_only_the_first_500_kib_is_read():
    filler = b"# " + b"x" * (MAX_BYTES - 3) + b"\n"
    body = b"User-agent: *\n" + filler + b"Disallow: /late\n"
    result = fetch(SITE, AGENT, NAME, FakeSession(FakeResponse(200, body)))
    assert len(result.body) == MAX_BYTES
    assert result.policy.allows("/late")
