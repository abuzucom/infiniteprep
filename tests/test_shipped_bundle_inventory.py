"""Verify distribution ownership for the PyInstaller bundle inventory."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from importlib.metadata import distributions
from pathlib import Path
from types import ModuleType

INVENTORY_PATH = Path(__file__).resolve().parents[1] / "packaging" / "bundle_inventory.py"
CFFI_EXTENSION = "_cffi_backend.cp312-win_amd64.pyd"


def _load_inventory() -> ModuleType:
    """Load the bundle inventory module by file path."""
    spec = importlib.util.spec_from_file_location("bundle_inventory", INVENTORY_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_distribution(site: Path, name: str, files: tuple[str, ...]) -> str:
    """Create installed files and wheel metadata that records them."""
    for file in files:
        installed_file = site / file
        installed_file.parent.mkdir(parents=True, exist_ok=True)
        installed_file.touch()
    metadata_dir = site / f"{name.replace('.', '_')}-1.0.dist-info"
    metadata_dir.mkdir()
    metadata_path = metadata_dir / "METADATA"
    record_path = metadata_dir / "RECORD"
    metadata_path.write_text(f"Name: {name}\nVersion: 1.0\n", encoding="utf-8")
    metadata_file = metadata_path.relative_to(site).as_posix()
    record_file = record_path.relative_to(site).as_posix()
    record_text = "".join(f"{path},,\n" for path in (*files, metadata_file, record_file))
    record_path.write_text(record_text, encoding="utf-8")
    return metadata_file


class ShippedBundleInventoryTest(unittest.TestCase):
    """Find shipped distributions using exact wheel file ownership."""

    def test_archive_attributes_shared_namespace_modules(self) -> None:
        """Only the distribution with a concrete module in the archive counts."""
        inventory = _load_inventory()
        with tempfile.TemporaryDirectory() as temp:
            site = Path(temp)
            _write_distribution(site, "jaraco.classes", ("jaraco/classes/__init__.py",))
            _write_distribution(site, "jaraco.context", ("jaraco/context/__init__.py",))
            shipped = inventory.find_shipped_distributions(
                {"jaraco", "jaraco.classes"}, (), distributions(path=[site])
            )

        self.assertEqual(shipped, {"jaraco-classes"})

    def test_collected_native_extension_counts(self) -> None:
        """A collected extension counts even when its Python package is absent."""
        inventory = _load_inventory()
        with tempfile.TemporaryDirectory() as temp:
            site = Path(temp)
            _write_distribution(site, "cffi", (CFFI_EXTENSION, "cffi/__init__.py"))
            shipped = inventory.find_shipped_distributions(
                (), (f"_internal/{CFFI_EXTENSION}",), distributions(path=[site])
            )

        self.assertEqual(shipped, {"cffi"})

    def test_collected_metadata_alone_excludes_distribution(self) -> None:
        """Collected metadata alone provides no evidence that the package ships."""
        inventory = _load_inventory()
        with tempfile.TemporaryDirectory() as temp:
            site = Path(temp)
            metadata_file = _write_distribution(site, "pytest", ("pytest/__init__.py",))
            shipped = inventory.find_shipped_distributions(
                (), (f"_internal/{metadata_file}",), distributions(path=[site])
            )

        self.assertEqual(shipped, set())
