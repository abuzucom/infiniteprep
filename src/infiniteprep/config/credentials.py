"""OS keyring and environment variable credential storage (Section 14)."""

from __future__ import annotations

import logging
import os
from typing import Final

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

logger = logging.getLogger(__name__)

SERVICE_NAME: Final[str] = "InfinitePrep"
FORGET_FAILED_EXIT_CODE: Final[int] = 1
ENV_VAR_MAP: Final[dict[str, str]] = {
    "acoustid_api_key": "INFINITEPREP_ACOUSTID_API_KEY",
    "discogs_token": "INFINITEPREP_DISCOGS_TOKEN",
    "acrcloud_access_key": "INFINITEPREP_ACRCLOUD_ACCESS_KEY",
    "acrcloud_access_secret": "INFINITEPREP_ACRCLOUD_ACCESS_SECRET",
    "llm_api_key": "INFINITEPREP_LLM_API_KEY",
}


class CredentialStoreError(RuntimeError):
    """Raised when the OS keyring backend is unavailable or rejects a credential operation."""


class CredentialStore:
    """Stores and retrieves API tokens via OS keyring or explicit in-memory test store."""

    def __init__(self, use_memory_backend: bool = False) -> None:
        """Initialize CredentialStore with OS keyring or isolated memory dictionary."""
        self.use_memory_backend = use_memory_backend
        self._memory: dict[str, str] = {}

    def get_secret(self, key_name: str) -> str | None:
        """Retrieve a secret by key_name from environment variable, memory, or OS keyring."""
        env_name = ENV_VAR_MAP.get(key_name)
        if env_name and os.environ.get(env_name):
            return os.environ[env_name]
        if self.use_memory_backend:
            return self._memory.get(key_name)
        try:
            return keyring.get_password(SERVICE_NAME, key_name)
        except (KeyringError, OSError, RuntimeError) as exc:
            logger.warning(
                "OS keyring failed while reading credential '%s': %s",
                key_name,
                exc.__class__.__name__,
            )
            raise CredentialStoreError(
                f"Secure OS keyring unavailable for '{key_name}'; "
                "configure system keyring or environment variable."
            ) from exc

    def set_secret(self, key_name: str, secret_value: str) -> None:
        """Store a secret in memory (only when use_memory_backend=True) or the OS keyring."""
        if self.use_memory_backend:
            self._memory[key_name] = secret_value
            return
        try:
            keyring.set_password(SERVICE_NAME, key_name, secret_value)
        except (KeyringError, OSError, RuntimeError) as exc:
            logger.warning(
                "OS keyring failed while storing credential '%s': %s",
                key_name,
                exc.__class__.__name__,
            )
            raise CredentialStoreError(
                f"Failed to store credential '{key_name}' in OS keyring; "
                "refusing plaintext fallback."
            ) from exc

    def delete_secret(self, key_name: str) -> None:
        """Remove a stored secret from memory or OS keyring."""
        if self.use_memory_backend:
            self._memory.pop(key_name, None)
            return
        try:
            self._delete_from_keyring(key_name)
        except (KeyringError, OSError, RuntimeError) as exc:
            logger.warning(
                "OS keyring failed while deleting credential '%s': %s",
                key_name,
                exc.__class__.__name__,
            )
            raise CredentialStoreError(
                f"Failed to delete credential '{key_name}' from OS keyring."
            ) from exc

    @staticmethod
    def _delete_from_keyring(key_name: str) -> None:
        """Delete a key, and accept a failed delete only when no key is stored.

        Some backends raise PasswordDeleteError for a refused delete too. A read tells an
        absent key from a key that is still stored.
        """
        try:
            keyring.delete_password(SERVICE_NAME, key_name)
        except PasswordDeleteError:
            if keyring.get_password(SERVICE_NAME, key_name) is not None:
                raise
            logger.info("Credential '%s' was not present in OS keyring during delete.", key_name)

    def clear_memory(self) -> None:
        """Explicitly clear any secrets held in the in-memory test backend."""
        self._memory.clear()


def forget_all_credentials(store: CredentialStore | None = None) -> int:
    """Delete every key InfinitePrep saves in the OS keyring.

    The Windows uninstaller runs this when its saved-keys box is checked (D266). A key
    that was never saved is not an error. Returns 0, or FORGET_FAILED_EXIT_CODE when the
    keyring rejects a delete. A rejected delete does not stop the deletes of the other keys.
    """
    target = store or CredentialStore()
    failed_keys = [key_name for key_name in ENV_VAR_MAP if not _forget_one(target, key_name)]
    if failed_keys:
        return FORGET_FAILED_EXIT_CODE
    return 0


def _forget_one(target: CredentialStore, key_name: str) -> bool:
    """Delete one saved key and return False when the keyring rejects the delete."""
    try:
        target.delete_secret(key_name)
    except CredentialStoreError:
        logger.exception("Saved key %s could not be removed from the OS keyring.", key_name)
        return False
    return True
