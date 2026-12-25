"""The skill list on hand-built ads. The texts are made up."""

from collections import Counter

import pytest

from datapipeline.clean.merge import CleanAd, Copy
from datapipeline.clean.skill_list import SKILLS
from datapipeline.clean.skills import find_skills


def clean(*texts):
    """A clean ad with one copy for each title and snippet."""
    copies = tuple(
        Copy(f"adzuna:{n}", "r0001", "r0001", {"title": title, "snippet": snippet}, ())
        for n, (title, snippet) in enumerate(texts, 1)
    )
    return CleanAd("adzuna:1", "r0001", "r0001", copies[0].ad, copies)


def names(text):
    return [found.skill.name for found in find_skills(clean((text, None)))]


def test_the_list_has_75_names_of_two_kinds():
    assert len({skill.name for skill in SKILLS}) == len(SKILLS) == 75
    assert Counter(skill.kind for skill in SKILLS) == {"software": 69, "license": 6}


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("Cook with a CDL", "Driving license"),
        ("Driver's license needed", "Driving license"),
        ("Führerscheinklasse B", "Driving license"),
        ("con patente B", "Driving license"),
        ("Staplerfahrerin", "Forklift"),
        ("kierowca wózka widłowego", "Forklift"),
        ("CACES 3", "Forklift"),
        ("Schweißer", "Welding"),
        ("Schweisser", "Welding"),
        ("lasser", "Welding"),
        ("primo soccorso", "First aid"),
        ("CNC-Fräser", "CNC"),
        ("SPS-Programmierer", "PLC"),
        ("Siemens S7", "PLC"),
        ("SAP-Berater", "SAP"),
        ("Python/Django", "Python"),
        ("GitLab", "Git"),
        ("k8s", "Kubernetes"),
        ("PySpark", "Spark"),
        ("Postgres", "PostgreSQL"),
        ("ASP und .NET", ".NET"),
        ("NodeJS", "Node.js"),
        ("C#, Go", "Go"),
        ("Vue, React", "Vue"),
        ("MS Excel", "Excel"),
        ("agile Methoden", "Agile"),
        ("cybersécurité", "Cybersecurity"),
    ],
)
def test_a_spelling_counts_for_its_skill(text, name):
    assert name in names(text)


@pytest.mark.parametrize(
    "text",
    [
        "We excel at soup",
        "Go to work",
        "They react to orders",
        "React to orders",
        "rust on the pan",
        "a spark in the kitchen",
        "in spring we cook",
        "tableau de bord",
        "Tableau de bord",
        "CAD 25 an hour",
        "an agile cook",
        "Sapphire",
        "scrumptious soup",
        "cook@sap",
        "digital",
        "patente C",
        "ADDETTO EXCEL",
    ],
)
def test_ordinary_words_do_not_count(text):
    assert names(text) == []


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("JavaScript", ["JavaScript"]),
        ("Java", ["Java"]),
        ("C++ und C#", ["C#", "C++"]),
        ("MySQL", ["MySQL"]),
        ("AutoCAD", ["AutoCAD"]),
        ("SQL Server", ["SQL"]),
    ],
)
def test_a_skill_inside_another_word_does_not_count(text, found):
    assert names(text) == found


def rows(ad):
    return [(f.skill.name, f.raw_id, f.found_in, f.matched) for f in find_skills(ad)]


def test_the_title_comes_before_the_snippet():
    ad = clean(("PYTHON Cook", "We use Python and sql"))
    assert rows(ad) == [
        ("Python", "adzuna:1", "title", "PYTHON"),
        ("SQL", "adzuna:1", "snippet", "sql"),
    ]


def test_the_first_copy_that_names_a_skill_gives_its_row():
    ad = clean(("Cook", None), ("Cook", "Gabelstaplerschein"), ("Cook Forklift", "Java"))
    assert rows(ad) == [
        ("Forklift", "adzuna:2", "snippet", "Gabelstaplerschein"),
        ("Java", "adzuna:3", "snippet", "Java"),
    ]
