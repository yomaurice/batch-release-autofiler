"""Loading of config.yaml into a typed settings object."""
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

# Where config.yaml and results\ live. In the packaged app (BatchRelease.exe) that is Documents\BatchRelease,
# so replacing the app folder with a newer build keeps your settings and records. BUNDLE_ROOT holds the
# files shipped with the app (config.example.yaml).
if getattr(sys, "frozen", False):
    PROJECT_ROOT = Path.home() / "Documents" / "BatchRelease"
    BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
else:
    PROJECT_ROOT = BUNDLE_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_COLUMNS = {
    "batch": "Batch",
    "mfg_date": "MFG Date",
    "expiry_date": "Expiry Date",
    "license": "GI External License number",
    "lot_created": "Lot created on",
    "decided_by": "Usage dec. made by",
    "product": "Short text for inspection object",
    "ud_code": "UD code",
}

MODES = ("dry-run", "confirm", "auto")

# The portal home page is tab-based: one tab per domain, and inside it two dropdowns (the unit, then the
# kind of request) before 'להגשת הבקשה' opens the form. These are the choices this app always makes.
DEFAULT_PORTAL_URL = "https://pharmaceuticalil.health.gov.il/"
RETIRED_PORTAL_HOSTS = ("qpbatchrelease.health.gov.il",)   # the portal before the rewrite
DEFAULT_BATCH_TAB = "אצוות"      # the tab strip says אצוות; a single request is an אצווה
DEFAULT_UNIT_OPTION = "המכון לביקורת ותקינה"
DEFAULT_REQUEST_TYPE_OPTION = "אצווה לתכשיר רשום"

# After the code sent to the phone, the portal asks which institute you are filing for ('לאיזה מוסד
# להתחבר?'). A browser that has answered it before remembers the answer, which is why it does not come up
# when you open the portal yourself; the app starts a clean browser every run, so it always does.
DEFAULT_INSTITUTE_OPTION = "טבע תעשיות פרמצבטיות בעמ"

# What the portal's own uploader accepts as an attachment file name (read from its settings):
# Hebrew or English letters, digits, space and  ) ( . _ -  , at most 100 characters. A file whose name
# breaks this is uploaded under a generated name instead — see portal.portal_file_name.
DEFAULT_UPLOAD_NAME_PATTERN = r"^[)(a-zA-Z._ א-ת0-9-]{1,100}$"


@dataclass
class UserProfile:
    """One person who files requests: their SAP name, folder on the share and identity on the portal."""
    sap_user: str
    folder: str | None = None        # sub-folder under attachments_root (None = search the whole root)
    display_name: str = ""           # shown in the app, e.g. 'Dudi'
    portal_name: str = ""            # name in the portal's 'שלום, <name>' greeting, used to verify the login

    @property
    def label(self) -> str:
        return f"{self.display_name or self.folder or self.sap_user} ({self.sap_user})"


@dataclass
class Settings:
    portal_url: str
    attachments_root: Path
    users: dict[str, UserProfile]
    columns: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_COLUMNS))
    folder_search_depth: int = 4
    portal_date_format: str = "%d/%m/%Y"
    browser_channel: str = "chrome"
    results_dir: Path = PROJECT_ROOT / "results"
    selectors: dict[str, str | list[str]] = field(default_factory=dict)
    batch_tab: str = DEFAULT_BATCH_TAB
    unit_option: str = DEFAULT_UNIT_OPTION
    request_type_option: str = DEFAULT_REQUEST_TYPE_OPTION
    institute_option: str = DEFAULT_INSTITUTE_OPTION
    upload_name_pattern: str = DEFAULT_UPLOAD_NAME_PATTERN
    modes: tuple[str, ...] = MODES   # modes offered in the app (e.g. only 'auto' once things are stable)
    default_mode: str = "dry-run"    # mode selected when the app opens; always one of `modes`


# Read config.yaml (relative paths resolve against the project root)
def load_settings(path: Path) -> Settings:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    columns = {**DEFAULT_COLUMNS, **(raw.get("columns") or {})}
    return Settings(
        portal_url=_portal_url(raw.get("portal_url")),
        attachments_root=_resolve(raw["attachments_root"]),
        users=_parse_users(raw.get("users")),
        columns=columns,
        folder_search_depth=int(raw.get("folder_search_depth", 4)),
        portal_date_format=raw.get("portal_date_format", "%d/%m/%Y"),
        browser_channel=raw.get("browser_channel", "chrome"),
        results_dir=_resolve(raw.get("results_dir", "results")),
        selectors=raw.get("selectors") or {},
        batch_tab=str(raw.get("batch_tab") or DEFAULT_BATCH_TAB),
        unit_option=str(raw.get("unit_option") or DEFAULT_UNIT_OPTION),
        request_type_option=str(raw.get("request_type_option") or DEFAULT_REQUEST_TYPE_OPTION),
        institute_option=str(raw.get("institute_option") or DEFAULT_INSTITUTE_OPTION),
        upload_name_pattern=str(raw.get("upload_name_pattern") or DEFAULT_UPLOAD_NAME_PATTERN),
        **_modes(raw),
    )


# config.yaml is written once, on the first run, and never refreshed - so one written before the portal
# was rewritten still sends the app to the old address. It only redirects to the new one, which costs a
# hop and makes the log confusing, so the old address is swapped for today's and the swap is logged.
def _portal_url(configured: object) -> str:
    url = str(configured or "").strip() or DEFAULT_PORTAL_URL
    if any(host in url for host in RETIRED_PORTAL_HOSTS):
        logging.getLogger(__name__).warning(
            "config.yaml still points at the old portal (%s); using %s instead", url, DEFAULT_PORTAL_URL)
        return DEFAULT_PORTAL_URL
    return url


# 'modes' = the modes offered (in the standard order); 'default_mode' falls back to the first offered one
def _modes(raw: dict) -> dict:
    offered = [_mode(m, "modes") for m in (raw.get("modes") or MODES)]
    modes = tuple(m for m in MODES if m in offered)
    default = _mode(raw.get("default_mode") or modes[0], "default_mode")
    return {"modes": modes, "default_mode": default if default in modes else modes[0]}


def _mode(value: object, key: str) -> str:
    mode = str(value).strip().lower()
    if mode not in MODES:
        raise ValueError(f"{key}: '{value}' is not a mode — use {', '.join(MODES)}")
    return mode


# Absolute paths stay as-is; relative ones are anchored at the project root
def _resolve(value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else PROJECT_ROOT / p


# 'users' maps SAP name -> folder name (short form) or -> {folder, display_name, portal_name}
def _parse_users(value: object) -> dict[str, UserProfile]:
    if not value:
        return {}
    if not isinstance(value, dict):
        return {str(u).strip().upper(): UserProfile(str(u).strip().upper()) for u in value}  # type: ignore[union-attr]
    users: dict[str, UserProfile] = {}
    for key, entry in value.items():
        sap = str(key).strip().upper()
        if isinstance(entry, dict):
            folder = str(entry.get("folder") or "").strip() or None
            users[sap] = UserProfile(sap, folder, str(entry.get("display_name") or folder or "").strip(),
                                     str(entry.get("portal_name") or "").strip())
        else:
            folder = str(entry).strip() if entry else None
            users[sap] = UserProfile(sap, folder, folder or "")
    return users
