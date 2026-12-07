"""Browser automation of the MOH batch-release form (Playwright, your own logged-in session).

The portal moved to pharmaceuticalil.health.gov.il, so per request the app now:
  logs in with ID number + year of birth (you type the code sent to your phone),
  opens the 'אצווה' tab, picks the unit and 'אצווה לתכשיר רשום', presses 'להגשת הבקשה',
  then walks the three steps of the wizard: batch details -> product details -> attachments + send.
"""
import json
import logging
import re
import shutil
import time
from datetime import date, datetime
from pathlib import Path
from typing import Protocol

from playwright.sync_api import BrowserContext, Locator, Page, sync_playwright

from .applog import start_logging
from .config import Settings, UserProfile
from .credentials import Login
from .folder_finder import MOH_SUB_DIR, confirmation_name
from .planner import Request
from .report import record_submission

log = logging.getLogger(__name__)

# How each element is found. Every entry is a list of candidates tried in order, so a tweak to one of
# them still leaves the others. A candidate is a CSS/XPath selector, or is prefixed with
# 'label:' / 'text:' (contains) / 'exact:' / 'button:' (by name) / 'role:<role>=<name>'.
# Override any of them under 'selectors' in config.yaml (a single string is accepted there too).
DEFAULT_SELECTORS: dict[str, list[str]] = {
    # MOH identification page (identificationil.health.gov.il) — ID number + year of birth, then the
    # code sent to the phone, which you type yourself.
    "login_id": ['input[aria-label="תעודת זהות"]', "label:תעודת זהות"],
    "login_birth_year": ['input[aria-label="שנת לידה"]', "label:שנת לידה"],
    "login_submit": ["button:כניסה"],
    # The portal's own 'לאיזה מוסד להתחבר?' page, shown after the code. Four institutes or more are a
    # search box (type, then pick from the list); fewer are radio buttons. 'אישור' confirms either.
    "institute_question": ["text:לאיזה מוסד", "text:בחירת מוסד", "text:החלפת מוסד"],
    "institute_none": ["text:אינך משויך לאף מוסד"],
    "institute_search": ['input[placeholder*="חיפוש מוסד"]', "label:חיפוש מוסד", "moh-select input"],
    "institute_radio": ["mat-radio-button", "moh-radiobutton-group label"],
    "institute_submit": ["button:אישור", "moh-submit-button button"],
    # Portal home: the tab strip, the two dropdowns inside the tab, and the button that opens the form
    "batch_tab": ["role:tab={tab}", "role:link={tab}", "exact:{tab}"],
    "dropdown": ["mat-select", "[role=combobox]"],
    "dropdown_option": ["mat-option", "[role=option]"],
    "request_button": ["button:להגשת הבקשה", "text:להגשת הבקשה"],
    # Step 1 — batch details
    "batch_number": ["input[formcontrolname=batchNumber]", "label:מספר אצווה"],
    "mfg_date": ["input[formcontrolname=batchDate]", "label:תאריך ייצור אצווה"],
    "expiry_date": ["input[formcontrolname=batchExpirationDate]", "label:תפוגת אצווה"],
    # Step 2 — product details (the portal fills the rest in after 'הצג תכשיר')
    "license": ["input[formcontrolname=drugRegistrationNumber]", "label:מספר רישום תכשיר"],
    "show_product_button": ["button:הצג תכשיר", "text:הצג תכשיר"],
    # Step 3 — attachments, declaration, send
    "add_file_button": ["button:בחר קובץ", "text:בחר קובץ", "text:הוסף קובץ"],
    "file_input": ["input[type=file]"],
    "declaration_checkbox": ["[formcontrolname=chkBoxDeclaration]", "mat-checkbox"],
    "on_behalf_checkbox": ["[formcontrolname=onBehalfOfDeclaration]"],
    "submit_button": ["button:שלח בקשה", "text:שלח בקשה"],
    # Shared
    "next_step_button": ["button:שלב הבא", "text:שלב הבא"],
    "keep_alive_button": ["button:המשך פעילות"],
}

# The portal takes PDFs only, at most 15 MB each and 15 per request (read from its own uploader settings)
UPLOAD_MAX_BYTES = 15 * 1024 * 1024
UPLOAD_MAX_FILES = 15
UPLOAD_SUFFIX = ".pdf"
RENAMED_DIR = "renamed uploads"   # under results\, keeps the copy that went up under a new name

# Watches the page for popups / dialogs the website shows (also ones that close again quickly) and hands
# their text to Python. Runs in every page the browser opens, so it survives navigation.
POPUP_WATCH_JS = r"""(() => {
    if (window.__brPopupWatch) return;
    window.__brPopupWatch = true;
    const SEL = '.swal2-popup, .swal-modal, [role=dialog], [role=alertdialog], mat-dialog-container, '
              + '.mat-mdc-dialog-container, .modal.show .modal-content, mat-snack-bar-container, '
              + '.mat-mdc-snack-bar-container, .toast, .alert-danger, .ui-messages-error, .p-toast-message, '
              + '.mat-mdc-form-field-error, mat-error';
    const last = new WeakMap();
    const visible = e => e.checkVisibility ? e.checkVisibility({opacityProperty: true, visibilityProperty: true})
                                           : !!(e.offsetWidth || e.offsetHeight);
    const send = (e, text) => {
        text = (text || '').replace(/\s+/g, ' ').trim().slice(0, 500);
        if (!text || last.get(e) === text) return;
        last.set(e, text);
        if (window.__brPopup) window.__brPopup(text);
    };
    const scan = () => {
        for (const e of document.querySelectorAll(SEL)) if (visible(e)) send(e, e.innerText);
        // Any other popup titled 'שגיאה' (error): report its surrounding box
        const hits = document.evaluate("//*[normalize-space(text())='שגיאה']", document, null,
                                       XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
        for (let i = 0; i < hits.snapshotLength; i++) {
            let box = hits.snapshotItem(i);
            if (!visible(box)) continue;
            while (box.parentElement && box.parentElement !== document.body
                   && (box.innerText || '').trim().length < 15) box = box.parentElement;
            send(box, box.innerText);
        }
    };
    let timer = null;
    // Observe the document itself, so a replaced <html> (document.write / re-render) is still watched
    new MutationObserver(() => { clearTimeout(timer); timer = setTimeout(scan, 150); })
        .observe(document, {childList: true, subtree: true, attributes: true,
                            attributeFilter: ['class', 'style', 'aria-hidden']});
})();"""

# Popup text that means something went wrong on the website
SITE_ERROR_RE = re.compile(
    r"שגיאה|נכשל|לא ניתן|לא נמצא|אינו קיים|אינם חוקיים|לא תקין|חובה ללחוץ|תקלה|error|failed", re.IGNORECASE)
# The session-expiry prompt is not an error: it is answered by clicking 'המשך פעילות'
KEEP_ALIVE_RE = re.compile(r"תוקף הדף עומד לפוג")
SITE_LOG_NAME = "website_messages.log"

# What the portal says when it has taken the request; without it nothing is reported as sent
CONFIRMED_RE = re.compile(r"התקבלה\s+בקשה|הבקשה\s+התקבלה|התקבל\s+דיווח")

FILLED = "FILLED (not sent)"
FILED = "FILED"
FAILED = "FAILED"
NOT_CONFIRMED = "NOT CONFIRMED (check the portal)"
DECLINED = "NOT SENT (you declined)"


class IdentityMismatch(RuntimeError):
    """The account logged in on the portal is not the person this run files for."""


class Prompts(Protocol):
    """How the portal talks to you: the terminal (ConsolePrompts) or the desktop UI."""

    # Block until you say you are logged in. `note` says what the app has already done for you and
    # what is left to do on the page it is looking at.
    def wait_for_login(self, note: str) -> None: ...

    # Ask whether to send the filled form for this request
    def confirm_send(self, req: Request) -> bool: ...


class ConsolePrompts:
    """Terminal version of the prompts, used by run.py."""

    def wait_for_login(self, note: str) -> None:
        print(f"\n>>> {note}")
        input(">>> Press Enter here once the portal home page with its tabs is open... ")

    def confirm_send(self, req: Request) -> bool:
        return input(f">>> Send request for batch {req.batch} ({req.product})? [y/N] ").strip().lower() in ("y", "yes")


# Open the configured browser on the portal and close it again: shows whether this PC lets the app drive it
def browser_selftest(settings: Settings) -> str:
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=settings.browser_channel, headless=False)
        try:
            page = browser.new_page()
            page.goto(settings.portal_url, timeout=30000)
            page.wait_for_timeout(1500)
            return f"{settings.browser_channel} opened and reached {page.url}"
        finally:
            browser.close()


class SiteError(RuntimeError):
    """The website showed an error popup while a request was being filled or sent."""


class Portal:
    """Owns the browser window; you log in yourself, then it fills one form per request."""

    def __init__(self, settings: Settings, prompts: Prompts | None = None,
                 profile: UserProfile | None = None, login: Login | None = None) -> None:
        self.settings = settings
        self.prompts: Prompts = prompts or ConsolePrompts()
        self.profile = profile    # who this run files for; every request must be theirs
        self.login = login        # saved ID + year of birth to pre-fill (you still type the phone code)
        self.selectors = {**DEFAULT_SELECTORS, **_as_candidates(settings.selectors)}
        if "batch_tab" not in (settings.selectors or {}):
            self.selectors["batch_tab"] = tab_candidates(settings.batch_tab)
        self.upload_name_re = re.compile(settings.upload_name_pattern)
        self.shots_dir = settings.results_dir / "screenshots"
        self._pw = None
        self._browser = None
        self.context: BrowserContext | None = None
        self.page: Page | None = None
        self.popups: list[str] = []          # website popups seen since the current request started
        self._current: Request | None = None
        self._login_sent = False             # כניסה already pressed: the code is on its way to the phone

    def __enter__(self) -> "Portal":
        start_logging(self.settings.results_dir, f"browser session for {self.settings.portal_url}")
        log.info("opening %s", self.settings.browser_channel)
        self._pw = sync_playwright().start()
        # A fresh, cookie-less session every run: the MOH login gateway gets stuck on stale session
        # cookies from an earlier run, and the code from the phone is needed each run anyway.
        # Maximized window and no fixed viewport, so the page always fits your screen (and its scaling)
        self._browser = self._pw.chromium.launch(
            channel=self.settings.browser_channel, headless=False, args=["--start-maximized"])
        self.context = self._browser.new_context(locale="he-IL", no_viewport=True)
        self.context.expose_binding("__brPopup", lambda _source, text: self._on_popup(str(text)))
        self.context.add_init_script(POPUP_WATCH_JS)
        self.page = self.context.new_page()
        self.page.on("dialog", self._on_browser_dialog)
        return self

    # Each step on its own: closing the Chrome window by hand makes the first of them throw, and
    # skipping the rest would leave the Playwright driver running — the next run in the same app
    # session would then never get its browser.
    def __exit__(self, *exc: object) -> None:
        for shut in (self.context, self._browser, self._pw):
            if shut is None:
                continue
            try:
                (shut.stop if hasattr(shut, "stop") else shut.close)()
            except Exception:
                pass

    # Every website popup is written to results/website_messages.log and kept for the current request
    def _on_popup(self, text: str) -> None:
        self.popups.append(text)
        self._log_site(text)

    # One line in results/website_messages.log: the website's popups, and the steps the app takes while
    # logging in — so a login that goes nowhere leaves a record of what was on the screen.
    def _log_site(self, text: str) -> None:
        req = self._current
        where = f"row {req.excel_row}, batch {req.batch}" if req else "login / between requests"
        log.info("[%s] %s", where, text)
        try:
            self.settings.results_dir.mkdir(parents=True, exist_ok=True)
            with (self.settings.results_dir / SITE_LOG_NAME).open("a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}\t{where}\t{text}\n")
        except OSError:
            pass

    # A native browser alert/confirm: log it and close it (accepting could confirm something unintended)
    def _on_browser_dialog(self, dialog) -> None:  # noqa: ANN001
        self._on_popup(f"[browser {dialog.type}] {dialog.message}")
        try:
            dialog.dismiss()
        except Exception:
            pass

    # Stop this request if the website has shown an error popup since it started
    def _check_site_errors(self, step: str) -> None:
        self._page().wait_for_timeout(800)  # let a popup triggered by the last action appear
        errors = [t for t in self.popups if SITE_ERROR_RE.search(t) and not KEEP_ALIVE_RE.search(t)]
        if errors:
            raise SiteError(f"website error {step}: " + " | ".join(dict.fromkeys(errors)))

    # The portal logs you out after a while and asks first; keep the session alive between requests
    def _keep_session_alive(self) -> None:
        button = self._first_visible("keep_alive_button", timeout_ms=0)
        if button is None:
            return
        try:
            button.click()
        except Exception:
            return
        self.popups = [t for t in self.popups if not KEEP_ALIVE_RE.search(t)]

    # Open the portal and work through the login, one page at a time: the ID number and year of birth
    # are filled in and sent, you type the code from your phone, and the app answers the portal's
    # 'which institute?' page. Returns once the home page is open and its greeting names the right person.
    def wait_for_login(self) -> None:
        self._page().goto(self.settings.portal_url)
        while True:
            done, note = self._login_step()
            if done:
                self._verify_identity()
                return
            self._screenshot_login()
            self.prompts.wait_for_login(note)

    # Do whatever the app can on whatever login page is in front of it, and say what is left for you to
    # do. Called again each time you say you are done, so every page is handled as it turns up.
    def _login_step(self) -> tuple[bool, str]:
        if self._home_ready(timeout_ms=2500):
            return True, ""
        if self._choose_institute():
            if self._home_ready(timeout_ms=20000):
                return True, ""
            return False, (f"'{self.settings.institute_option}' was chosen as the institute, but the "
                           "portal home page with its tabs has not come up yet")
        if self._submit_login():
            return False, ("Your ID number and year of birth were filled in and 'כניסה' pressed. Type "
                           "the code sent to your phone in the Chrome window.")
        said = self._recent_site_messages()
        return False, ("Log in in the Chrome window: ID number and year of birth, then the code sent to "
                       "your phone." + (f" The website says: {said}" if said else ""))

    # Type the saved ID number and year of birth on the MOH identification page and press כניסה.
    # Only ever on an empty form: pressing it again sends a new code and voids the one you were sent.
    def _submit_login(self) -> bool:
        if not self.login:
            return False
        box = self._first_visible("login_id", timeout_ms=0 if self._login_sent else 20000)
        if box is None:
            return False      # not the ID page (the code step, or a layout we do not know) — over to you
        if self._login_sent and (_value_of(box) or "").strip():
            return False      # still filled in: כניסה was already pressed and the code is on its way
        box.fill(self.login.id_number)
        year = self._first_visible("login_birth_year", timeout_ms=5000)
        if year is not None:
            year.fill(self.login.birth_year)
        submit = self._first_visible("login_submit", timeout_ms=5000)
        if submit is None:
            return False
        submit.click()
        self._login_sent = True
        self._log_site("the app filled in the ID number and year of birth and pressed כניסה")
        return True

    # The portal asks which institute you are filing for before it shows its tabs. A browser you have
    # answered it in before remembers the answer — which is why it does not come up when you open the
    # portal yourself — but the app starts a clean browser every run, so it answers the question itself.
    # Returns True when it answered it, False when that page is not the one on screen.
    def _choose_institute(self) -> bool:
        if self._first_visible("institute_question", timeout_ms=0) is None:
            return False
        wanted = self.settings.institute_option
        if self._first_visible("institute_none", timeout_ms=0) is not None:
            raise RuntimeError("the portal says this account is attached to no institute ('אינך משויך "
                               f"לאף מוסד'), so it cannot file for '{wanted}'")
        self._log_site(f"the portal asked which institute to use; choosing '{wanted}'")
        if not (self._pick_institute_radio(wanted) or self._pick_institute_from_list(wanted)
                or self._pick_institute_from_dropdown(wanted)):
            raise RuntimeError(f"could not choose '{wanted}' on the portal's 'לאיזה מוסד להתחבר?' page — "
                               "choose it yourself in the Chrome window, then say you are logged in")
        self._click("institute_submit")
        self._page().wait_for_load_state("networkidle")
        self._log_site(f"institute '{wanted}' confirmed with אישור")
        return True

    # Up to three institutes are offered as radio buttons
    def _pick_institute_radio(self, wanted: str) -> bool:
        hit = _best_match(self._locate_all("institute_radio"), wanted)
        if hit is None:
            return False
        hit.click()
        self._page().wait_for_timeout(300)
        return True

    # Four or more are a search box: the list only appears once something is typed into it
    def _pick_institute_from_list(self, wanted: str) -> bool:
        box = self._first_visible("institute_search", timeout_ms=3000)
        if box is None:
            return False
        box.click()
        box.fill(wanted.split()[0] if wanted.split() else wanted)
        self._page().wait_for_timeout(900)
        hit = _best_match(self._locate_all("dropdown_option"), wanted)
        if hit is None:
            return False
        hit.click()
        self._page().wait_for_timeout(400)
        return True

    # Last resort: the same page drawn as an ordinary dropdown
    def _pick_institute_from_dropdown(self, wanted: str) -> bool:
        try:
            self._choose_option(wanted, "institute")
            return True
        except Exception:
            return False

    # A picture of the login page the app is waiting on, so a login that goes nowhere leaves evidence
    def _screenshot_login(self) -> None:
        self.shots_dir.mkdir(parents=True, exist_ok=True)
        path = self.shots_dir / f"{datetime.now():%Y%m%d_%H%M%S}_login.png"
        try:
            self._page().screenshot(path=str(path))
            self._log_site(f"waiting for you at {self._page().url} (screenshot: {path.name})")
        except Exception:
            pass

    # The last thing the website said during the login, to put in front of you with the prompt
    def _recent_site_messages(self) -> str:
        recent = [t for t in dict.fromkeys(self.popups) if not KEEP_ALIVE_RE.search(t)]
        return " | ".join(recent[-2:])[:300]

    # Logged in and on the portal home page. What matters is the panel the app fills in - 'להגשת
    # הבקשה' and its two dropdowns - so the tab strip is only ever a second way of telling.
    def _home_ready(self, timeout_ms: int) -> bool:
        return (self._first_visible("request_button", timeout_ms) is not None
                or self._first_visible("batch_tab", timeout_ms=0) is not None)

    # Guard: the portal says 'שלום, <name>' — it must be the selected person, so nobody files another's batches
    def _verify_identity(self) -> None:
        if not self.profile:
            return
        expected = self.profile.portal_name
        if not expected:
            raise IdentityMismatch(f"no portal_name set for {self.profile.sap_user} in config.yaml — "
                                   "it is needed to verify who is logged in")
        greeting = pick_greeting(self._page().evaluate(GREETING_TEXTS_JS))
        if _norm_name(expected) not in _norm_name(greeting):
            raise IdentityMismatch(f"logged in as '{greeting or 'unknown'}', but this run is for "
                                   f"{self.profile.label} (expected '{expected}'). Nothing was filed.")

    # Fill the form for one request; send it only if mode allows
    def file_request(self, req: Request, mode: str, excel_name: str) -> None:
        page = self._page()
        log.info("row %s, batch %s (%s), licence %s, %s file(s), mode %s", req.excel_row, req.batch,
                 req.product, req.license, len(req.files), mode)
        if self.profile and req.decided_by != self.profile.sap_user:
            req.status, req.message = FAILED, f"blocked: row belongs to {req.decided_by}, not {self.profile.sap_user}"
            return
        self.popups.clear()
        self._current = req
        try:
            self._keep_session_alive()
            self._open_form()

            # Step 1 — batch details
            self._fill("batch_number", req.batch)
            self._fill_date("mfg_date", req.mfg_date)
            self._fill_date("expiry_date", req.expiry_date)
            self._check_site_errors("on the batch details step")
            self._next_step("license", "batch details -> product details")

            # Step 2 — product details: only the number is typed, the portal fills in the rest
            self._fill("license", req.license)
            self._click("show_product_button")
            page.wait_for_load_state("networkidle")
            self._check_site_errors("after 'הצג תכשיר' (product lookup)")
            # The <input type=file> itself is hidden, so wait for the 'בחר קובץ' button instead
            self._next_step("add_file_button", "product details -> attachments")

            # Step 3 — attachments, declaration, send
            self._attach_files(req)
            self._check_site_errors("while attaching files")
            self._tick_declarations()
            self._check_site_errors("before sending")
            shot = self._screenshot(req, "filled")

            if mode == "dry-run":
                req.status, req.message = FILLED, "; ".join(
                    m for m in (f"dry run, screenshot: {shot.name}", _renamed_note(req)) if m)
                return
            if mode == "confirm" and not self.prompts.confirm_send(req):
                req.status, req.message = DECLINED, f"screenshot: {shot.name}"
                return

            self.popups.clear()
            reference, confirmed = self._send()
            done = self._screenshot(req, "sent", full_page=False)  # viewport shot keeps the confirmation in view

            # The portal said outright that it went wrong: that is a failure, and filing it again is safe
            if not confirmed and any(SITE_ERROR_RE.search(t) for t in self.popups):
                raise SiteError("website error after pressing send, and no request number was shown: "
                                + " | ".join(dict.fromkeys(self.popups))
                                + " - check in the portal whether the request was received")
            # Nothing is called 'Sent' on the strength of a screenshot alone: the portal has to have said
            # so, either with its 'התקבלה בקשה...' confirmation or with a request number
            if not confirmed:
                said = " | ".join(dict.fromkeys(self.popups))
                req.status = NOT_CONFIRMED
                req.message = ("'שלח בקשה' was pressed, but the portal showed no confirmation and no request "
                               "number. Check in the portal whether this batch arrived before filing it again"
                               + (f" | website said: {said}" if said else "")
                               + f" (screenshot: {done.name})")
                return

            saved, reached = self._save_confirmation_to_folders(req, done, reference)
            filed_by = self.profile.label if self.profile else ""
            log_note = record_submission(self.settings.results_dir, req, excel_name, reference, done,
                                         filed_by, reached)
            req.status = FILED
            req.message = "; ".join(m for m in (
                f"reference: {reference}" if reference
                else "sent and confirmed, but no request number could be read — see the screenshot",
                saved, _renamed_note(req), log_note) if m)
        except Exception as exc:  # one bad row must not stop the whole batch
            log.exception("row %s, batch %s failed", req.excel_row, req.batch)
            shot = self._screenshot(req, "error")
            first_line = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
            reason = first_line if isinstance(exc, SiteError) else f"{type(exc).__name__}: {first_line}"
            unseen = [t for t in dict.fromkeys(self.popups) if t not in reason]
            if unseen:  # e.g. a timeout caused by a popup covering the page
                reason += " | website said: " + " | ".join(unseen)
            req.status, req.message = FAILED, f"{reason} (screenshot: {shot.name})"
        finally:
            log.info("row %s, batch %s -> %s | %s", req.excel_row, req.batch, req.status, req.message)
            self._current = None

    # Dump every input/button on the current page, used to calibrate the selectors
    def inspect_form(self, out_path: Path) -> Path:
        controls = self._page().evaluate("""() => [...document.querySelectorAll(
            'input, textarea, select, button, [role=button], [role=checkbox], [role=tab], [role=option], '
            + 'mat-select, mat-option, mat-checkbox, label')].map(e => ({
                tag: e.tagName.toLowerCase(), type: e.getAttribute('type'), id: e.id || null,
                name: e.getAttribute('name'), formcontrolname: e.getAttribute('formcontrolname'),
                placeholder: e.getAttribute('placeholder'), aria: e.getAttribute('aria-label'),
                role: e.getAttribute('role'), for: e.getAttribute('for'),
                text: (e.innerText || '').trim().slice(0, 80),
                visible: !!(e.offsetWidth || e.offsetHeight)
            }))""")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(controls, ensure_ascii=False, indent=2), encoding="utf-8")
        return out_path

    def _page(self) -> Page:
        assert self.page is not None, "use Portal inside a 'with' block"
        return self.page

    # ---- finding and driving elements -------------------------------------------------------------

    # Turn one selector spec from DEFAULT_SELECTORS / config.yaml into a Playwright locator
    def _locate(self, spec: str) -> Locator:
        page = self._page()
        kind, _, value = spec.partition(":")
        if kind == "label" and value:
            return page.get_by_label(value, exact=False)
        if kind == "text" and value:
            return page.get_by_text(value, exact=False)
        if kind == "exact" and value:
            return page.get_by_text(value, exact=True)
        if kind == "button" and value:
            return page.get_by_role("button", name=value)
        if kind == "role" and value:
            role, _, name = value.partition("=")
            return page.get_by_role(role, name=name) if name else page.get_by_role(role)  # type: ignore[arg-type]
        return page.locator(spec)

    # First element matching any candidate for `key` that is really on screen, or None once the time is up
    def _first_visible(self, key: str, timeout_ms: int = 15000) -> Locator | None:
        deadline = time.monotonic() + timeout_ms / 1000
        while True:
            for spec in self.selectors[key]:
                hits = _visible(self._locate(spec))
                if hits:
                    return hits[0]
            if time.monotonic() >= deadline:
                return None
            self._page().wait_for_timeout(250)

    def _require(self, key: str, timeout_ms: int = 15000) -> Locator:
        hit = self._first_visible(key, timeout_ms)
        if hit is None:
            raise RuntimeError(f"could not find '{key}' on the page (tried {self.selectors[key]}) — the layout "
                               "may have changed; run 'python run.py inspect' and set it in config.yaml")
        return hit

    # Every on-screen element matching the first candidate for `key` that matches anything at all
    def _locate_all(self, key: str) -> list[Locator]:
        for spec in self.selectors[key]:
            found = _visible(self._locate(spec))
            if found:
                return found
        return []

    # First candidate for `key` that matches anything at all, on screen or not (the file input is hidden)
    def _any_locator(self, key: str) -> Locator | None:
        for spec in self.selectors[key]:
            found = self._locate(spec)
            try:
                if found.count() > 0:
                    return found
            except Exception:
                continue
        return None

    def _click(self, key: str, timeout_ms: int = 15000) -> None:
        button = self._require(key, timeout_ms)
        button.scroll_into_view_if_needed()
        button.click()

    def _fill(self, key: str, value: str) -> None:
        field = self._require(key)
        field.fill(value)
        field.press("Tab")

    # Type the date as text in the portal's format, then close the date-picker popup it opens
    def _fill_date(self, key: str, value: date | None) -> None:
        assert value is not None
        field = self._require(key)
        field.fill(value.strftime(self.settings.portal_date_format))
        field.press("Escape")
        field.press("Tab")

    # Press 'שלב הבא' and wait until the next step's own field is on screen
    def _next_step(self, expect_key: str, what: str) -> None:
        log.info("שלב הבא: %s", what)
        self._click("next_step_button")
        self._page().wait_for_load_state("networkidle")
        if self._first_visible(expect_key, timeout_ms=15000) is None:
            self._check_site_errors(f"after 'שלב הבא' ({what})")
            raise RuntimeError(f"'שלב הבא' did not move on ({what}) — the step is probably still incomplete")

    # ---- opening the form -------------------------------------------------------------------------

    # The home page is tab-based. Open 'אצווה', choose the unit and 'אצווה לתכשיר רשום', then press
    # 'להגשת הבקשה' and wait for the first step of the wizard.
    def _open_form(self) -> None:
        page = self._page()
        page.goto(self.settings.portal_url)
        page.wait_for_load_state("networkidle")
        if not self._home_ready(timeout_ms=5000):
            self._choose_institute()    # a new session: the portal is asking for the institute again
        self._open_batch_tab()
        self._choose_option(self.settings.unit_option, "unit")
        self._choose_option(self.settings.request_type_option, "kind of request")
        self._click("request_button")
        page.wait_for_load_state("networkidle")
        if self._first_visible("batch_number", timeout_ms=20000) is None:
            self._check_site_errors("after 'להגשת הבקשה'")
            raise RuntimeError("the batch-details step did not open — session may have expired, log in again")

    # Open the tab holding the batch requests. It is the one the portal opens on, so a tab strip that
    # cannot be matched is no reason to stop when the panel it leads to is already on screen.
    def _open_batch_tab(self) -> None:
        tab = self._first_visible("batch_tab", timeout_ms=8000)
        if tab is not None:
            tab.click()
            self._page().wait_for_timeout(600)
            return
        if self._first_visible("request_button", timeout_ms=0) is None:
            raise RuntimeError(f"neither the '{self.settings.batch_tab}' tab nor 'להגשת הבקשה' is on the "
                               "page — check batch_tab in config.yaml against the portal's tab strip")
        log.info("the tab strip did not match '%s', but 'להגשת הבקשה' is on screen: carrying on",
                 self.settings.batch_tab)

    # Pick `wanted` in whichever of the tab's dropdowns offers it: each is opened in turn and closed again
    # if it does not, so the two need not be told apart by their position.
    def _choose_option(self, wanted: str, what: str) -> None:
        page = self._page()
        self._require("dropdown")           # wait for the tab's dropdowns to render
        seen: list[str] = []
        for box in self._locate_all("dropdown"):
            try:
                box.scroll_into_view_if_needed()
                box.click()
            except Exception:
                continue
            page.wait_for_timeout(400)
            option, texts = self._matching_option(wanted)
            seen += texts
            if option is not None:
                option.click()
                page.wait_for_timeout(600)
                return
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
        offered = ", ".join(dict.fromkeys(t for t in seen if t)) or "nothing"
        raise RuntimeError(f"could not pick '{wanted}' as the {what}: the dropdowns offered {offered}")

    # The open dropdown's option matching `wanted` (either contains the other), longest match wins
    def _matching_option(self, wanted: str) -> tuple[Locator | None, list[str]]:
        texts: list[str] = []
        best: tuple[int, Locator | None] = (0, None)
        target = _squash(wanted)
        for option in self._locate_all("dropdown_option"):
            try:
                text = _squash(option.inner_text())
            except Exception:
                continue
            texts.append(text)
            if text and (target in text or text in target) and len(text) > best[0]:
                best = (len(text), option)
        return best[1], texts

    # ---- attachments ------------------------------------------------------------------------------

    # Upload this request's files. A file whose name the portal would reject goes up as a copy named
    # after the product number, and the request records which original it was.
    def _attach_files(self, req: Request) -> None:
        page = self._page()
        req.upload_names = []
        self._check_uploads_allowed(req.files)   # all of them, before anything goes up
        for n, path in enumerate(req.files, 1):
            name = portal_file_name(path, req.license, n, self.upload_name_re)
            if name == path.name:
                source = path
            elif _in_moh_sub(path):
                source = _rename_in_place(path, name)   # MOH_SUB holds the files put there to be filed
                name = source.name
                req.files[n - 1] = source
            else:
                source = self._renamed_copy(path, name, req)
            req.upload_names.append(name if source == path else f"{path.name} -> {name}")
            log.info("attaching %s", req.upload_names[-1])

            # The file input is hidden, so it is found without the on-screen check
            inputs = self._any_locator("file_input")
            if inputs is not None:
                inputs.last.set_input_files(str(source))
            else:
                with page.expect_file_chooser() as chooser:
                    self._click("add_file_button")
                chooser.value.set_files(str(source))
            page.wait_for_load_state("networkidle")
            if not page.get_by_text(name, exact=False).count():
                time.sleep(1.0)  # give slow uploads a moment before the next file

    # The portal takes at most 15 PDFs of at most 15 MB each — say so plainly instead of failing on send
    def _check_uploads_allowed(self, files: list[Path]) -> None:
        if len(files) > UPLOAD_MAX_FILES:
            raise RuntimeError(f"{len(files)} files were chosen; the portal takes at most {UPLOAD_MAX_FILES}")
        for path in files:
            if path.suffix.lower() != UPLOAD_SUFFIX:
                raise RuntimeError(f"the portal only accepts PDF attachments, but '{path.name}' is "
                                   f"{path.suffix or 'without an extension'}")
            size = path.stat().st_size
            if size > UPLOAD_MAX_BYTES:
                raise RuntimeError(f"'{path.name}' is {size / 1048576:.1f} MB; the portal's limit is 15 MB")

    # Copy of a file under a name the portal accepts, kept in results\renamed uploads\ as the record of
    # exactly what was sent
    def _renamed_copy(self, path: Path, name: str, req: Request) -> Path:
        folder = self.settings.results_dir / RENAMED_DIR / f"{datetime.now():%Y%m%d}_row{req.excel_row}_{req.batch}"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / name
        shutil.copy2(path, target)
        return target

    # Both declarations on the last step are Angular Material checkboxes: the real <input> is hidden under
    # the styled box, so click the box itself and confirm it really got ticked.
    # 'onBehalfOfDeclaration' is only there when filing on behalf of a pharmacist.
    def _tick_declarations(self) -> None:
        self._tick("declaration_checkbox", required=True)
        self._tick("on_behalf_checkbox", required=False)

    def _tick(self, key: str, required: bool) -> None:
        box = self._first_visible(key, timeout_ms=8000 if required else 0)
        if box is None:
            if required:
                raise RuntimeError(f"could not find the declaration checkbox (tried {self.selectors[key]})")
            return
        box.scroll_into_view_if_needed()
        tick = box.locator("input[type=checkbox]")
        if tick.count() and tick.first.is_checked():
            return
        label = box.locator("label")
        (label.first if label.count() else box).click()
        if tick.count() and not tick.first.is_checked():
            raise RuntimeError(f"the declaration checkbox ({key}) did not get ticked")

    # ---- after sending ----------------------------------------------------------------------------

    # Press 'שלח בקשה' and wait for the portal to confirm. Returns (request number, confirmed?).
    # The number is read from the confirmation text, and, when the page does not spell it out, from the
    # portal's own answer to the submit call — that answer is also proof the request was accepted.
    def _send(self) -> tuple[str, bool]:
        page = self._page()
        replies: list[str] = []

        def on_response(response) -> None:  # noqa: ANN001
            if "/api/" not in response.url.lower() or response.request.method == "GET":
                return
            try:
                replies.append(f"{response.status} {response.url} {response.text()[:2000]}")
            except Exception:
                pass

        page.on("response", on_response)
        try:
            log.info("pressing שלח בקשה")
            self._click("submit_button")
            page.wait_for_load_state("networkidle")
            deadline = time.monotonic() + 30.0
            while True:
                text = page.inner_text("body")
                reference = _find_reference(text)
                if reference:
                    return reference, True
                if CONFIRMED_RE.search(text):
                    return _reference_from_replies(replies), True
                from_api = _reference_from_replies(replies)
                if from_api:
                    return from_api, True
                if time.monotonic() >= deadline:
                    log.warning("no confirmation and no request number 30s after שלח בקשה; the portal "
                                "answered: %s", " | ".join(replies[-3:])[:1000] or "nothing")
                    return "", False
                time.sleep(0.5)
        finally:
            page.remove_listener("response", on_response)

    # Copy the confirmation screenshot into every one of the batch's attachment folders — one submission
    # can cover folders of several deliveries, and each of them has to carry the proof.
    # Returns (what to say on the row, the folders the screenshot reached).
    def _save_confirmation_to_folders(self, req: Request, shot: Path, reference: str) -> tuple[str, list[Path]]:
        if not req.folders:
            return f"screenshot: {shot.name}", []
        stamp = reference or datetime.now().strftime("%d.%m.%Y %H%M")
        name = confirmation_name(req.batch, stamp)
        reached: list[Path] = []
        failed: list[str] = []
        for folder in req.folders:   # one folder refusing the copy must not cost the others theirs
            try:
                shutil.copy2(shot, folder / name)
                reached.append(folder)
            except OSError as exc:
                failed.append(f"{folder} ({exc})")
        said = f"confirmation saved to {len(reached)} of {len(req.folders)} batch folder(s): {name}"
        if failed:
            said += " | could not save to " + "; ".join(failed) + f"; copy is in results: {shot.name}"
        return said, reached

    def _screenshot(self, req: Request, tag: str, full_page: bool = True) -> Path:
        self.shots_dir.mkdir(parents=True, exist_ok=True)
        safe_batch = re.sub(r"[^A-Za-z0-9._-]", "_", req.batch)
        path = self.shots_dir / f"{datetime.now():%Y%m%d_%H%M%S}_row{req.excel_row}_{safe_batch}_{tag}.png"
        try:
            self._page().screenshot(path=str(path), full_page=full_page)
        except Exception:
            pass
        return path


# Name to upload `path` under. The portal refuses file names outside its own pattern (Hebrew or English
# letters, digits, space and  ) ( . _ -  , up to 100 characters), so such a file goes up as a copy named
# '<product number> <n>.pdf' — the number of the product it belongs to, and its place in the request, so
# the submissions log ties it back to the original.
def portal_file_name(path: Path, license_number: str, index: int, allowed: re.Pattern[str]) -> str:
    if allowed.match(path.name):
        return path.name
    stem = re.sub(r"[^)(a-zA-Z._ א-ת0-9-]", "", license_number).strip() or "attachment"
    suffix = path.suffix.lower()
    return f"{stem} {index}{suffix if allowed.match('x' + suffix) else UPLOAD_SUFFIX}"


# Files inside a MOH_SUB folder are the ones put there to be filed and nothing else reads them, so one
# the portal would refuse is renamed on the share itself rather than copied.
def _in_moh_sub(path: Path) -> bool:
    return path.parent.name.lower() == MOH_SUB_DIR


# Rename `path` to `name` in its own folder, stepping the number up if that name is taken
def _rename_in_place(path: Path, name: str) -> Path:
    stem, suffix = Path(name).stem, Path(name).suffix
    target = path.with_name(name)
    bump = 1
    while target.exists() and target != path:
        bump += 1
        target = path.with_name(f"{stem}-{bump}{suffix}")
    try:
        path.rename(target)
    except OSError as exc:
        raise RuntimeError(f"the portal will not accept the name '{path.name}', and it could not be renamed "
                           f"to '{target.name}' in MOH_SUB ({exc}) — it may be open in another program") from exc
    return target


# 'a,b.pdf -> 146-13-33189-00 1.pdf' for every file that had to be renamed, for the row's message
def _renamed_note(req: Request) -> str:
    renamed = [n for n in req.upload_names if " -> " in n]
    return ("renamed for upload: " + "; ".join(renamed)) if renamed else ""


# Elements of `locator` that are on screen. Playwright's own 'visible=true' still matches boxes of zero
# height — the login page keeps a second, collapsed 'כניסה' button for the phone-code step — so the ones
# with no height are dropped here.
def _visible(locator: Locator) -> list[Locator]:
    try:
        candidates = locator.locator("visible=true").all()
    except Exception:
        return []
    found = []
    for hit in candidates:
        try:
            box = hit.bounding_box()
        except Exception:
            continue
        if box and box["height"] > 0 and box["width"] > 0:
            found.append(hit)
    return found


# How to look for the tab: by the name in config.yaml, and by the other of אצווה / אצוות, so that a
# config.yaml written against either spelling still finds it.
def tab_candidates(name: str) -> list[str]:
    names = [n for n in dict.fromkeys([name, _other_number(name)]) if n]
    return [spec.format(tab=n) for n in names for spec in DEFAULT_SELECTORS["batch_tab"]]


TAB_SPELLINGS = ("אצווה", "אצוות")


def _other_number(name: str) -> str:
    return next((other for one, other in (TAB_SPELLINGS, TAB_SPELLINGS[::-1]) if name == one), "")


# config.yaml may give one selector or a list of them; inside, every entry is a list of candidates
def _as_candidates(overrides: dict[str, object]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for key, value in (overrides or {}).items():
        out[key] = [str(v) for v in value] if isinstance(value, (list, tuple)) else [str(value)]
    return out


# Letters and digits only, so a name written 'טבע תעשיות פרמצבטיות בעמ' still finds the portal's own
# 'טבע תעשיות פרמצבטיות בע"מ'
def _match_key(text: str) -> str:
    return re.sub(r"[^0-9A-Za-zא-ת]+", "", text or "")


# The option that matches `wanted` once punctuation is dropped. The same name exactly is always taken
# first; failing that, one name has to contain the other and be most of it, so that 'טבע תעשיות
# פרמצבטיות בע"מ - מפעל ירושלים' still counts and a bare 'טבע' does not.
MATCH_OVERLAP = 0.6


def _best_match(options: list[Locator], wanted: str) -> Locator | None:
    target = _match_key(wanted)
    if not target:
        return None
    best: tuple[int, Locator | None] = (0, None)
    for option in options:
        try:
            key = _match_key(option.inner_text())
        except Exception:
            continue
        if not key:
            continue
        if key == target:
            return option
        if (target in key or key in target) and len(key) > best[0] \
                and min(len(key), len(target)) >= MATCH_OVERLAP * max(len(key), len(target)):
            best = (len(key), option)
    return best[1]


# What is typed in a field right now; '' when it cannot be read (not an input, or gone from the page)
def _value_of(box: Locator) -> str:
    try:
        return box.input_value()
    except Exception:
        return ""


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


# Short texts around every 'שלום' on the page: the element itself and a few levels up, because the
# greeting is often split, e.g. <span>שלום</span><span>דוד</span>
GREETING_TEXTS_JS = """() => {
    const texts = [];
    for (const e of document.querySelectorAll('body *')) {
        if (e.children.length > 3 || !/שלום/.test(e.innerText || '')) continue;
        for (let n = e, up = 0; n && n !== document.body && up < 4; n = n.parentElement, up++) {
            const t = (n.innerText || '').trim();
            if (t.length <= 100) texts.push(t);
        }
    }
    return texts;
}"""


# The shortest text that holds 'שלום' plus a name (a bare 'שלום' is not a greeting we can check)
def pick_greeting(texts: list[str]) -> str:
    named = [t for t in texts if "שלום" in t and re.sub(r"[\s,.:!\-]+", "", t.replace("שלום", ""))]
    return min(named, key=len, default="")


def _norm_name(text: str) -> str:
    return re.sub(r"[\s,]+", "", text or "").lower()


# Best-effort grab of the request number shown after sending. The new portal says
# 'התקבלה בקשה לשחרור אצווה שמספרה : 12345'.
def _find_reference(page_text: str) -> str:
    m = re.search(r"(?:שמספרה|שמספרו|מספר\s*(?:ה?בקשה|ה?דיווח|פניה|פנייה|אסמכתא)|reference)\D{0,12}(\d{3,})",
                  page_text, re.IGNORECASE)
    return m.group(1) if m else ""


# The number out of the portal's own answer to the submit call, for when the page does not spell it out.
# Only the request's own id fields — a bare "id" appears in almost every payload and would turn an
# unrelated call into a false confirmation, which is the very thing this is here to stop.
_REPLY_ID_RE = re.compile(r'"(?:requestId|reportId|requestObjId|objId)"\s*:\s*"?(\d{3,})"?', re.IGNORECASE)


def _reference_from_replies(replies: list[str]) -> str:
    for reply in reversed(replies):          # the submit call is the last one to answer
        if not reply.startswith("2"):        # only a 2xx answer means the portal took it
            continue
        m = _REPLY_ID_RE.search(reply)
        if m:
            return m.group(1)
    return ""
