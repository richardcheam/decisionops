"""Compare an address a photo shows with the address on the order, in code.

A vision model only transcribes what it sees. Whether the transcription is the delivery
address is decided here, by deterministic matching on normalised text, and the result is
labelled "code-verified". Nothing a model writes can make two addresses match.
"""

import re
import unicodedata

STREET_WORDS = {
    "r": "rue",
    "av": "avenue",
    "ave": "avenue",
    "bd": "boulevard",
    "bld": "boulevard",
    "blvd": "boulevard",
    "all": "allee",
    "pl": "place",
    "imp": "impasse",
    "ch": "chemin",
    "st": "saint",
    "ste": "sainte",
}
FILLER = {"de", "du", "des", "la", "le", "les", "l", "d", "the", "fictional", "france"}
HOUSE = re.compile(r"^(\d{1,4})(?:\s*(?:bis|ter|[a-d]))?$")
POSTAL = re.compile(r"^\d{5}$")


def _tokens(text):
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode().casefold()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return [STREET_WORDS.get(word, word) for word in text.split()]


def parse(text):
    """Return (house number or None, street words). Filler words and postal codes are dropped."""
    words = [word for word in _tokens(text) if word not in FILLER and not POSTAL.fullmatch(word)]
    number = None
    if words and HOUSE.fullmatch(words[0]):
        number = re.match(r"\d+", words[0]).group()
        words = words[1:]
    return number, words


def compare(order_address, order_city, read_text):
    """Return "match", "mismatch" or "unknown" for a transcribed address.

    "unknown" means the code cannot tell: no address on the order, or no house number and
    street in what was read. A different house number or street is a mismatch. The city is
    ignored on both sides, so a photo that names it and one that does not compare alike.
    """
    if not order_address or not isinstance(read_text, str):
        return "unknown"
    city = {word for word in _tokens(order_city or "") if word not in FILLER}
    expected_number, expected = parse(order_address)
    seen_number, seen = parse(read_text)
    expected = [word for word in expected if word not in city]
    seen = [word for word in seen if word not in city]
    if None in (expected_number, seen_number) or not expected or not seen:
        return "unknown"
    return "match" if (expected_number, expected) == (seen_number, seen) else "mismatch"


def address_key(address, city=None):
    """A comparable key for a delivery address, or None when it has no house number and street.

    Two addresses with the same key compare as a match; the city is ignored as in `compare`.
    """
    if not address:
        return None
    skip = {word for word in _tokens(city or "") if word not in FILLER}
    number, words = parse(address)
    words = [word for word in words if word not in skip]
    return f"{number} {' '.join(words)}" if number and words else None
