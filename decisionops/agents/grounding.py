"""Check the numbers, calendar dates and order references in a generated summary."""

from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
import re
import unicodedata


MONTHS = {
    place: index
    for index, aliases in enumerate(
        (
            "jan january janvier",
            "feb february fevrier",
            "mar march mars",
            "apr april avril",
            "may mai",
            "jun june juin",
            "jul july juillet",
            "aug august aout",
            "sep sept september septembre",
            "oct october octobre",
            "nov november novembre",
            "dec december decembre",
        ),
        start=1,
    )
    for place in aliases.split()
}
MONTH = r"(?:" + "|".join(sorted(MONTHS, key=len, reverse=True)) + ")"
# Generated summaries must use digits and explicit dates. This avoids
# treating an unchecked number word or relative date as an ordinary adjective.
UNSUPPORTED_WORDS = re.compile(
    r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|"
    r"forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion|"
    r"yesterday|tomorrow)\b"
    r"|\b\d+(?:st|nd|rd|th)\b"
)
ENTITIES = re.compile(
    r"(?P<order>\bfr-\d{5,}\b)|"
    r"(?P<iso>\b\d{4}-\d{2}-\d{2}(?=\b|t))|"
    rf"(?P<calendar>\b\d{{1,2}}\s+{MONTH}\b(?:\s+\d{{4}}\b)?)|"
    r"(?P<numeric_date>\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b)|"
    r"(?P<time>\b\d{1,2}:\d{2}\b)|"
    r"(?P<number>[+-]?\d+(?:[.,]\d+)?(?:\s*%)?)"
)


def _normalize(text):
    return "".join(
        char
        for char in unicodedata.normalize("NFKD", text.casefold())
        if not unicodedata.combining(char)
    )


def _entities(text):
    for match in ENTITIES.finditer(_normalize(text)):
        kind, value = match.lastgroup, match.group()
        if kind == "number":
            percent = value.endswith("%")
            value = Decimal(value.rstrip("%").strip().replace(",", "."))
            yield ("percent" if percent else "number", value)
        elif kind == "iso":
            parsed = date.fromisoformat(value)
            yield ("date", parsed)
        elif kind == "calendar":
            day, month, *year = value.split()
            yield (
                ("date", date(int(year[0]), MONTHS[month], int(day)))
                if year
                else ("month-day", (MONTHS[month], int(day)))
            )
        elif kind == "numeric_date":
            day, month, year = map(int, re.split(r"[/\-]", value))
            yield ("date", date(2000 + year if year < 100 else year, month, day))
        elif kind == "time":
            yield (kind, tuple(map(int, value.split(":"))))
        else:
            yield (kind, value)


def _values(facts):
    if isinstance(facts, Mapping):
        for value in facts.values():
            yield from _values(value)
    elif isinstance(facts, Sequence) and not isinstance(facts, (str, bytes)):
        for value in facts:
            yield from _values(value)
    elif type(facts) in (str, int, float, Decimal, date):
        yield str(facts)


def is_grounded(text, facts):
    """Treat dates, times and percentages as distinct from their component numbers."""
    if not isinstance(text, str) or not text.strip() or UNSUPPORTED_WORDS.search(_normalize(text)):
        return False
    try:
        known = {entity for value in _values(facts) for entity in _entities(value)}
        known.update(
            ("month-day", (value.month, value.day)) for kind, value in list(known) if kind == "date"
        )
        return set(_entities(text)) <= known
    except (ValueError, ArithmeticError):
        return False
