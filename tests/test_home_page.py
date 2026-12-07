"""Finding the portal home page: the tab strip is called אצוות, and is not the only way of telling."""
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from batch_release.config import DEFAULT_BATCH_TAB, DEFAULT_PORTAL_URL, load_settings
from batch_release.portal import Portal, tab_candidates


def _portal(**attrs: object) -> Portal:
    portal = object.__new__(Portal)
    portal.settings = SimpleNamespace(batch_tab=DEFAULT_BATCH_TAB)
    portal.__dict__.update(attrs)
    return portal


class _Tab:
    def __init__(self) -> None:
        self.clicked = False

    def click(self) -> None:
        self.clicked = True


# ---- the tab's name -----------------------------------------------------------------------------

# The portal's own tab strip reads אצוות; a single request is an אצווה
def test_the_tab_is_the_plural() -> None:
    assert DEFAULT_BATCH_TAB == "אצוות"


# config.yaml is written once and never refreshed, so one naming either spelling has to find the tab
@pytest.mark.parametrize("configured", ["אצוות", "אצווה"])
def test_both_spellings_are_looked_for(configured: str) -> None:
    looked_for = tab_candidates(configured)
    assert any("אצוות" in spec for spec in looked_for)
    assert any("אצווה" in spec for spec in looked_for)


# Whatever is in config.yaml comes first: a portal that renames the tab is a config edit, not a build
def test_the_configured_name_is_tried_first() -> None:
    assert tab_candidates("בקשות שלי")[0] == "role:tab=בקשות שלי"


# Only אצווה / אצוות has a second spelling worth trying; any other name is taken as written
def test_a_renamed_tab_is_looked_for_as_written() -> None:
    assert tab_candidates("בקשות") == ["role:tab=בקשות", "role:link=בקשות", "exact:בקשות"]


# ---- being on the home page ---------------------------------------------------------------------

# What the app needs is 'להגשת הבקשה' and its dropdowns; the tab strip is only a second way of telling
def test_the_request_panel_alone_means_the_home_page_is_open() -> None:
    portal = _portal(_first_visible=lambda key, timeout_ms=0: object() if key == "request_button" else None)
    assert portal._home_ready(timeout_ms=100) is True


def test_the_tab_strip_alone_also_counts() -> None:
    portal = _portal(_first_visible=lambda key, timeout_ms=0: object() if key == "batch_tab" else None)
    assert portal._home_ready(timeout_ms=100) is True


def test_neither_means_we_are_not_in_yet() -> None:
    assert _portal(_first_visible=lambda key, timeout_ms=0: None)._home_ready(timeout_ms=100) is False


# ---- opening the tab ----------------------------------------------------------------------------

def test_the_tab_is_clicked_when_it_is_found() -> None:
    tab = _Tab()
    portal = _portal(_first_visible=lambda key, timeout_ms=0: tab if key == "batch_tab" else None,
                     _page=lambda: SimpleNamespace(wait_for_timeout=lambda ms: None))
    portal._open_batch_tab()
    assert tab.clicked


# The portal opens on that tab anyway, so an unmatched tab strip is no reason to stop
def test_an_unmatched_tab_strip_is_not_fatal_when_the_panel_is_there() -> None:
    portal = _portal(_first_visible=lambda key, timeout_ms=0: object() if key == "request_button" else None)
    portal._open_batch_tab()        # no exception


def test_neither_the_tab_nor_the_panel_is_an_error() -> None:
    portal = _portal(_first_visible=lambda key, timeout_ms=0: None)
    with pytest.raises(RuntimeError, match="להגשת הבקשה"):
        portal._open_batch_tab()


# ---- the address in an old config.yaml -----------------------------------------------------------

# A config.yaml written before the portal was rewritten still names the old site, which only redirects
def test_the_retired_portal_address_is_replaced(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"portal_url": "https://qpbatchrelease.health.gov.il/batch-release",
                                    "attachments_root": str(tmp_path), "users": {"U1": "Dudi"}}),
                    encoding="utf-8")
    assert load_settings(path).portal_url == DEFAULT_PORTAL_URL


def test_an_address_of_your_own_is_left_alone(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"portal_url": "https://staging.example.gov.il/",
                                    "attachments_root": str(tmp_path), "users": {"U1": "Dudi"}}),
                    encoding="utf-8")
    assert load_settings(path).portal_url == "https://staging.example.gov.il/"
