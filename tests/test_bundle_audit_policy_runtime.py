"""Run the bundle audit without application dependencies on the import path."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT / "packaging" / "audit_bundle_notices.py"
CHECKER = ROOT / "packaging" / "check_shipped_notices.py"


def _run_isolated(*arguments: str) -> subprocess.CompletedProcess[str]:
    """Start Python without user paths or installed site packages."""
    return subprocess.run(
        [sys.executable, "-E", "-S", "-B", *arguments],
        cwd=ROOT,
        capture_output=True,
        check=False,
        text=True,
    )


class BundleAuditPolicyRuntimeTest(unittest.TestCase):
    """Keep audit startup and lock parsing available to the policy runner."""

    def test_audit_starts_without_site_packages(self) -> None:
        """The audit validates its bundle before loading PyInstaller."""
        result = _run_isolated(str(AUDIT), "packaging", "--inventory-only")

        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("No InfinitePrep executable in the bundle", result.stderr)

    def test_notice_checks_platform_specific_pins(self) -> None:
        """Only the applicable pin participates in the notice comparison."""
        source = """\
import sys
from runpy import run_path

checker = run_path(sys.argv[1])["check_notice"]
lock = f"Example_Package==1.2 ; sys_platform == {sys.platform!r}"
lock += "\\nexample-package==2.0 ; sys_platform == 'unmatched_platform'"
notice = "- example.package 1.2: MIT."
report = checker(lock, notice, {"Example-Package"})
if not report.passed:
    raise SystemExit(str(report))
"""
        result = _run_isolated("-c", source, str(CHECKER))

        self.assertEqual(result.returncode, 0, result.stderr)
