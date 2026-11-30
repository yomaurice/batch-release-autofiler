"""Turning the SAP Excel export into a validated list of requests to file."""
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from .config import Settings
from .folder_finder import FolderIndex, has_confirmation, select_attachments
from .license import LicenseFormatError, to_portal_license

READY = "READY"
SKIPPED = "SKIPPED"
NEEDS_ATTENTION = "NEEDS_ATTENTION"


@dataclass
class Request:
    excel_row: int
    batch: str
    product: str
    license_raw: str
    license: str
    mfg_date: date | None
    expiry_date: date | None
    lot_created: date | None
    decided_by: str
    ud_code: str = ""
    folders: list[Path] = field(default_factory=list)  # all matching folders, used as one
    files: list[Path] = field(default_factory=list)
    upload_names: list[str] = field(default_factory=list)  # name each file went up under, after filing
    status: str = READY
    message: str = ""
    attach_rule: str = ""

    # Key used to recognise a request that was already filed in an earlier run
    @property
    def key(self) -> str:
        lot = self.lot_created.isoformat() if self.lot_created else ""
        return f"{self.batch}|{self.license}|{lot}"


# Read the export and resolve each row into a Request (nothing is sent anywhere here).
# `submissions` is every request filed before, grouped by key (report.load_submissions).
# only_user restricts the plan to one person's rows — the guard that stops filing someone else's batches.
def build_plan(excel_path: Path, settings: Settings, submissions: dict[str, list[dict]],
               only_user: str | None = None) -> list[Request]:
    cols = settings.columns
    df = pd.read_excel(excel_path, dtype=str).fillna("")
    missing = [c for c in cols.values() if c not in df.columns]
    if missing:
        raise ValueError(f"columns not found in {excel_path.name}: {missing}")

    indexes: dict[str, FolderIndex | str] = {}
    seen: dict[str, int] = {}
    plan: list[Request] = []

    for i, row in df.iterrows():
        batch = row[cols["batch"]].strip()
        decided_by = row[cols["decided_by"]].strip().upper()
        if not batch:  # totals row / blank lines at the bottom of the export
            continue
        if settings.users and decided_by not in settings.users:
            continue
        if only_user and decided_by != only_user.upper():
            continue

        req = Request(
            excel_row=int(i) + 2,
            batch=batch,
            product=row[cols["product"]].strip(),
            license_raw=row[cols["license"]].strip(),
            license="",
            mfg_date=_as_date(row[cols["mfg_date"]]),
            expiry_date=_as_date(row[cols["expiry_date"]]),
            lot_created=_as_date(row[cols["lot_created"]]),
            decided_by=decided_by,
            ud_code=row[cols["ud_code"]].strip(),
        )
        plan.append(req)
        _validate(req, _index_for(decided_by, settings, indexes), seen, submissions)
    return plan


# Fill in license/folder/files and mark the row READY, SKIPPED or NEEDS_ATTENTION
def _validate(req: Request, index: FolderIndex | str,
              seen: dict[str, int], submissions: dict[str, list[dict]]) -> None:
    if not req.ud_code:  # no usage decision yet
        req.status, req.message = SKIPPED, "UD code is empty"
        return
    try:
        req.license = to_portal_license(req.license_raw)
    except LicenseFormatError as exc:
        req.status, req.message = SKIPPED, str(exc)
        return
    if req.mfg_date is None or req.expiry_date is None:
        req.status, req.message = NEEDS_ATTENTION, "missing MFG or expiry date"
        return
    if req.key in seen:
        req.status, req.message = SKIPPED, f"duplicate of Excel row {seen[req.key]}"
        return
    seen[req.key] = req.excel_row
    prior = submissions.get(req.key, [])

    if isinstance(index, str):  # the user's folder could not be scanned
        req.status, req.message = (SKIPPED, "already filed in a previous run") if prior \
            else (NEEDS_ATTENTION, index)
        return
    match = index.find(req.batch, req.lot_created)
    if not match.folders:
        if prior:  # no folder to look in, so the record is all there is to go on
            req.status, req.message = SKIPPED, "already filed in a previous run"
            return
        listed = "; ".join(str(c) for c in match.candidates)
        req.status = NEEDS_ATTENTION
        req.message = match.problem + (f" [{listed}]" if listed else "")
        return
    req.folders = match.folders

    skip, note = _filed_before(req, prior)
    if skip:
        req.status, req.message = SKIPPED, skip
        return
    choice = select_attachments(match.folders, req.batch)
    req.files, req.attach_rule = choice.files, choice.rule
    if choice.problem:
        req.status, req.message = NEEDS_ATTENTION, choice.problem
    elif note:
        req.message = note


# Was this batch really filed already? The record alone is not enough: a batch number can come round
# again on a new delivery with the same lot date, which makes a new row look like an old one. What marks
# a batch as done is the confirmation screenshot this app saves into its folder after a real send, so a
# folder without one holds a batch that still has to be filed.
# Returns (reason to skip the row, note to show on a row that is filed anyway).
def _filed_before(req: Request, prior: list[dict]) -> tuple[str, str]:
    if not prior:
        return "", ""
    when = "; ".join(f"request {e.get('reference') or '?'} on {(e.get('submitted_at') or '?')[:10]}"
                     for e in prior)
    missing = [f for f in req.folders if not has_confirmation(f, req.batch)]
    if not missing:
        return f"already filed ({when}), confirmation screenshot is in the batch folder", ""
    # A folder a previous run could not write the screenshot into explains itself, so it is no evidence
    # either way: nothing is re-filed on the strength of a copy that is known to have failed. This is
    # judged per folder, so one folder that refused a copy never blocks the others.
    unexplained = [f for f in missing if not _copy_failed_for(f, prior)]
    if not unexplained:
        return (f"already filed ({when}); the confirmation screenshot could not be saved to "
                + "; ".join(str(f) for f in missing) + " back then, so the folder cannot be used to check"), ""
    return "", (f"a batch {req.batch} with this lot date was filed before ({when}), but "
                + "; ".join(str(f) for f in unexplained) + " holds no confirmation screenshot — "
                "treated as a new batch that still has to be filed")


# Did a previous run file this batch from that folder and fail to copy the confirmation into it?
def _copy_failed_for(folder: Path, prior: list[dict]) -> bool:
    name = str(folder)
    return any(name in (e.get("folders") or []) and "confirmation_folders" in e
               and name not in e["confirmation_folders"] for e in prior)


# Scan each user's personal folder once (root/<folder name>); a scan error is kept as a message
def _index_for(user: str, settings: Settings, cache: dict[str, "FolderIndex | str"]) -> "FolderIndex | str":
    if user not in cache:
        profile = settings.users.get(user)
        sub = profile.folder if profile else None
        root = settings.attachments_root / sub if sub else settings.attachments_root
        try:
            cache[user] = FolderIndex(root, settings.folder_search_depth)
        except FileNotFoundError:
            cache[user] = f"folder for user {user} not found: {root}"
    return cache[user]


# Excel cells arrive as text like '2026-04-15 00:00:00'; anything unparsable becomes None
def _as_date(value: str) -> date | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).date()
    except ValueError:
        parsed = pd.to_datetime(value, dayfirst=True, errors="coerce")
        return None if pd.isna(parsed) else parsed.date()
