"""Behavioral checks for the libva requirement of Qt Multimedia on Linux.

libQt6Multimedia links libva and libva-drm from PySide6 6.12.1 onward. The CI
runners install both packages, and the Linux bundle carries both libraries.
"""

from __future__ import annotations

import importlib.util
import re
import unittest
from pathlib import Path
from types import ModuleType

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
INSTALL_STEP = "Install Linux Qt headless system libraries"
LIBVA_PACKAGES = {"libva2", "libva-drm2"}
BUNDLED_LIBVA = ("_internal/libva.so.2", "_internal/libva-drm.so.2")
KMS_GBM_LIBRARY = "PySide6/Qt/lib/libQt6EglFsKmsGbmSupport.so.6"
QT_LOCK_PIN = re.compile(r"^(?:PySide6(?:_\w+)?|shiboken6)==(\d+\.\d+\.\d+)", re.MULTILINE)
QT_LOCK_PIN_COUNT = 6


def _load_packaging_module(name: str) -> ModuleType:
    """Import a packaging script by file path."""
    path = ROOT / "packaging" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read_installed_packages(workflow: str, job: str) -> set[str]:
    """Return the words of the Linux library install step of a workflow job."""
    document = yaml.safe_load((WORKFLOWS / workflow).read_text(encoding="utf-8"))
    steps = document["jobs"][job]["steps"]
    command = next(step["run"] for step in steps if step.get("name") == INSTALL_STEP)
    return set(command.split())


class LinuxLibvaTest(unittest.TestCase):
    """Linux runners and bundles provide the libraries that Qt Multimedia links."""

    def test_test_matrix_installs_libva(self) -> None:
        """The Ubuntu test leg installs both libva packages."""
        self.assertLessEqual(LIBVA_PACKAGES, _read_installed_packages("ci.yml", "test-matrix"))

    def test_bundle_job_installs_libva(self) -> None:
        """The Linux bundle job installs both libva packages."""
        installed = _read_installed_packages("build-packages.yml", "bundle")
        self.assertLessEqual(LIBVA_PACKAGES, installed)

    def test_bundle_allowlist_accepts_libva(self) -> None:
        """The Linux bundle check accepts both collected libva libraries."""
        checker = _load_packaging_module("check_bundle")
        lines = (checker.ALLOWLIST_DIR / "linux.txt").read_text(encoding="utf-8").splitlines()
        allowlist = checker.index_allowlist(lines)
        for library in BUNDLED_LIBVA:
            with self.subTest(library=library):
                self.assertTrue(allowlist.matches(library))

    def test_linux_drops_kms_gbm(self) -> None:
        """The EGLFS GBM library links only dropped EGLFS files, so it leaves too."""
        filters = _load_packaging_module("bundle_filters")
        self.assertTrue(filters.is_orphaned_qt_component(KMS_GBM_LIBRARY, "linux"))

    def test_readme_names_libva_packages(self) -> None:
        """The setup guide names both packages for Debian and Ubuntu."""
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for package in LIBVA_PACKAGES:
            with self.subTest(package=package):
                self.assertIn(f"`{package}`", readme)


class QtReleaseTest(unittest.TestCase):
    """The Qt packages move together."""

    def test_qt_pins_share_release(self) -> None:
        """The manifest, the lockfile, and the notices name one Qt release."""
        manifest = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        found = re.search(r'"PySide6==([^"]+)"', manifest)
        assert found is not None
        release = found.group(1)
        lock_text = (ROOT / "requirements-lock.txt").read_text(encoding="utf-8")
        self.assertEqual(QT_LOCK_PIN.findall(lock_text), [release] * QT_LOCK_PIN_COUNT)
        notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
        self.assertIn(f"Qt 6 and PySide6 {release} ", notice)
        self.assertIn(f"shiboken6 {release}:", notice)
        self.assertIn(f"pyside-setup.git/tag/?h=v{release}", notice)


if __name__ == "__main__":
    unittest.main()
