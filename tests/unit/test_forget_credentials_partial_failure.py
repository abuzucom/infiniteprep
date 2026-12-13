"""Protect the forget-credentials flag when the keyring rejects one delete (D266).

A rejected delete must not stop the deletes of the other InfinitePrep keys.
"""

from __future__ import annotations

import keyring
import pytest
from keyring.errors import KeyringError

from infiniteprep.config.credentials import ENV_VAR_MAP, FORGET_FAILED_EXIT_CODE, SERVICE_NAME
from infiniteprep.main import FORGET_CREDENTIALS_FLAG, main
from tests.fixtures.memory_keyring import MemoryKeyring

OTHER_SERVICE = "SomeOtherApp"
OTHER_SERVICE_ENTRY = (OTHER_SERVICE, "acoustid_api_key")
OTHER_SERVICE_VALUE = "kept"
SAVED_VALUE = "placeholder-value"
# forget_all_credentials deletes the keys in ENV_VAR_MAP order.
DELETE_ORDER = tuple(ENV_VAR_MAP)


class OneRejectingKeyring(MemoryKeyring):
    """A memory keyring that rejects the delete of exactly one InfinitePrep key."""

    def __init__(self, rejected_key: str) -> None:
        """Store the name of the one InfinitePrep key whose delete fails."""
        super().__init__()
        self.rejected_key = rejected_key

    def delete_password(self, service: str, username: str) -> None:
        """Raise KeyringError for the rejected key and delete every other key."""
        if (service, username) == (SERVICE_NAME, self.rejected_key):
            raise KeyringError("backend rejected this delete")
        super().delete_password(service, username)


def install_filled_keyring(rejected_key: str) -> OneRejectingKeyring:
    """Install a keyring that holds every InfinitePrep key and one key of another app."""
    backend = OneRejectingKeyring(rejected_key)
    for key_name in DELETE_ORDER:
        backend.set_password(SERVICE_NAME, key_name, SAVED_VALUE)
    backend.set_password(*OTHER_SERVICE_ENTRY, OTHER_SERVICE_VALUE)
    keyring.set_keyring(backend)
    return backend


@pytest.mark.usefixtures("restore_keyring")
@pytest.mark.parametrize("rejected_key", [DELETE_ORDER[0], DELETE_ORDER[-1]], ids=["first", "last"])
def test_rejected_delete_spares_other_deletes(rejected_key: str) -> None:
    """One rejected delete returns the failure code and every other InfinitePrep key goes."""
    backend = install_filled_keyring(rejected_key)

    exit_code = main([FORGET_CREDENTIALS_FLAG])

    assert exit_code == FORGET_FAILED_EXIT_CODE
    assert backend.store == {
        (SERVICE_NAME, rejected_key): SAVED_VALUE,
        OTHER_SERVICE_ENTRY: OTHER_SERVICE_VALUE,
    }
