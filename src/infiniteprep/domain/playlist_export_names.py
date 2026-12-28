"""Sanitize the folder and file names a playlist tree export writes."""

from __future__ import annotations

from typing import Final

# The characters that Windows forbids in a file name. macOS and Linux accept them, so the
# export uses the strict set for every platform.
ILLEGAL_NAME_CHARACTERS: Final[str] = '<>:"/\\|?*'
# The control characters and DEL never belong in a file name.
DELETE_CODE_POINT: Final[int] = 0x7F
CONTROL_CHARACTERS: Final[str] = "".join(chr(code) for code in range(0x20)) + chr(DELETE_CODE_POINT)
# Windows keeps these names for its devices, with any extension.
WINDOWS_RESERVED_NAMES: Final[frozenset[str]] = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{index}" for index in range(1, 10)}
    | {f"LPT{index}" for index in range(1, 10)}
)
# Most file systems cap a single name at 255 bytes.
MAX_NAME_LENGTH: Final[int] = 255
# A name that holds nothing usable still needs a file name.
FALLBACK_NAME: Final[str] = "untitled"
# The replacement keeps the name readable where a character was removed.
REPLACEMENT_CHARACTER: Final[str] = "-"
# The reserved names match before the first dot, so "NUL.txt" is reserved too.
RESERVED_NAME_STEM_SEPARATOR: Final[str] = "."


def sanitize_export_name(name: str) -> str:
    """Return a name that Windows, macOS, and Linux all accept.

    Illegal and control characters become a dash, trailing dots and spaces go, a reserved
    Windows device name gains a leading underscore, and a name that ends up empty takes a
    fallback. The result never holds a path separator, so it cannot escape its folder.
    """
    cleaned = name
    for character in ILLEGAL_NAME_CHARACTERS + CONTROL_CHARACTERS:
        cleaned = cleaned.replace(character, REPLACEMENT_CHARACTER)
    cleaned = _cut_name(cleaned)
    if not cleaned:
        return FALLBACK_NAME
    stem = cleaned.split(RESERVED_NAME_STEM_SEPARATOR, 1)[0].upper()
    if stem in WINDOWS_RESERVED_NAMES:
        # The prefix adds one byte, so the name needs the cut again.
        return _cut_name(f"_{cleaned}")
    return cleaned


def _cut_name(name: str) -> str:
    """Cut a name to the length limit, then drop the dots and spaces the cut leaves last."""
    return truncate_to_byte_limit(name, MAX_NAME_LENGTH).rstrip(". ")


def truncate_to_byte_limit(name: str, limit: int) -> str:
    """Cut a name to the byte limit without splitting a code point.

    A file system counts bytes, not characters. A name of 255 multibyte characters reaches
    1020 bytes, and the write fails on a file system that caps one name at 255 bytes.
    """
    encoded = name.encode("utf-8")
    if len(encoded) <= limit:
        return name
    return encoded[:limit].decode("utf-8", errors="ignore")
