"""Finds the skills a clean ad names in its copies' titles and snippets."""

import re
from dataclasses import dataclass

from datapipeline.clean.merge import CleanAd
from datapipeline.clean.skill_list import SKILLS, Skill


@dataclass(frozen=True)
class FoundSkill:
    """`raw_id` is the first copy that names the skill. `matched` is the word it uses."""

    skill: Skill
    raw_id: str
    found_in: str
    matched: str


def _pattern(spellings: str, exact: bool) -> re.Pattern[str]:
    """A spelling has to stand alone. Java inside JavaScript or C inside C++ doesn't count."""
    return re.compile(
        rf"(?<![\w#+@])(?<!\w\.)(?:{spellings})(?![\w#+])(?!\.\w)",
        re.NOFLAG if exact else re.I,
    )


PATTERNS = {skill: _pattern(skill.spellings, skill.exact) for skill in SKILLS}
# Most ads name no skill. These two find that out without trying 75 patterns.
ANY_SKILL = tuple(
    _pattern("|".join(skill.spellings for skill in SKILLS if skill.exact is exact), exact)
    for exact in (True, False)
)


def _find(skill: Skill, texts: list[tuple[str, str, str]]) -> FoundSkill | None:
    for raw_id, field, text in texts:
        match = PATTERNS[skill].search(text)
        if match:
            return FoundSkill(skill, raw_id, field, match[0])
    return None


def find_skills(clean: CleanAd) -> list[FoundSkill]:
    """Every skill counts once for each clean ad.

    The copies come in their order. A title is read before its snippet.
    """
    texts = [
        (copy.id, field, text)
        for copy in clean.copies
        for field in ("title", "snippet")
        if (text := copy.ad[field]) and any(pattern.search(text) for pattern in ANY_SKILL)
    ]
    if not texts:
        return []
    return [found for skill in SKILLS if (found := _find(skill, texts))]
