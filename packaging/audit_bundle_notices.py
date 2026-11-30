"""Audit a built bundle from the Python environment that built it."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from importlib.metadata import distributions
from pathlib import Path
from typing import Final

from bundle_inventory import (
    find_shipped_distributions,
    normalize_distribution_name,
    read_pyz_modules,
)
from check_bundle import inventory_bundle
from check_shipped_notices import NoticeReport, check_notice

ROOT: Final[Path] = Path(__file__).resolve().parents[1]
LOCK_FILE: Final[Path] = ROOT / "requirements-lock.txt"
EXECUTABLE: Final[str] = "InfinitePrep.exe" if sys.platform == "win32" else "InfinitePrep"


def _read_inventory(bundle: Path, executable: Path) -> dict[str, str]:
    """Return the names and installed versions of distributions in the bundle."""
    modules = read_pyz_modules(executable)
    files = inventory_bundle(bundle).regular_files
    installed = {
        normalize_distribution_name(dist.name): dist for dist in distributions() if dist.name
    }
    shipped = find_shipped_distributions(modules, files, installed.values())
    if not shipped:
        raise ValueError("No distributions matched. Run the audit in the build environment.")
    return {name: installed[name].version for name in sorted(shipped)}


def _print_report(report: NoticeReport) -> None:
    """Print the entries that need correction before packaging."""
    for name in report.missing:
        print(f"Missing NOTICE entry for {name}.", file=sys.stderr)
    for name, recorded, pinned in report.stale:
        message = f"Stale NOTICE entry for {name}. Found {recorded}. Expected {pinned}."
        print(message, file=sys.stderr)
    for name, installed, pinned in report.installed_mismatches:
        message = f"Installed version mismatch for {name}. Found {installed}. Expected {pinned}."
        print(message, file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    """List bundled distributions or check their pinned NOTICE entries."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path, help="The built InfinitePrep bundle folder.")
    parser.add_argument(
        "--inventory-only", action="store_true", help="List shipped distributions and versions."
    )
    args = parser.parse_args(argv)
    bundle = args.bundle.resolve()
    if bundle == ROOT or not bundle.is_relative_to(ROOT):
        parser.error("Bundle must be inside this checkout.")
    executable = (bundle / EXECUTABLE).resolve()
    if not executable.is_relative_to(bundle) or not executable.is_file():
        parser.error("No InfinitePrep executable in the bundle. Build it before running the audit.")
    try:
        shipped = _read_inventory(bundle, executable)
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        parser.error(f"Cannot read the bundle inventory ({type(error).__name__}). Check the build.")
    if args.inventory_only:
        for name, version in shipped.items():
            print(f"{name} {version}")
        return 0
    notice = (bundle / "NOTICE").resolve()
    if not notice.is_relative_to(bundle) or not notice.is_file():
        parser.error("No NOTICE file in the bundle. Copy NOTICE into it before running the audit.")
    report = check_notice(
        LOCK_FILE.read_text(encoding="utf-8"), notice.read_text(encoding="utf-8"), shipped
    )
    _print_report(report)
    return int(not report.passed)


if __name__ == "__main__":
    sys.exit(main())
