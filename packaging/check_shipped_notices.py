"""Compare the NOTICE entries for shipped Python distributions with their lock pins."""

from __future__ import annotations

from collections.abc import Collection
from typing import NamedTuple

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


class NoticeReport(NamedTuple):
    """List missing distributions and stale entries in name order."""

    missing: tuple[str, ...]
    stale: tuple[tuple[str, str, str], ...]

    @property
    def passed(self) -> bool:
        """Return whether each shipped pin has a matching entry."""
        return not (self.missing or self.stale)


def _read_active_pins(lock_text: str) -> dict[str, str]:
    """Read exact lock pins applicable to the interpreter that built the bundle."""
    pins: dict[str, str] = {}
    for line in lock_text.splitlines():
        entry = line.strip().removesuffix("\\").rstrip()
        if not entry or entry.startswith(("#", "--hash=")):
            continue
        requirement = Requirement(entry)
        marker = requirement.marker
        if marker is not None and not marker.evaluate():
            continue
        name = canonicalize_name(requirement.name)
        specifiers = tuple(requirement.specifier)
        if len(specifiers) != 1 or specifiers[0].operator != "==":
            raise ValueError(f"Missing exact pin for {name}. Restore the generated lock entry.")
        version = specifiers[0].version
        if "*" in version or pins.get(name, version) != version:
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
                versions.setdefault(canonicalize_name(name), set()).add(version)
    return versions


def check_notice(
    lock_text: str, notice_text: str, shipped_packages: Collection[str]
) -> NoticeReport:
    """Check only distributions from the current platform's lock and bundle inventory."""
    pins = _read_active_pins(lock_text)
    versions = _read_notice_versions(notice_text)
    shipped = {canonicalize_name(name) for name in shipped_packages}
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
