"""Identify the installed distributions represented in a built PyInstaller bundle."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from importlib import import_module
from importlib.metadata import Distribution
from pathlib import Path, PurePosixPath
from typing import Final

from packaging.utils import canonicalize_name

PYZ_TYPE: Final[str] = "z"
COLLECTED_PREFIX: Final[str] = "_internal/"
METADATA_SUFFIXES: Final[tuple[str, ...]] = (".dist-info", ".egg-info")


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


def _contains_shipped_file(
    files: Iterable[PurePosixPath], archive_modules: Collection[str], collected: Collection[str]
) -> bool:
    """Match wheel RECORD paths to bundle files or their corresponding module names."""
    for path in files:
        if path.is_absolute() or ".." in path.parts:
            continue
        if any(part.endswith(METADATA_SUFFIXES) for part in path.parts):
            continue
        module = _source_module(path)
        if path.as_posix() in collected or (module and module in archive_modules):
            return True
    return False


def find_shipped_distributions(
    archive_modules: Collection[str],
    collected_files: Iterable[str],
    installed: Iterable[Distribution],
) -> frozenset[str]:
    """Return normalized distribution names with a file in either bundle inventory."""
    collected = {path.removeprefix(COLLECTED_PREFIX) for path in collected_files}
    modules = frozenset(archive_modules)
    return frozenset(
        canonicalize_name(distribution.name)
        for distribution in installed
        if _contains_shipped_file(distribution.files or (), modules, collected)
    )
