"""The run log, and the one zip you send when something goes wrong.

Everything the app does is appended to `results\\run.log` (rotated, so it never grows without end).
When a run misbehaves, **Save diagnostics** in the app collects that log, the website's own messages,
the submissions journal, config.yaml and the latest result files into a single zip to pass on.
"""
import logging
import platform
import sys
import zipfile
from collections.abc import Iterable
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_NAME = "run.log"
LOG_MAX_BYTES = 2_000_000
LOG_BACKUPS = 3
DIAGNOSTICS_PREFIX = "diagnostics"
SCREENSHOTS_IN_BUNDLE = 40          # the most recent ones; older runs are rarely what you are asked for

_handler: RotatingFileHandler | None = None
_log_path: Path | None = None


# Start (or point at a new folder) the run log, and head it with what is about to happen. Safe to call
# as often as you like: the handler is only built once per results folder.
def start_logging(results_dir: Path, what: str) -> Path:
    global _handler, _log_path
    path = results_dir / LOG_NAME
    if _handler is None or _log_path != path:
        results_dir.mkdir(parents=True, exist_ok=True)
        root = logging.getLogger()
        if _handler is not None:
            root.removeHandler(_handler)
            _handler.close()
        _handler = RotatingFileHandler(path, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS,
                                       encoding="utf-8", delay=True)
        _handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s %(name)-22s %(message)s",
                                                datefmt="%Y-%m-%d %H:%M:%S"))
        root.addHandler(_handler)
        root.setLevel(logging.INFO)
        logging.getLogger("PIL").setLevel(logging.WARNING)       # noisy, and never about this app
        _log_path = path
    logging.getLogger("batch_release").info(
        "=== %s | %s | Python %s | %s", what, platform.platform(), platform.python_version(),
        "packaged app" if getattr(sys, "frozen", False) else "source checkout")
    return path


def log_path(results_dir: Path) -> Path:
    return results_dir / LOG_NAME


# Everything needed to work out what went wrong, in one file. Screenshots can be left out: they say far
# more than the logs do, but the login ones show the ID number that was typed into the portal.
def collect_diagnostics(results_dir: Path, config_path: Path | None = None,
                        include_screenshots: bool = True) -> Path:
    results_dir.mkdir(parents=True, exist_ok=True)
    target = results_dir / f"{DIAGNOSTICS_PREFIX}_{datetime.now():%Y%m%d_%H%M%S}.zip"
    files = diagnostic_files(results_dir, config_path, include_screenshots)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
        for path in files:
            try:
                bundle.write(path, _arcname(path, results_dir))
            except OSError:
                continue          # a file held open by Excel is not worth losing the rest of the zip for
        bundle.writestr("about.txt", _about(files, include_screenshots))
    return target


# The files that go into the bundle, newest last-written first within each kind
def diagnostic_files(results_dir: Path, config_path: Path | None = None,
                     include_screenshots: bool = True) -> list[Path]:
    names = [LOG_NAME, *(f"{LOG_NAME}.{n}" for n in range(1, LOG_BACKUPS + 1)),
             "website_messages.log", "app_errors.log", "submissions.jsonl"]
    files = [results_dir / name for name in names]
    files += [results_dir.parent / "selftest.txt"]
    if config_path is not None:
        files.append(config_path)
    files = [p for p in files if p.is_file()]
    files += _newest(results_dir.glob("*.xlsx"), 3)
    if include_screenshots:
        files += _newest((results_dir / "screenshots").glob("*.png"), SCREENSHOTS_IN_BUNDLE)
    return files


def _newest(paths: Iterable[Path], keep: int) -> list[Path]:
    found = [p for p in paths if p.is_file()]
    found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return found[:keep]


# Keep the folder structure of the results folder; anything from outside it goes in at the top
def _arcname(path: Path, results_dir: Path) -> str:
    try:
        return str(path.relative_to(results_dir))
    except ValueError:
        return path.name


def _about(files: list[Path], include_screenshots: bool) -> str:
    lines = [f"Batch Release Autofiler diagnostics, {datetime.now():%Y-%m-%d %H:%M:%S}",
             f"{platform.node()} | {platform.platform()} | Python {platform.python_version()}",
             "packaged app" if getattr(sys, "frozen", False) else "source checkout",
             "",
             "Screenshots included (the login ones show the ID number that was typed)."
             if include_screenshots else "Screenshots left out on purpose.",
             "", "Files:"]
    lines += [f"  {p.name}" for p in files]
    return "\n".join(lines) + "\n"
