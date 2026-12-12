"""Hides sensitive values in text before the model sees it (PROJECT.md 4.3, threat T7).

Three kinds, the ones the system really holds: customer emails, card-like
numbers and merchant IDs. Each value is replaced by a stand-in such as
[merchant:7f3a2c], made from the value and a secret key. The same value always
gets the same stand-in, so the agent can still see "every error is for one
merchant"; without the key, nobody can work back to the value (D76).

Redaction runs on text, at the one place text leaves for the model (D77), so
what is checked is exactly what is sent: tool results, the alert, error
messages, all of it.
"""

import hashlib
import hmac
import re

# Before and after a match: no letter or digit, so digits inside a hex trace ID
# or a longer number are left alone; and no decimal point between digits, so
# the fraction in 0.30000000000000004 is not taken for a card
_START = r"(?<![A-Za-z0-9])(?<!\d\.)"
_END = r"(?![A-Za-z0-9])(?!\.\d)"

# In this order: an email can hold a long run of digits (user4111111111111111@...),
# so emails are replaced before the card pattern looks at what is left
PATTERNS = [
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("merchant", re.compile(_START + r"MRC\d{6}" + _END)),
    (
        "card",
        re.compile(
            _START + r"(?:\d{12,19}"  # one run of digits
            # Groups of four, the last one or two shorter: 4111 1111 1111 1111 (16),
            # 4111 1111 1111 1111 111 (19)
            r"|\d{4}([ -])\d{4}\1\d{4}\1\d{1,4}(?:\1\d{1,3})?"
            # 4-6-5 and 4-6-4: American Express 3782 822463 10005, Diners 3056 930902 5904
            r"|\d{4}([ -])\d{6}\2\d{4,5})" + _END
        ),
    ),
]


class Redactor:
    def __init__(self, key: bytes):
        # Without a secret key a stand-in is just a hash, and the values are
        # easy to guess and hash in turn: there are only 50 merchant IDs
        if not key:
            raise ValueError("redaction needs a non-empty key")
        self._key = key

    def redact(self, text: str) -> str:
        for kind, pattern in PATTERNS:
            text = pattern.sub(
                lambda match, kind=kind: self._stand_in(kind, match[0]), text
            )
        return text

    def _stand_in(self, kind: str, value: str) -> str:
        # One value, one stand-in, however it is written: emails ignore case,
        # cards ignore the spaces or dashes between groups
        if kind == "email":
            value = value.lower()
        elif kind == "card":
            value = re.sub(r"[ -]", "", value)
        digest = hmac.new(
            self._key, f"{kind}:{value}".encode(), hashlib.sha256
        ).hexdigest()
        return f"[{kind}:{digest[:6]}]"
