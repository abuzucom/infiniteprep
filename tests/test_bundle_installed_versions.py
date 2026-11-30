"""Validate installed distribution versions against the bundle lockfile."""

from __future__ import annotations

import unittest

from tests.test_check_shipped_notices import _load_checker

LOCK_TEXT = "cffi==2.1.1\n"
NOTICE_TEXT = "- cffi 2.1.1: MIT-0.\n"


class BundleInstalledVersionTest(unittest.TestCase):
    """Require the installed wheel, lockfile, and NOTICE to agree."""

    def test_notice_reports_installed_pin_mismatch(self) -> None:
        """Matching NOTICE and lockfile versions cannot hide a different wheel version."""
        checker = _load_checker()
        report = checker.check_notice(LOCK_TEXT, NOTICE_TEXT, {"CFFI": "2.2.0"})

        self.assertFalse(report.passed)
        self.assertEqual(report.installed_mismatches, (("cffi", "2.2.0", "2.1.1"),))
        self.assertFalse(report.missing)
        self.assertFalse(report.stale)

    def test_notice_accepts_matching_installed_pin(self) -> None:
        """Accept a wheel when its version matches NOTICE and the lockfile."""
        checker = _load_checker()
        report = checker.check_notice(LOCK_TEXT, NOTICE_TEXT, {"CFFI": "2.1.1"})

        self.assertTrue(report.passed)
