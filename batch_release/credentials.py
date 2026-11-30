"""Portal login details, kept in Windows Credential Manager (encrypted under your Windows account)."""
from dataclasses import dataclass

import keyring
from keyring.errors import PasswordDeleteError

SERVICE = "batch-release-autofiler"

# Keys used on the old portal (username + password). They are deleted when a new login is saved, so no
# stale password is left behind on a PC that was used before the portal moved to ID + year of birth.
LEGACY_KEYS = ("username", "password")


@dataclass
class Login:
    """What the MOH identification page asks for: ID number (ת.ז) and year of birth."""
    id_number: str
    birth_year: str


# Saved login for a SAP user, or None if it was never saved on this Windows account
def get_login(sap_user: str) -> Login | None:
    id_number = keyring.get_password(SERVICE, f"{sap_user}/id_number")
    birth_year = keyring.get_password(SERVICE, f"{sap_user}/birth_year")
    if not id_number or not birth_year:
        return None
    return Login(id_number, birth_year)


# Save (or replace) the ID number + year of birth for a SAP user
def save_login(sap_user: str, id_number: str, birth_year: str) -> None:
    keyring.set_password(SERVICE, f"{sap_user}/id_number", id_number.strip())
    keyring.set_password(SERVICE, f"{sap_user}/birth_year", birth_year.strip())
    _forget(sap_user, LEGACY_KEYS)


# Forget the saved login for a SAP user (including anything left from the old portal)
def delete_login(sap_user: str) -> None:
    _forget(sap_user, ("id_number", "birth_year", *LEGACY_KEYS))


def _forget(sap_user: str, keys: tuple[str, ...]) -> None:
    for key in keys:
        try:
            keyring.delete_password(SERVICE, f"{sap_user}/{key}")
        except PasswordDeleteError:
            pass
