"""The portal's file-name rule, and what the app uploads when a file breaks it."""
import re
from pathlib import Path

import pytest

from batch_release.config import (DEFAULT_BATCH_TAB, DEFAULT_PORTAL_URL, DEFAULT_REQUEST_TYPE_OPTION,
                                  DEFAULT_UNIT_OPTION, DEFAULT_UPLOAD_NAME_PATTERN)
from batch_release.portal import _as_candidates, portal_file_name

ALLOWED = re.compile(DEFAULT_UPLOAD_NAME_PATTERN)
LICENSE = "146-13-33189-00"


def name_for(file_name: str, index: int = 1) -> str:
    return portal_file_name(Path("C:/batches") / file_name, LICENSE, index, ALLOWED)


# Names the portal takes as they are: letters (both alphabets), digits, space and  ) ( . _ -
@pytest.mark.parametrize("file_name", [
    "44216.pdf",
    "OK 3rd P replenish (2) data logger.pdf",
    "report-2026_05.pdf",
    "COA 44216.pdf",
    "תעודת אנליזה.pdf",
])
def test_acceptable_names_are_uploaded_unchanged(file_name: str) -> None:
    assert name_for(file_name) == file_name


# Anything else goes up named after the product, numbered so the files of one request stay apart
@pytest.mark.parametrize("file_name", [
    "COA, batch 44216.pdf",          # comma
    "data logger 25.05.2026 #3.pdf",  # hash
    "QC & release.pdf",              # ampersand
    "analysis@site.pdf",             # at sign
    "report 15:30.pdf",              # colon
    "דו''ח אצווה.pdf",                # apostrophes
])
def test_rejected_names_become_the_product_number(file_name: str) -> None:
    assert name_for(file_name, index=2) == f"{LICENSE} 2.pdf"


def test_name_longer_than_the_portal_allows_is_replaced() -> None:
    assert name_for("a" * 120 + ".pdf") == f"{LICENSE} 1.pdf"


# Every file of a request gets its own number, so the log ties each upload back to one original
def test_each_file_of_a_request_gets_its_own_number() -> None:
    names = [name_for("COA, 1.pdf", 1), name_for("logger, 2.pdf", 2), name_for("ok 3.pdf", 3)]
    assert names == [f"{LICENSE} 1.pdf", f"{LICENSE} 2.pdf", "ok 3.pdf"]


# A product number is always portal-safe, but never build a name out of one that is not
def test_unusable_product_number_falls_back_to_a_safe_name() -> None:
    assert portal_file_name(Path("a,b.pdf"), "???", 1, ALLOWED) == "attachment 1.pdf"


# config.yaml may give one selector or a list; inside, every entry is a list of candidates
def test_selector_overrides_accept_one_value_or_many() -> None:
    assert _as_candidates({"batch_number": "#b"}) == {"batch_number": ["#b"]}
    assert _as_candidates({"batch_tab": ["a", "b"]}) == {"batch_tab": ["a", "b"]}
    assert _as_candidates({}) == {}


# The choices the app makes on the new, tab-based home page
def test_portal_defaults_point_at_the_new_site() -> None:
    assert DEFAULT_PORTAL_URL == "https://pharmaceuticalil.health.gov.il/"
    assert DEFAULT_BATCH_TAB == "אצוות"
    assert DEFAULT_UNIT_OPTION == "המכון לביקורת ותקינה"
    assert DEFAULT_REQUEST_TYPE_OPTION == "אצווה לתכשיר רשום"
