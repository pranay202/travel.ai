"""Turning what the model heard into a safe address, and the one-time secrets that prove an address is the caller's.

Called by: tools/gateway.py (save_contact, confirm_contact_code) and delivery/store.py. No I/O here.

Every refusal is a TravelError whose message is an instruction the model can follow on the call.
"""

import hashlib
import re
import secrets

from ..tools.text import normalize_reference
from ..travel.backend import REFERENCE_ALPHABET, TravelError

CODE_LENGTH = 6
# Local part: the common safe subset (no quotes, no comments, no spaces). Domain: labels of letters, digits and
# hyphens, ending in a 2-24 letter top-level domain. Anything with CR or LF never matches: \s is not allowed.
_EMAIL = re.compile(
    r"^[a-z0-9](?:[a-z0-9._%+-]{0,62}[a-z0-9])?@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$"
)


def normalize_email(raw: str) -> str:
    email = (raw or "").strip().lower()
    if len(email) > 254 or ".." in email or not _EMAIL.match(email):
        raise TravelError(
            "invalid_email",
            "That does not look like a valid email address. Ask the caller to spell it again, letter by letter.",
        )
    return email


def normalize_phone(raw: str) -> str:
    """E.164: '+' then 8 to 15 digits. Spaces, dashes, dots and brackets are dropped; a number without its country
    code is refused rather than guessed (a wrong guess would link a stranger's Telegram)."""
    text = (raw or "").strip()
    digits = re.sub(r"[\s().-]", "", text)
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    if not re.fullmatch(r"\+[1-9]\d{7,14}", digits):
        raise TravelError(
            "invalid_phone",
            "Ask for the Telegram phone number again, including the country code, for example plus nine one.",
        )
    return digits


_SAY = {".": "dot", "@": "at", "-": "dash", "_": "underscore", "+": "plus"}


def spell(address: str) -> str:
    """'jo.k@x.in' -> 'j o dot k at x dot i n': what Dora reads back, one letter at a time."""
    return " ".join(_SAY.get(c, c) for c in address if not c.isspace())


def new_code() -> str:
    return "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(CODE_LENGTH))


def normalize_code(spoken: str) -> str:
    """'bravo seven kilo...' or 'B7K-...' -> 'B7K...'. Codes never contain 0, O, 1 or I (REFERENCE_ALPHABET), so a
    misheard one simply fails to match and counts as a try."""
    return normalize_reference(spoken)


def code_hash(contact_id: str, code: str) -> bytes:
    """Bound to the contact, so one code's hash says nothing about another contact's."""
    return hashlib.sha256(f"{contact_id}:{code}".encode()).digest()


def new_link_token() -> str:
    # Telegram /start payloads allow 1-64 characters of [A-Za-z0-9_-]: token_urlsafe(32) gives 43.
    return secrets.token_urlsafe(32)


def link_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()
