"""A batch number that comes round again on a new delivery must still be filed."""
from datetime import date
from pathlib import Path

import pandas as pd

from batch_release.config import Settings, UserProfile
from batch_release.folder_finder import confirmation_name, has_confirmation
from batch_release.planner import READY, SKIPPED, Request, _filed_before, build_plan
from batch_release.report import LEGACY_LEDGER_NAME, load_submissions, record_submission

BATCH = "44216"


def _req(folders: list[Path]) -> Request:
    return Request(excel_row=2, batch=BATCH, product="P", license_raw="IL-146.13.33189.00",
                   license="146-13-33189-00", mfg_date=date(2026, 1, 1), expiry_date=date(2028, 1, 1),
                   lot_created=date(2026, 5, 1), decided_by="U1", ud_code="A", folders=folders)


def _prior(folders: list[Path], confirmation_folders: list[Path] | None = None) -> dict:
    entry = {"reference": "9001", "submitted_at": "2026-05-02 10:00:00", "folders": [str(f) for f in folders]}
    if confirmation_folders is not None:
        entry["confirmation_folders"] = [str(f) for f in confirmation_folders]
    return entry


def _screenshot(folder: Path) -> None:
    (folder / confirmation_name(BATCH, "9001")).write_bytes(b"png")


# The screenshot this app leaves in a batch folder is what proves that batch was really filed
def test_confirmation_screenshot_is_recognised_in_the_batch_folder(tmp_path: Path) -> None:
    _screenshot(tmp_path)
    assert has_confirmation(tmp_path, BATCH)


def test_folder_without_a_screenshot_is_not_confirmed(tmp_path: Path) -> None:
    (tmp_path / "COA 44216.pdf").write_bytes(b"x")
    assert not has_confirmation(tmp_path, BATCH)


# Another batch's screenshot says nothing about this one
def test_screenshot_of_another_batch_does_not_count(tmp_path: Path) -> None:
    _screenshot(tmp_path)
    assert not has_confirmation(tmp_path, "99999")


def test_folder_that_cannot_be_read_is_not_confirmed(tmp_path: Path) -> None:
    assert not has_confirmation(tmp_path / "gone", BATCH)


# Nothing was ever filed under this key, so there is nothing to say
def test_a_row_never_filed_before_is_filed_quietly(tmp_path: Path) -> None:
    assert _filed_before(_req([tmp_path]), []) == ("", "")


# The record plus the screenshot: this really is the same batch, filed already
def test_prior_filing_with_the_screenshot_in_place_is_skipped(tmp_path: Path) -> None:
    _screenshot(tmp_path)
    skip, note = _filed_before(_req([tmp_path]), [_prior([tmp_path], [tmp_path])])
    assert "already filed" in skip and "9001" in skip and note == ""


# The bug: a new delivery reusing the batch number and lot date has no screenshot, so it is filed anew
def test_prior_filing_without_a_screenshot_is_filed_as_a_new_batch(tmp_path: Path) -> None:
    skip, note = _filed_before(_req([tmp_path]), [_prior([tmp_path], [tmp_path])])
    assert skip == "" and str(tmp_path) in note and "new batch" in note


# Every folder of a multi-folder submission has to carry the proof before the row is skipped
def test_one_folder_missing_its_screenshot_is_enough_to_file_again(tmp_path: Path) -> None:
    one, two = tmp_path / "a", tmp_path / "b"
    one.mkdir()
    two.mkdir()
    _screenshot(one)
    skip, note = _filed_before(_req([one, two]), [_prior([one, two], [one, two])])
    assert skip == "" and str(two) in note and str(one) not in note


# A run that could not write the screenshot explains the missing file, so a missing file proves nothing
def test_a_failed_screenshot_copy_back_then_blocks_re_filing(tmp_path: Path) -> None:
    skip, note = _filed_before(_req([tmp_path]), [_prior([tmp_path], [])])
    assert "could not be saved" in skip and note == ""


# Older journal lines predate the field entirely; they fall back to the screenshot rule
def test_a_record_without_the_new_field_still_uses_the_screenshot(tmp_path: Path) -> None:
    assert _filed_before(_req([tmp_path]), [_prior([tmp_path])])[0] == ""
    _screenshot(tmp_path)
    assert "already filed" in _filed_before(_req([tmp_path]), [_prior([tmp_path])])[0]


def _one_row_plan(tmp_path: Path, submissions: dict[str, list[dict]]) -> list[Request]:
    pd.DataFrame({
        "Batch": [BATCH], "MFG Date": ["2026-01-01"], "Expiry Date": ["2028-01-01"],
        "GI External License number": ["IL-146.13.33189.00"], "Lot created on": ["2026-05-01"],
        "Usage dec. made by": ["U1"], "Short text for inspection object": ["P"], "UD code": ["A"],
    }).to_excel(tmp_path / "exp.xlsx", index=False)
    settings = Settings("x", tmp_path / "root", {"U1": UserProfile("U1", "u1")})
    return build_plan(tmp_path / "exp.xlsx", settings, submissions)


def _batch_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "root" / "u1" / f"{BATCH} 01.05.2026"
    (folder / "MOH_SUB").mkdir(parents=True)
    (folder / "MOH_SUB" / "COA.pdf").write_bytes(b"x")
    return folder


# End to end: record + screenshot in the folder is the one case that stops a row
def test_plan_skips_a_row_whose_folder_holds_the_confirmation(tmp_path: Path) -> None:
    folder = _batch_folder(tmp_path)
    _screenshot(folder)
    plan = _one_row_plan(tmp_path, {_req([]).key: [_prior([folder], [folder])]})
    assert plan[0].status == SKIPPED and "already filed" in plan[0].message


# End to end: same key on record, but the folder is bare — a new delivery that still has to be filed
def test_plan_files_a_recorded_key_again_when_the_folder_is_bare(tmp_path: Path) -> None:
    folder = _batch_folder(tmp_path)
    plan = _one_row_plan(tmp_path, {_req([]).key: [_prior([folder], [folder])]})
    assert plan[0].status == READY and "new batch" in plan[0].message
    assert plan[0].files == [folder / "MOH_SUB" / "COA.pdf"]


# The planner needs the whole record of each key, not just the key itself
def test_submissions_are_grouped_by_key(tmp_path: Path) -> None:
    for ref in ("9001", "9002"):
        record_submission(tmp_path, _req([tmp_path]), "exp.xlsx", ref, None, "Dudi")
    submissions = load_submissions(tmp_path)
    assert list(submissions) == [_req([]).key]
    assert [e["reference"] for e in submissions[_req([]).key]] == ["9001", "9002"]


# Runs from before the journal recorded the key alone, and still count as filed
def test_the_legacy_ledger_is_still_read(tmp_path: Path) -> None:
    (tmp_path / LEGACY_LEDGER_NAME).write_text(f"key\n{_req([]).key}\n", encoding="utf-8")
    assert list(load_submissions(tmp_path)) == [_req([]).key]
