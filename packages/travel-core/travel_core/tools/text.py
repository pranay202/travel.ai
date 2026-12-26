"""Turning speech into identifiers, facts into speakable text, and sensitive text into redacted text."""

import re
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

_NATO = {
    w: w[0].upper()
    for w in (
        "alpha alfa bravo charlie delta echo foxtrot golf hotel india juliet juliett kilo lima mike november "
        "oscar papa quebec romeo sierra tango uniform victor whiskey whisky xray yankee zulu"
    ).split()
}
_DIGITS = {w: str(i) for i, w in enumerate("zero one two three four five six seven eight nine".split())} | {
    "oh": "0",
    "niner": "9",
}

_YES = re.compile(
    r"\b(yes|yeah|yep|yup|sure|correct|confirm|confirmed|absolutely|definitely|go ahead|please do|do it|sí|si)\b"
)
_HEDGE = re.compile(
    r"\b(no|nope|not|don'?t|do not|wait|hold on|actually|instead|but|maybe|unless|if|what|which|how|why|stop)\b"
)

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
# An email as speech-to-text writes it when someone says or spells it: "john dot smith at gmail dot com",
# "j o h n at g m a i l dot c o m". A token is one word or a run of single spelled letters. The match counts only
# when its last part is a known top-level domain, so "landing at nine dot thirty" is left alone.
_TOKEN = r"(?:\w(?:[\s-]\w\b)+|[\w+%-]+)"
_SPOKEN_EMAIL = re.compile(
    rf"\b{_TOKEN}(?:\s*(?:\bdot\b|\bunderscore\b|\bdash\b|\.|_)\s*{_TOKEN})*\s+(?:at|@)\s+{_TOKEN}"
    rf"(?:\s+dot\s+{_TOKEN})+",
    re.I,
)
_TLDS = {"com", "in", "net", "org", "co", "io", "ai", "me", "edu", "gov", "uk", "us", "info", "biz", "app", "dev",
         "de", "fr", "au", "ca"}  # fmt: skip
_DIGIT_RUN = re.compile(
    r"(?:\b(?:" + "|".join(_DIGITS) + r")\b|\d+)(?:[\s,.-]*(?:\b(?:" + "|".join(_DIGITS) + r")\b|\d+))*", re.I
)


def normalize_reference(spoken: str) -> str:
    """'B R V four K two', 'bravo romeo victor 4 kilo 2' and 'brv-4k2' all become BRV4K2."""
    tokens = re.findall(r"[A-Za-z0-9]+", spoken.replace("x-ray", "xray").replace("X-ray", "xray"))
    if len(tokens) > 1:  # a single token is already a code; it may even spell a word like SIERRA
        tokens = [_NATO.get(t.lower()) or _DIGITS.get(t.lower()) or t for t in tokens]
    return "".join(tokens).upper()


def normalize_name(name: str) -> str:
    """Compare names ignoring case, accents, spaces and punctuation."""
    decomposed = unicodedata.normalize("NFKD", name)
    return "".join(c for c in decomposed if c.isalpha()).casefold()


def is_clear_yes(utterance: str) -> bool:
    """True only for an unhedged yes. 'Yes, but the later one' is not consent to what was read out."""
    text = utterance.lower().replace("’", "'")
    return bool(_YES.search(text)) and not _HEDGE.search(text)


def redact(text: str) -> str:
    """Remove phone- and card-length digit runs (typed or spoken as words) and email addresses (CONSTRAINTS #4).

    Eight digits is the cut: shorter than any phone or card number, longer than times, amounts and flight numbers.
    The one redactor for transcripts, tool arguments and handoff notes.
    """

    def mask(match: re.Match) -> str:
        parts = re.findall(r"[A-Za-z]+|\d+", match.group())
        digits = sum(len(p) if p.isdigit() else 1 for p in parts)
        return "[redacted]" if digits >= 8 else match.group()

    def mask_spoken(match: re.Match) -> str:
        last = re.split(r"\s+dot\s+", match.group(), flags=re.I)[-1]
        return "[redacted]" if re.sub(r"[^a-z]", "", last.lower()) in _TLDS else match.group()

    return _DIGIT_RUN.sub(mask, _SPOKEN_EMAIL.sub(mask_spoken, _EMAIL.sub("[redacted]", text)))


def mask_phone(number: str) -> str | None:
    """For display only: '+15708322674' -> '+15 ••••• 22674'; 'client:alice' (a browser call) -> 'Browser caller'."""
    if not number:
        return None
    if number.startswith("client:"):
        return "Browser caller"
    digits = re.sub(r"\D", "", number)
    if len(digits) < 6:
        return "••••"
    return f"{number[:3]} ••••• {digits[-5:]}"


def money(minor_units: int, currency: str) -> str:
    whole, cents = divmod(minor_units, 100)
    return f"{whole:,}.{cents:02d} {currency}" if cents else f"{whole:,} {currency}"


def local_time(moment: datetime, tz: str) -> str:
    return moment.astimezone(ZoneInfo(tz)).strftime("%A %-d %B, %H:%M")
