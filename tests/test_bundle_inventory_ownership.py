"""Verify that shared wheel files do not establish distribution ownership."""

from __future__ import annotations

import tempfile
import unittest
from importlib.metadata import distributions
from pathlib import Path

from tests.test_shipped_bundle_inventory import _load_inventory, _write_distribution


class BundleInventoryOwnershipTest(unittest.TestCase):
    """Require an unambiguous bundle file or archive module to identify a wheel."""

    def test_shared_files_exclude_unshipped_wheel(self) -> None:
        """A wheel with only shared files in the bundle does not count as shipped."""
        inventory = _load_inventory()
        shared_files = ("widgets/__init__.py", "widgets/py.typed")
        with tempfile.TemporaryDirectory() as temp:
            site = Path(temp)
            _write_distribution(site, "widgets-core", (*shared_files, "widgets/core.pyd"))
            _write_distribution(site, "widgets-extra", (*shared_files, "widgets/extra.pyd"))
            shipped = inventory.find_shipped_distributions(
                {"widgets"},
                ("_internal/widgets/core.pyd", "_internal/widgets/py.typed"),
                distributions(path=[site]),
            )

        self.assertEqual(shipped, {"widgets-core"})
