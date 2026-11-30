"""Compare the NOTICE entries for shipped Python distributions with their lock pins."""

from __future__ import annotations

import re
import sys
from collections.abc import Collection
from typing import NamedTuple

NAME_SEPARATORS = re.compile(r"[-_.]+")
EXACT_PIN = re.compile(r"([a-zA-Z0-9][a-zA-Z0-9_.-]*)==([0-9][a-zA-Z0-9.!+_-]*)")
PLATFORM_MARKER = re.compile(r"""sys_platform\s*==\s*(?P<quote>["'])([a-z0-9_]+)(?P=quote)""")


class NoticeReport(NamedTuple):
    """List missing distributions and stale entries in name order."""

    missing: tuple[str, ...]
    stale: tuple[tuple[str, str, str], ...]

    @property
    def passed(self) -> bool:
        """Return whether each shipped pin has a matching entry."""
        return not (self.missing or self.stale)


def _normalize_name(name: str) -> str:
    """Fold spelling variants in lock pins and NOTICE entries."""
    return NAME_SEPARATORS.sub("-", name).lower()


def _matches_build_platform(marker: str) -> bool:
    """Evaluate a platform marker from the generated lockfile."""
    match = PLATFORM_MARKER.fullmatch(marker.strip())
    if match is None:
        raise ValueError("Unsupported lock marker. Update the audit for the generated lock format.")
    return match[2] == sys.platform


def _read_active_pins(lock_text: str) -> dict[str, str]:
    """Read exact lock pins applicable to the interpreter that built the bundle."""
    pins: dict[str, str] = {}
    for line in lock_text.splitlines():
        entry = line.strip().removesuffix("\\").rstrip()
        if not entry or entry.startswith(("#", "--hash=")):
            continue
        requirement, separator, marker = entry.partition(";")
        if separator and not _matches_build_platform(marker):
            continue
        pin = EXACT_PIN.fullmatch(requirement.strip())
        if pin is None:
            raise ValueError("Missing exact pin. Restore the generated lock entry.")
        name = _normalize_name(pin[1])
        version = pin[2]
        if pins.get(name, version) != version:
            raise ValueError(f"Ambiguous pin for {name}. Restore the generated lock entry.")
        pins[name] = version
    return pins


def _read_notice_versions(notice_text: str) -> dict[str, set[str]]:
    """Read versioned package names from NOTICE bullet headings."""
    versions: dict[str, set[str]] = {}
    for line in notice_text.splitlines():
        if not line.startswith("- "):
            continue
        heading, separator, _license = line[2:].partition(":")
        if not separator:
            continue
        names = heading.partition(" (")[0]
        for entry in names.split(" and "):
            words = entry.split()
            if len(words) == 2 and words[1][0].isdigit():
                name, version = words
                versions.setdefault(_normalize_name(name), set()).add(version)
    return versions


def check_notice(
    lock_text: str, notice_text: str, shipped_packages: Collection[str]
) -> NoticeReport:
    """Check only distributions from the current platform's lock and bundle inventory."""
    pins = _read_active_pins(lock_text)
    versions = _read_notice_versions(notice_text)
    shipped = {_normalize_name(name) for name in shipped_packages}
    missing: list[str] = []
    stale: list[tuple[str, str, str]] = []
    for name in sorted(pins.keys() & shipped):
        recorded = versions.get(name)
        if recorded is None:
            missing.append(name)
            continue
        pinned = pins[name]
        stale.extend((name, version, pinned) for version in sorted(recorded) if version != pinned)
    return NoticeReport(tuple(missing), tuple(stale))
