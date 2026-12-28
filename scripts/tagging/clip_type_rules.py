"""Pure-stdlib deterministic clip_type inference rules from video titles."""

from __future__ import annotations

import re

VALID_CLIP_TYPES: tuple[str, ...] = (
    "tutorial",
    "interview",
    "competition",
    "performance",
    "routine",
    "social",
    "recap",
    "historical",
)

CLIP_TYPE_CHOICES: tuple[str, ...] = (*VALID_CLIP_TYPES, "auto")

_CLIP_TYPE_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "interview",
        re.compile(
            r"\b(interviews?|fireside\s+chats?|q\s*&\s*a|panels?(?:\s+discussions?)?|"
            r"led\s+talks?|led\s+sessions?|lectures?|oral\s+histor(?:y|ies)|in\s+conversation)\b",
            re.IGNORECASE,
        ),
        "interview/talk",
    ),
    (
        "recap",
        re.compile(
            r"\b(class\s+recaps?|week\s+\d+\s+recaps?|event\s+recaps?|"
            r"highlights?\s+reels?|recap\s+videos?|\brecaps?\b)\b",
            re.IGNORECASE,
        ),
        "recap",
    ),
    (
        "tutorial",
        re.compile(
            r"\b(tutorials?|lessons?|breakdowns?|workshops?|routine\s+class(?:es)?|"
            r"how\s+to\b|learn\s+(?:the\s+|solo\s+jazz\b|trickeration\b|shim\s+sham\b))\b",
            re.IGNORECASE,
        ),
        "tutorial/lesson",
    ),
    (
        "competition",
        re.compile(
            r"\b(finals?|semi[- ]?finals?|quarter[- ]?finals?|prelims?|preliminaries|strictly|"
            r"jack\s*(?:&|and|'n'?)\s*jill|j\s*&\s*j|mix\s*(?:&|and|'n'?)\s*match|m\s*&\s*m|"
            r"luck\s+of\s+the\s+draw|\bdraw\b|(?:invitational|open|advanced|all[- ]?star|amateur|novice|pro)\s+classic|"
            r"classic\s+division|(?:open|amateur|pro|team|video)\s+showcase|all[- ]?skates?|throwdown|"
            r"champions?\s+cup|euro\s+bal'?\s+cup|battles?|\d+(?:st|nd|rd|th)\s+place|"
            r"bare[- ]?knuckle|featherweight|elef\b|everyone\s+leads)\b",
            re.IGNORECASE,
        ),
        "competition",
    ),
    (
        "performance",
        re.compile(
            r"\b((?:teachers?|instructors?)\s+(?:demos?|performances?|presentations?|spotlights?|introductions?)|"
            r"friday\s+night\s+cabaret|cabaret\s+show|show\s+night|exhibitions?|performances?|tributes?|demos?)\b",
            re.IGNORECASE,
        ),
        "performance/demo",
    ),
    (
        "social",
        re.compile(
            r"\b(social\s+danc(?:e|ing)|late\s+night\s+danc(?:e|ing))\b",
            re.IGNORECASE,
        ),
        "social dance",
    ),
)


def infer_clip_type_from_title(title: str) -> tuple[str | None, str | None]:
    """
    Infer a high-confidence `clip_type` and human-readable reason from unambiguous title markers.
    Returns `(None, None)` when no clear keyword matches so ambiguous titles remain unset.
    """
    text = str(title or "").strip()
    if not text:
        return None, None
    for clip_type, pattern, label in _CLIP_TYPE_RULES:
        match = pattern.search(text)
        if match:
            return clip_type, f'Matched {label} keyword "{match.group(0)}" in title'
    return None, None


def resolve_effective_clip_type(
    requested_clip_type: str | None,
    title: str,
) -> tuple[str | None, str | None]:
    """Resolve an explicit `clip_type` or `'auto'` title inference."""
    req = str(requested_clip_type or "").strip().lower()
    if req == "auto":
        return infer_clip_type_from_title(title)
    if req in VALID_CLIP_TYPES:
        return req, "Explicitly specified via --clip-type"
    return None, None
