"""The run log, and the zip you send when a run goes wrong."""
import logging
import zipfile
from pathlib import Path

import pytest

from batch_release import applog
from batch_release.applog import LOG_NAME, collect_diagnostics, diagnostic_files, start_logging


@pytest.fixture(autouse=True)
def _clean_logging():
    """Each test starts with no handler of ours attached, and leaves none behind."""
    yield
    root = logging.getLogger()
    if applog._handler is not None:
        root.removeHandler(applog._handler)
        applog._handler.close()
    applog._handler = applog._log_path = None


def _results(tmp_path: Path, *names: str) -> Path:
    results = tmp_path / "results"
    (results / "screenshots").mkdir(parents=True)
    for name in names:
        path = results / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
    return results


# ---- the log ------------------------------------------------------------------------------------

def test_what_the_app_does_lands_in_the_run_log(tmp_path: Path) -> None:
    results = _results(tmp_path)
    path = start_logging(results, "a run")
    logging.getLogger("batch_release.test").info("batch 44216 was sent")
    assert path == results / LOG_NAME
    assert "batch 44216 was sent" in path.read_text(encoding="utf-8")


# One run after another appends: the log is the history of the install, not of one run
def test_the_log_is_appended_to_not_replaced(tmp_path: Path) -> None:
    results = _results(tmp_path)
    start_logging(results, "first run")
    logging.getLogger("batch_release.test").info("the first thing")
    start_logging(results, "second run")
    logging.getLogger("batch_release.test").info("the second thing")
    text = (results / LOG_NAME).read_text(encoding="utf-8")
    assert "the first thing" in text and "the second thing" in text


# Starting it again must not write every line twice
def test_starting_twice_does_not_double_every_line(tmp_path: Path) -> None:
    results = _results(tmp_path)
    start_logging(results, "first")
    start_logging(results, "second")
    logging.getLogger("batch_release.test").info("said once")
    assert (results / LOG_NAME).read_text(encoding="utf-8").count("said once") == 1


# Point it at another results folder (the folder was changed in Settings) and the log follows
def test_the_log_follows_the_results_folder(tmp_path: Path) -> None:
    first, second = _results(tmp_path / "a"), _results(tmp_path / "b")
    start_logging(first, "before")
    start_logging(second, "after")
    logging.getLogger("batch_release.test").info("only in the new one")
    assert "only in the new one" in (second / LOG_NAME).read_text(encoding="utf-8")
    assert "only in the new one" not in (first / LOG_NAME).read_text(encoding="utf-8")


# ---- the diagnostics bundle ----------------------------------------------------------------------

def test_the_bundle_holds_the_logs_and_the_journal(tmp_path: Path) -> None:
    results = _results(tmp_path, LOG_NAME, "website_messages.log", "app_errors.log", "submissions.jsonl")
    config = tmp_path / "config.yaml"
    config.write_text("portal_url: x", encoding="utf-8")
    bundle = collect_diagnostics(results, config)
    with zipfile.ZipFile(bundle) as zf:
        held = set(zf.namelist())
    assert {LOG_NAME, "website_messages.log", "app_errors.log", "submissions.jsonl",
            "config.yaml", "about.txt"} <= held


# The login screenshots show the ID number that was typed, so they can be left out
def test_screenshots_can_be_left_out(tmp_path: Path) -> None:
    results = _results(tmp_path, LOG_NAME, "screenshots/20260101_120000_login.png")
    with zipfile.ZipFile(collect_diagnostics(results, include_screenshots=True)) as zf:
        assert any(n.endswith("_login.png") for n in zf.namelist())
    with zipfile.ZipFile(collect_diagnostics(results, include_screenshots=False)) as zf:
        assert not any(n.endswith(".png") for n in zf.namelist())


# Only the newest result workbooks are worth sending
def test_only_the_latest_result_files_are_taken(tmp_path: Path) -> None:
    results = _results(tmp_path, *(f"results_{n}.xlsx" for n in range(6)))
    taken = [p.name for p in diagnostic_files(results) if p.suffix == ".xlsx"]
    assert len(taken) == 3


# A bundle made twice in a row must not swallow the first one
def test_an_earlier_bundle_is_not_put_inside_the_next(tmp_path: Path) -> None:
    results = _results(tmp_path, LOG_NAME)
    first = collect_diagnostics(results)
    with zipfile.ZipFile(collect_diagnostics(results)) as zf:
        assert first.name not in zf.namelist()


def test_a_results_folder_with_nothing_in_it_still_gives_a_bundle(tmp_path: Path) -> None:
    bundle = collect_diagnostics(tmp_path / "results")
    with zipfile.ZipFile(bundle) as zf:
        assert zf.namelist() == ["about.txt"]
