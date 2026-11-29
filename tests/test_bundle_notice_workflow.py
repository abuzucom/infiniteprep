"""Verify that the packaging matrix inventories and audits its shipped notices."""

from __future__ import annotations

import unittest
from pathlib import Path

import yaml

WORKFLOW_PATH = Path(__file__).resolve().parents[1] / ".github/workflows/build-packages.yml"
AUDIT_COMMAND = "python packaging/audit_bundle_notices.py dist/InfinitePrep"


class BundleNoticeWorkflowTest(unittest.TestCase):
    """Run the notice audit on each bundle before packaging or upload."""

    def test_bundle_matrix_audits_copied_notice(self) -> None:
        """The matrix logs its inventory before checking the notice it ships."""
        workflow = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
        steps = workflow["jobs"]["bundle"]["steps"]
        names = [step.get("name") for step in steps]
        copy_index = names.index("Add license notices to bundle")
        upload_index = names.index("Upload bundle")
        inventory_commands = [
            step for step in steps if step.get("run") == f"{AUDIT_COMMAND} --inventory-only"
        ]
        audit_commands = [step for step in steps if step.get("run") == AUDIT_COMMAND]

        self.assertEqual(len(inventory_commands), 1)
        self.assertEqual(len(audit_commands), 1)
        inventory_step = inventory_commands[0]
        audit_step = audit_commands[0]
        self.assertLess(copy_index, steps.index(inventory_step))
        self.assertLess(steps.index(inventory_step), steps.index(audit_step))
        self.assertLess(steps.index(audit_step), upload_index)
        for step in (inventory_step, audit_step):
            self.assertNotIn("if", step)
            self.assertNotIn("continue-on-error", step)
