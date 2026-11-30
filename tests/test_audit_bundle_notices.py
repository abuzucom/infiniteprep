"""Verify bundle NOTICE audit input handling through its command line."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AUDIT_SCRIPT = ROOT / "packaging" / "audit_bundle_notices.py"


def _run_audit(*args: str) -> subprocess.CompletedProcess[str]:
    """Run the real command from the repository root."""
    return subprocess.run(
        [sys.executable, "-B", str(AUDIT_SCRIPT), *args],
        cwd=ROOT,
        capture_output=True,
        check=False,
        text=True,
    )


class BundleNoticeAuditTest(unittest.TestCase):
    """Reject invalid input before reading any package metadata."""

    def test_inventory_rejects_missing_executable(self) -> None:
        """Inventory mode requires a built executable inside the bundle folder."""
        result = _run_audit("packaging", "--inventory-only")

        self.assertEqual(result.returncode, 2)
        self.assertIn("No InfinitePrep executable in the bundle", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_audit_rejects_paths_outside_checkout(self) -> None:
        """The audit cannot read a bundle path outside the checkout."""
        result = _run_audit("..")

        self.assertEqual(result.returncode, 2)
        self.assertIn("Bundle must be inside this checkout", result.stderr)
        self.assertEqual(result.stdout, "")
