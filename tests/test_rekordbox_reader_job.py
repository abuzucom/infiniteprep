"""The CI job reads the rekordbox export with a pinned second reader."""

from __future__ import annotations

import tomllib
import unittest
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
READER_FOLDER = ROOT / "tests" / "rekordbox_reader"
JOB_NAME = "rekordbox-reader"
REGISTRY = "registry+https://github.com/rust-lang/crates.io-index"


class RekordboxReaderJobTest(unittest.TestCase):
    """The job stays read-only, builds from the lock, and runs the comparison."""

    def setUp(self) -> None:
        """Read the job."""
        workflow: dict[str, Any] = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))
        self.job = workflow["jobs"][JOB_NAME]
        self.commands = [step["run"] for step in self.job["steps"] if "run" in step]

    def test_job_runs_the_comparison(self) -> None:
        """The locked build comes before the comparison."""
        build = self.commands.index("cargo build --locked")
        check = next(
            index for index, command in enumerate(self.commands) if "check_export.py" in command
        )

        self.assertLess(build, check)

    def test_job_reads_only(self) -> None:
        """The job holds no write permission and keeps no credential."""
        self.assertEqual(self.job["permissions"], {"contents": "read"})
        self.assertIs(self.job["steps"][0]["with"]["persist-credentials"], False)

    def test_every_crate_is_pinned(self) -> None:
        """Each dependency names one version, and each crate has a checksum."""
        manifest = tomllib.loads((READER_FOLDER / "Cargo.toml").read_text(encoding="utf-8"))
        lock = tomllib.loads((READER_FOLDER / "Cargo.lock").read_text(encoding="utf-8"))

        for version in manifest["dependencies"].values():
            self.assertTrue(version.startswith("="))
        external = [item for item in lock["package"] if item["name"] != JOB_NAME]
        self.assertTrue(external)
        for package in external:
            self.assertEqual(package["source"], REGISTRY)
            self.assertIn("checksum", package)


if __name__ == "__main__":
    unittest.main()
