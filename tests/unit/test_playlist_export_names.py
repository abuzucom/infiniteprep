"""Cover the name sanitizer that the playlist tree export writes with."""

from __future__ import annotations

import pytest

from infiniteprep.domain.playlist_export_names import (
    MAX_NAME_LENGTH,
    sanitize_export_name,
)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Warmup", "Warmup"),
        ("Bad:Name*?", "Bad-Name--"),
        ('quote"and<angle>', "quote-and-angle-"),
        ("slash/back\\slash", "slash-back-slash"),
        ("trailing dots...", "trailing dots"),
        ("trailing spaces   ", "trailing spaces"),
        ("CON", "_CON"),
        ("con", "_con"),
        ("COM1", "_COM1"),
        ("LPT9", "_LPT9"),
        ("NUL.txt", "_NUL.txt"),
        ("COM10", "COM10"),
        ("   ", "untitled"),
        ("", "untitled"),
    ],
)
def test_sanitize_export_name(name: str, expected: str) -> None:
    """Illegal characters, trailing marks, and reserved names change in the known way."""
    assert sanitize_export_name(name) == expected


def test_sanitize_keeps_clean_name() -> None:
    """A name that every file system accepts stays the same."""
    assert sanitize_export_name("Friday Set") == "Friday Set"


def test_sanitize_cuts_long_name() -> None:
    """A name longer than the file name limit is cut to the limit."""
    sanitized = sanitize_export_name("a" * 400)
    assert len(sanitized) == MAX_NAME_LENGTH


def test_sanitize_removes_control_characters() -> None:
    """A control character in a name never reaches the file system."""
    sanitized = sanitize_export_name("set\x01name")
    assert sanitized == "set-name"


def test_sanitize_keeps_dashes() -> None:
    """A name with spaces and dashes keeps them."""
    assert sanitize_export_name("Friday - warm up") == "Friday - warm up"
