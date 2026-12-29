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
UNREVIEWED_LIBVA = "_internal/libva-x11.so.2"
INSTALL_COMMAND = "apt-get install"
KMS_GBM_LIBRARY = "PySide6/Qt/lib/libQt6EglFsKmsGbmSupport.so.6"
# The only file in the 6.12.1 wheels that links the GBM library.
KMS_GBM_LOADER = "PySide6/Qt/plugins/egldeviceintegrations/libqeglfs-kms-integration.so"
# The first name differs before the ".so" suffix. Playback loads the second.
KEPT_QT_LIBRARIES = (
    "PySide6/Qt/lib/libQt6EglFsKmsGbmSupportExtra.so.6",
    "PySide6/Qt/lib/libQt6Multimedia.so.6",
)
QT_LOCK_PIN = re.compile(r"^(PySide6(?:_\w+)?|shiboken6)==([\d.]+)", re.MULTILINE)
QT_PACKAGES = {"PySide6", "PySide6_Addons", "PySide6_Essentials", "shiboken6"}
# These two wheels append a build number to the Qt version.
QT_BUILD_PACKAGES = {"PySide6_Pdf", "PySide6_WebEngine"}


def _load_packaging_module(name: str) -> ModuleType:
    """Import a packaging script by file path."""
    path = ROOT / "packaging" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read_installed_packages(workflow: str, job: str) -> set[str]:
    """Return the arguments of the apt-get install command of a workflow job."""
    document = yaml.safe_load((WORKFLOWS / workflow).read_text(encoding="utf-8"))
    steps = document["jobs"][job]["steps"]
    commands = [step["run"] for step in steps if step.get("name") == INSTALL_STEP]
    if len(commands) != 1:
        raise AssertionError(f"{workflow} job {job} needs one step named {INSTALL_STEP!r}.")
    joined_lines = commands[0].replace("\\\n", " ").splitlines()
    installs = [line for line in joined_lines if INSTALL_COMMAND in line]
    if len(installs) != 1:
        raise AssertionError(f"{workflow} job {job} needs one {INSTALL_COMMAND} command.")
    arguments = installs[0].partition(INSTALL_COMMAND)[2].partition("#")[0]
    return set(arguments.split())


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
        self.assertFalse(allowlist.matches(UNREVIEWED_LIBVA))

    def test_linux_drops_kms_gbm(self) -> None:
        """The EGLFS GBM library and its only loader leave the Linux bundle."""
        filters = _load_packaging_module("bundle_filters")
        self.assertTrue(filters.is_orphaned_qt_component(KMS_GBM_LIBRARY, "linux"))
        self.assertTrue(filters.is_unused_linux_plugin(KMS_GBM_LOADER))
        for library in KEPT_QT_LIBRARIES:
            with self.subTest(library=library):
                self.assertFalse(filters.is_orphaned_qt_component(library, "linux"))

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
        pins = dict(QT_LOCK_PIN.findall(lock_text))
        self.assertEqual(set(pins), QT_PACKAGES | QT_BUILD_PACKAGES)
        for package in QT_PACKAGES:
            self.assertEqual(pins[package], release, package)
        builds = {pins[package] for package in QT_BUILD_PACKAGES}
        self.assertEqual(len(builds), 1, builds)
        self.assertRegex(builds.pop(), rf"\A{re.escape(release)}\.\d+\Z")
        notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
        self.assertIn(f"Qt 6 and PySide6 {release} ", notice)
        self.assertIn(f"shiboken6 {release}:", notice)
        self.assertIn(f"pyside-setup.git/tag/?h=v{release}", notice)


if __name__ == "__main__":
    unittest.main()
