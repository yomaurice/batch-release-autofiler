"""Working through the login: the ID form, the portal's 'which institute?' page, and what you are told."""
from types import SimpleNamespace

from batch_release.config import DEFAULT_INSTITUTE_OPTION
from batch_release.credentials import Login
from batch_release.portal import Portal, _best_match, _match_key

INSTITUTE = 'טבע תעשיות פרמצבטיות בע"מ'


class _Option:
    """Stands in for a radio button / list option: all the matcher reads is its text."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.clicked = False

    def inner_text(self) -> str:
        return self.text

    def click(self) -> None:
        self.clicked = True


class _Box(_Option):
    """A text field the app types into."""

    def __init__(self, value: str = "") -> None:
        super().__init__(value)
        self.value = value

    def input_value(self) -> str:
        return self.value

    def fill(self, text: str) -> None:
        self.value = text


def _portal(**attrs: object) -> Portal:
    """A Portal with no browser behind it: every step the test is not about is stubbed out."""
    portal = object.__new__(Portal)
    portal.settings = SimpleNamespace(institute_option=DEFAULT_INSTITUTE_OPTION)
    portal.login = Login("039104112", "1982")
    portal.popups = []
    portal._login_sent = False
    portal._log_site = lambda text: None
    portal.__dict__.update(attrs)
    return portal


# ---- matching an institute by name --------------------------------------------------------------

# config.yaml holds the name as it is typed by hand; the portal writes it with quotes and commas
def test_punctuation_is_ignored_when_matching() -> None:
    assert _match_key(INSTITUTE) == _match_key("טבע תעשיות פרמצבטיות בעמ")


def test_the_name_in_config_finds_the_portals_own_spelling() -> None:
    options = [_Option("אסותא מרכזים רפואיים"), _Option(INSTITUTE)]
    assert _best_match(options, DEFAULT_INSTITUTE_OPTION) is options[1]


# A site of the same company is a fair match; the bare word 'טבע' on its own is not
def test_a_longer_name_of_the_same_institute_still_matches() -> None:
    options = [_Option('טבע תעשיות פרמצבטיות בע"מ - מפעל ירושלים')]
    assert _best_match(options, DEFAULT_INSTITUTE_OPTION) is options[0]


def test_a_short_unrelated_name_is_not_matched() -> None:
    assert _best_match([_Option("טבע")], DEFAULT_INSTITUTE_OPTION) is None


# With the exact name there, a longer one that merely contains it must not win
def test_the_exact_name_wins_over_a_longer_one() -> None:
    options = [_Option('טבע תעשיות פרמצבטיות בע"מ - מפעל ירושלים'), _Option(INSTITUTE)]
    assert _best_match(options, DEFAULT_INSTITUTE_OPTION) is options[1]


def test_nothing_offered_means_no_match() -> None:
    assert _best_match([], DEFAULT_INSTITUTE_OPTION) is None


# ---- pressing כניסה ------------------------------------------------------------------------------

def test_the_saved_id_and_year_are_filled_in_and_sent() -> None:
    id_box, year, submit = _Box(), _Box(), _Option("כניסה")
    boxes = {"login_id": id_box, "login_birth_year": year, "login_submit": submit}
    portal = _portal(_first_visible=lambda key, timeout_ms=0: boxes[key])
    assert portal._submit_login() is True
    assert (id_box.value, year.value, submit.clicked) == ("039104112", "1982", True)
    assert portal._login_sent


# Pressing כניסה again sends a new code and voids the one already on its way to the phone
def test_the_filled_in_form_is_not_sent_a_second_time() -> None:
    submit = _Option("כניסה")
    boxes = {"login_id": _Box("039104112"), "login_birth_year": _Box("1982"), "login_submit": submit}
    portal = _portal(_first_visible=lambda key, timeout_ms=0: boxes[key], _login_sent=True)
    assert portal._submit_login() is False
    assert not submit.clicked


# A form that was emptied (the portal dropped the session) is filled in and sent again
def test_an_emptied_form_is_sent_again() -> None:
    submit = _Option("כניסה")
    boxes = {"login_id": _Box(""), "login_birth_year": _Box(""), "login_submit": submit}
    portal = _portal(_first_visible=lambda key, timeout_ms=0: boxes[key], _login_sent=True)
    assert portal._submit_login() is True
    assert submit.clicked


# Not the ID page at all (the code step, or a page the app does not know): over to you
def test_nothing_is_typed_when_the_id_field_is_not_there() -> None:
    portal = _portal(_first_visible=lambda key, timeout_ms=0: None)
    assert portal._submit_login() is False
    assert not portal._login_sent


# ---- what you are asked to do --------------------------------------------------------------------

def test_the_home_page_being_open_ends_the_login() -> None:
    portal = _portal(_home_ready=lambda timeout_ms: True)
    assert portal._login_step() == (True, "")


# Straight after כניסה the only thing left is the code from the phone
def test_you_are_asked_for_the_code_once_the_form_is_sent() -> None:
    portal = _portal(_home_ready=lambda timeout_ms: False, _choose_institute=lambda: False,
                     _submit_login=lambda: True)
    done, note = portal._login_step()
    assert (done, "code sent to your phone" in note) == (False, True)


# The question the portal asks after the code is answered by the app, and then it is in
def test_the_institute_page_is_answered_and_the_login_finishes() -> None:
    answered = []
    portal = _portal(_home_ready=lambda timeout_ms: bool(answered), _submit_login=lambda: False,
                     _choose_institute=lambda: bool(answered.append(1)) or True)
    assert portal._login_step() == (True, "")
    assert answered == [1]


# Nothing the app can do: say so, and pass on whatever the website last said
def test_an_unknown_page_hands_back_what_the_website_said() -> None:
    portal = _portal(_home_ready=lambda timeout_ms: False, _choose_institute=lambda: False,
                     _submit_login=lambda: False, popups=["הקוד נשלח זה עתה, נסה שוב בעוד דקה"])
    done, note = portal._login_step()
    assert done is False
    assert "הקוד נשלח זה עתה" in note
