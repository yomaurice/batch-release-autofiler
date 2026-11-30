"""Reading the request number off the portal, renaming MOH_SUB files, and what the journal records."""
import json
from datetime import date
from pathlib import Path

from batch_release.planner import Request
from batch_release.portal import (CONFIRMED_RE, _find_reference, _in_moh_sub, _reference_from_replies,
                                  _rename_in_place)
from batch_release.report import JOURNAL_NAME, load_submissions, record_submission


def _req(files: list[Path] | None = None, upload_names: list[str] | None = None) -> Request:
    return Request(excel_row=2, batch="44216", product="P", license_raw="IL-146.13.33189.00",
                   license="146-13-33189-00", mfg_date=date(2026, 1, 1), expiry_date=date(2028, 1, 1),
                   lot_created=date(2026, 5, 1), decided_by="U1", ud_code="A",
                   files=files or [], upload_names=upload_names or [])


def _entry(results: Path) -> dict:
    return json.loads((results / JOURNAL_NAME).read_text(encoding="utf-8").splitlines()[-1])


# ---- the request number ----------------------------------------------------------------------------

# The submit call answers last, so its number is the request's — found scanning from the end
def test_the_number_comes_from_the_last_answer() -> None:
    replies = ['200 https://x/api/search {"objId": "1112223"}', '200 https://x/api/submit {"requestId":"4455667"}']
    assert _reference_from_replies(replies) == "4455667"


# A bare 'id' is in almost every payload, so it would make an unrelated call look like a confirmation
def test_a_bare_id_is_not_a_request_number() -> None:
    assert _reference_from_replies(['200 https://x/api/lookup {"id": 12345}']) == ""
    assert _reference_from_replies(['200 https://x/api/submit {"requestId": 12345}']) == "12345"


# Only a 2xx answer means the portal took the request; a failed call's number is not one
def test_a_failed_answer_is_ignored() -> None:
    replies = ['200 https://x/api/search {"objId": 1234567}', '500 https://x/api/submit {"requestId":"9999999"}']
    assert _reference_from_replies(replies) == "1234567"


def test_no_number_anywhere_gives_nothing() -> None:
    assert _reference_from_replies(['200 https://x/api/submit {"ok": true}', '404 https://x/api/a {"id":"123"}']) == ""


# The number on the real confirmation page: 'התקבלה בקשה לשחרור אצווה שמספרה : 1234567'
def test_the_number_is_read_from_the_confirmation_text() -> None:
    assert _find_reference("התקבלה בקשה לשחרור אצווה שמספרה : 1234567") == "1234567"


def test_the_older_wording_still_works() -> None:
    assert _find_reference("מספר בקשה 998877") == "998877"


def test_text_without_a_number_gives_nothing() -> None:
    assert _find_reference("הבקשה נשלחה") == ""


# Nothing is reported as sent unless the portal says it took the request
def test_the_confirmation_wording_is_recognised() -> None:
    assert CONFIRMED_RE.search("התקבלה בקשה לשחרור אצווה שמספרה : 1234567")


def test_a_failure_message_is_not_a_confirmation() -> None:
    assert not CONFIRMED_RE.search("נסיון להגשת בקשה נכשל. אנא נסה שוב")


# ---- renaming for upload ---------------------------------------------------------------------------

# Files in MOH_SUB were put there to be filed and nothing else reads them, so they are renamed in place
def test_a_file_in_moh_sub_is_recognised(tmp_path: Path) -> None:
    sub = tmp_path / "MOH_SUB"
    sub.mkdir()
    assert _in_moh_sub(sub / "a.pdf")


def test_a_file_outside_moh_sub_is_not(tmp_path: Path) -> None:
    assert not _in_moh_sub(tmp_path / "44216" / "a.pdf")


def test_renaming_leaves_the_file_in_its_own_folder(tmp_path: Path) -> None:
    source = tmp_path / "COA, 44216.pdf"
    source.write_bytes(b"x")
    target = _rename_in_place(source, "146-13-33189-00 1.pdf")
    assert target == tmp_path / "146-13-33189-00 1.pdf"
    assert target.is_file() and not source.exists()


# Two files of one request can want the same name; the second takes the next number
def test_a_taken_name_is_bumped(tmp_path: Path) -> None:
    (tmp_path / "146-13-33189-00 1.pdf").write_bytes(b"x")
    source = tmp_path / "QC & release.pdf"
    source.write_bytes(b"y")
    assert _rename_in_place(source, "146-13-33189-00 1.pdf").name == "146-13-33189-00 1-2.pdf"


def test_bumping_keeps_stepping_up(tmp_path: Path) -> None:
    for name in ("146-13-33189-00 1.pdf", "146-13-33189-00 1-2.pdf"):
        (tmp_path / name).write_bytes(b"x")
    source = tmp_path / "a,b.pdf"
    source.write_bytes(b"y")
    assert _rename_in_place(source, "146-13-33189-00 1.pdf").name == "146-13-33189-00 1-3.pdf"


# ---- what the journal records ----------------------------------------------------------------------

# Which folders the screenshot actually reached, so a later run knows a missing one means a failed copy
def test_the_folders_the_screenshot_reached_are_recorded(tmp_path: Path) -> None:
    folders = [tmp_path / "a", tmp_path / "b"]
    req = _req()
    req.folders = folders
    record_submission(tmp_path, req, "exp.xlsx", "9001", None, "Dudi", confirmation_folders=folders[:1])
    assert _entry(tmp_path)["confirmation_folders"] == [str(folders[0])]


def test_the_recorded_folders_are_read_back(tmp_path: Path) -> None:
    req = _req()
    req.folders = [tmp_path / "a"]
    record_submission(tmp_path, req, "exp.xlsx", "9001", None, "Dudi", confirmation_folders=[])
    assert load_submissions(tmp_path)[req.key][0]["confirmation_folders"] == []


# A caller that does not say where the screenshot went leaves the field out altogether: an empty list
# means 'it reached nowhere', which the planner reads as 'the copy failed', and 'unknown' must not say that
def test_omitting_the_argument_leaves_the_field_out(tmp_path: Path) -> None:
    record_submission(tmp_path, _req(), "exp.xlsx", "9001", None, "Dudi")
    assert "confirmation_folders" not in _entry(tmp_path)


# The log must show what the portal actually received, renames and all
def test_the_log_records_the_names_the_files_went_up_under(tmp_path: Path) -> None:
    req = _req(files=[tmp_path / "COA, 1.pdf"], upload_names=["COA, 1.pdf -> 146-13-33189-00 1.pdf"])
    record_submission(tmp_path, req, "exp.xlsx", "9001", None, "Dudi")
    assert _entry(tmp_path)["files"] == ["COA, 1.pdf -> 146-13-33189-00 1.pdf"]


# Nothing was uploaded (a dry run, or a row that failed before the files went up): fall back to the files
def test_the_log_falls_back_to_the_file_names(tmp_path: Path) -> None:
    record_submission(tmp_path, _req(files=[tmp_path / "COA 44216.pdf"]), "exp.xlsx", "9001", None, "Dudi")
    assert _entry(tmp_path)["files"] == ["COA 44216.pdf"]
