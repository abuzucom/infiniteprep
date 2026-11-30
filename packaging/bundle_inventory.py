"""Identify the installed distributions represented in a built PyInstaller bundle."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Iterator
from importlib import import_module
from importlib.metadata import Distribution
from pathlib import Path, PurePosixPath
from typing import Final

PYZ_TYPE: Final[str] = "z"
COLLECTED_PREFIX: Final[str] = "_internal/"
METADATA_SUFFIXES: Final[tuple[str, ...]] = (".dist-info", ".egg-info")
NAME_SEPARATORS = re.compile(r"[-_.]+")


def normalize_distribution_name(name: str) -> str:
    """Fold spelling variants of the same Python distribution name."""
    return NAME_SEPARATORS.sub("-", name).lower()


def read_pyz_modules(executable: Path) -> frozenset[str]:
    """Read the embedded PYZ table from the executable produced by the current build."""
    readers = import_module("PyInstaller.archive.readers")
    archive = readers.CArchiveReader(str(executable))
    pyz_names = [name for name, entry in archive.toc.items() if entry[-1] == PYZ_TYPE]
    if len(pyz_names) != 1:
        raise ValueError("Expected one embedded PYZ archive. Rebuild the InfinitePrep bundle.")
    pyz = archive.open_embedded_archive(pyz_names[0])
    return frozenset(pyz.toc)


def _source_module(path: PurePosixPath) -> str:
    """Translate a wheel's Python source path to a dotted PYZ module name."""
    if path.suffix != ".py":
        return ""
    if path.name == "__init__.py":
        return ".".join(path.parent.parts)
    return ".".join(path.with_suffix("").parts)


def _match_bundle_entries(
    files: Iterable[PurePosixPath], archive_modules: Collection[str], collected: Collection[str]
) -> Iterator[tuple[str, str]]:
    """Yield the bundle file paths and archive module names claimed by a wheel."""
    for path in files:
        if path.is_absolute() or ".." in path.parts:
            continue
        if any(part.endswith(METADATA_SUFFIXES) for part in path.parts):
            continue
        file_name = path.as_posix()
        if file_name in collected:
            yield "file", file_name
        module = _source_module(path)
        if module and module in archive_modules:
            yield "module", module


def find_shipped_distributions(
    archive_modules: Collection[str],
    collected_files: Iterable[str],
    installed: Iterable[Distribution],
) -> frozenset[str]:
    """Return distributions with at least one uniquely owned bundle entry."""
    collected = {path.removeprefix(COLLECTED_PREFIX) for path in collected_files}
    modules = frozenset(archive_modules)
    owners: dict[tuple[str, str], str | None] = {}
    for distribution in installed:
        name = normalize_distribution_name(distribution.name)
        for entry in _match_bundle_entries(distribution.files or (), modules, collected):
            owner = owners.setdefault(entry, name)
            if owner != name:
                # Several wheels can provide the same module in a shared namespace.
                owners[entry] = None
    return frozenset(owner for owner in owners.values() if owner is not None)
