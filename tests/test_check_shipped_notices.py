"""Verify NOTICE coverage against locked packages present in a bundle."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path
from types import ModuleType

CHECKER_PATH = Path(__file__).resolve().parents[1] / "packaging" / "check_shipped_notices.py"
LOCK_TEXT = """\
cffi==2.1.1
jinja2==3.1.6
platformdirs==4.14.8
pytest==9.2.0
qt-material==2.17
"""


def _load_checker() -> ModuleType:
    """Load the packaging checker by file path."""
    spec = importlib.util.spec_from_file_location("check_shipped_notices", CHECKER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ShippedNoticeTest(unittest.TestCase):
    """Report missing notices and versions for the locked bundle inventory."""

    def test_shipped_notices_report_missing_package(self) -> None:
        """A locked package in the bundle requires its own notice entry."""
        checker = _load_checker()
        report = checker.check_notice(LOCK_TEXT, "- Qt 6: LGPL-3.0-only.\n", {"cffi"})

        self.assertFalse(report.passed)
        self.assertEqual(tuple(report.missing), ("cffi",))
        self.assertFalse(report.stale)

    def test_shipped_notices_report_stale_version(self) -> None:
        """A grouped notice entry reports the listed version and the locked version."""
        checker = _load_checker()
        notice = "- Jinja2 3.1.6 and platformdirs 4.14.2: BSD-3-Clause and MIT.\n"
        report = checker.check_notice(LOCK_TEXT, notice, {"Jinja2", "platformdirs"})

        self.assertFalse(report.passed)
        self.assertFalse(report.missing)
        self.assertEqual(tuple(report.stale), (("platformdirs", "4.14.2", "4.14.8"),))

    def test_shipped_notices_ignore_unbundled_package(self) -> None:
        """A complete notice passes when the bundle omits a locked test dependency."""
        checker = _load_checker()
        notice = "- qt-material 2.17: BSD-2-Clause.\n"
        report = checker.check_notice(LOCK_TEXT, notice, {"qt_material"})

        self.assertTrue(report.passed)
        self.assertFalse(report.missing)
        self.assertFalse(report.stale)
