"""Keeps phone numbers out of every log line.

Two layers: callers' text is never passed to a logger, and everything that is logged goes
through `mask_phones` as the last step, including tracebacks and uvicorn's own lines.
"""

import logging
import re

MASK = "[phone hidden]"

_BANGLA_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_GAP = r"[\s().\-]{0,3}"

# Bangladeshi mobile numbers, with or without the country code, in any common spacing.
_BD_MOBILE = rf"(?:(?:\+|00)?880{_GAP})?0?1{_GAP}[3-9](?:{_GAP}\d){{8}}"
# Any other number written in international form.
_INTERNATIONAL = rf"\+\d(?:{_GAP}\d){{7,13}}"
# Byte City writes its numbers with the operator's digits left out: 01XXX-123456.
_CITY_FORMAT = rf"01[Xx]{{3}}{_GAP}\d{{6}}"
_PHONE = re.compile(rf"(?<![\w+])(?:{_INTERNATIONAL}|{_BD_MOBILE}|{_CITY_FORMAT})(?!\d)")


def mask_phones(text: str) -> str:
    """Replace phone numbers written in English or Bangla digits."""
    # Each Bangla digit maps to one character, so positions match the original text.
    readable = text.translate(_BANGLA_DIGITS)
    pieces, end = [], 0
    for match in _PHONE.finditer(readable):
        pieces += [text[end : match.start()], MASK]
        end = match.end()
    return "".join(pieces) + text[end:]


class PhoneMaskingFormatter(logging.Formatter):
    """Masks the finished line, so arguments and tracebacks are covered too."""

    def format(self, record: logging.LogRecord) -> str:
        return mask_phones(super().format(record))


def configure_logging(level: int = logging.INFO) -> None:
    """Route the application's and uvicorn's logs through one masking handler."""
    handler = logging.StreamHandler()
    handler.setFormatter(PhoneMaskingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
    # httpx logs every URL at INFO; City API paths carry account ids we don't need repeated.
    logging.getLogger("httpx").setLevel(logging.WARNING)
