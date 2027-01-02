"""Mask personal data before text reaches an LLM, a log or the database (policy PII-1)."""

from __future__ import annotations

import re

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# 13-19 digits, optionally split by spaces or dashes (card numbers)
CARD = re.compile(r"(?<![\w-])(?:\d[ -]?){12,18}\d\b")
# phone numbers: optional +country code, then at least 9 more digits with separators
PHONE = re.compile(r"(?<![\w-])(?:\+\d{1,3}[ -]?)?(?:\(?\d{2,5}\)?[ -]?){2,4}\d{3,5}\b")
# The (?<![\w-]) guards stop ids like "fraud-gr-202612191855" or "TXN-000123" counting as numbers.
# The report's evidence index shows the first 12 characters of each SHA-256. A few of them are digits only.
FINGERPRINT = re.compile(r"`[0-9a-f]{12}…`")


def _digits(s: str) -> int:
    return sum(ch.isdigit() for ch in s)


def mask_pii(text: str, names: list[str] | None = None) -> tuple[str, dict[str, int]]:
    """Return the masked text and a count of what was masked."""
    counts = {"email": 0, "card": 0, "phone": 0, "name": 0}

    def sub_email(m: re.Match) -> str:
        counts["email"] += 1
        return "[EMAIL]"

    def sub_card(m: re.Match) -> str:
        if _digits(m.group()) < 13:
            return m.group()
        counts["card"] += 1
        return "[CARD]"

    def sub_phone(m: re.Match) -> str:
        if _digits(m.group()) < 10:
            return m.group()
        counts["phone"] += 1
        return "[PHONE]"

    out = EMAIL.sub(sub_email, text)
    out = CARD.sub(sub_card, out)
    out = PHONE.sub(sub_phone, out)

    for full in names or []:
        parts = [full] + full.split()
        for part in sorted(set(parts), key=len, reverse=True):
            if len(part) < 3:
                continue
            pattern = re.compile(rf"(?<![\w-]){re.escape(part)}(?![\w-])", re.IGNORECASE)
            out, n = pattern.subn("[NAME]", out)
            counts["name"] += n
    out = re.sub(r"\[NAME\](\s+\[NAME\])+", "[NAME]", out)
    return out, counts


def contains_pii(text: str, names: list[str] | None = None) -> bool:
    """True if any unmasked personal data is still present."""
    text = FINGERPRINT.sub("", text)
    if EMAIL.search(text):
        return True
    if any(_digits(m.group()) >= 13 for m in CARD.finditer(text)):
        return True
    if any(_digits(m.group()) >= 10 for m in PHONE.finditer(text)):
        return True
    for full in names or []:
        for part in [full] + full.split():
            if len(part) >= 3 and re.search(rf"(?<![\w-]){re.escape(part)}(?![\w-])", text, re.IGNORECASE):
                return True
    return False
