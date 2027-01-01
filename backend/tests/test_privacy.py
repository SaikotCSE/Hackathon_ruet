import io
import logging

import pytest

from app.privacy import MASK, PhoneMaskingFormatter, mask_phones


@pytest.mark.parametrize(
    "phone",
    [
        "01712345678",
        "01XXX-123456",
        "+8801712345678",
        "8801712345678",
        "008801712345678",
        "+880 1712-345678",
        "01712 345 678",
        "(017) 1234-5678",
        "০১৭১২৩৪৫৬৭৮",
        "+৮৮০১৭১২৩৪৫৬৭৮",
        "+1 415 555 0123",
    ],
)
def test_phone_numbers_are_masked(phone):
    masked = mask_phones(f"call {phone} now")
    assert MASK in masked
    assert not any(char.isdigit() for char in masked)


@pytest.mark.parametrize(
    "text",
    [
        "2027-01-01 09:51:21 event E-1042 run R-1",
        "froze 85000 BDT in DW-20418833",
        "transfer T-0171234 amount 1200000",
        "took 0.153 s, status 200",
        "৮৫০০০ টাকা",
    ],
)
def test_ordinary_log_lines_are_untouched(text):
    assert mask_phones(text) == text


def test_arguments_and_tracebacks_are_masked():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(PhoneMaskingFormatter("%(message)s"))
    logger = logging.getLogger("privacy-test")
    logger.addHandler(handler)
    logger.propagate = False
    try:
        raise ValueError("bad phone 01712345678")
    except ValueError:
        logger.exception("lookup failed for %s", "+8801812345678")
    assert "1712345678" not in stream.getvalue()
    assert "1812345678" not in stream.getvalue()
