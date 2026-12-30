"""The macOS DMG test retries the eject while another process uses the image."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW_PATH = ROOT / ".github/workflows/build-packages.yml"
STEP_NAME = "Test macOS DMG"
# The setup of the step ends at this line. The checks after it need macOS tools.
FIRST_CHECK = 'app="$mount/InfinitePrep.app"'
EJECT_ATTEMPTS = 5
BUSY_STATUS = 16
CHECK_FAILURE = 7
SCRIPT_TIMEOUT_SECONDS = 30
BASH = ("bash", "--noprofile", "--norc", "-e", "-o", "pipefail")
# The first BUSY_COUNT eject calls fail the way a busy volume does.
FAKE_HDIUTIL = f"""#!/bin/bash
[ "$1" = detach ] || exit 0
echo "$2" >> "$CALLS"
[ "$(wc -l < "$CALLS")" -gt "$BUSY_COUNT" ] || exit {BUSY_STATUS}
"""
FAKE_LSOF = "#!/bin/bash\necho 'holder of the image'\n"
FAKE_SLEEP = "#!/bin/bash\nexit 0\n"


def _read_step_setup() -> str:
    """Return the part of the step that mounts the image and plans the eject."""
    workflow = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["bundle"]["steps"]
    [run] = [step["run"] for step in steps if step.get("name") == STEP_NAME]
    setup, marker, _checks = run.partition(FIRST_CHECK)
    if not marker:
        raise AssertionError(f"{STEP_NAME} has no line {FIRST_CHECK}")
    return setup


@unittest.skipIf(os.name == "nt", "The step runs in bash on macOS only.")
class DmgEjectTest(unittest.TestCase):
    """The step ejects the image and keeps the result of the checks."""

    def _run_step(self, busy_count: int, check_status: int = 0) -> tuple[int, int, str]:
        """Run the setup with fake tools and return the status, eject calls, and output."""
        with tempfile.TemporaryDirectory() as folder:
            tools = Path(folder) / "bin"
            tools.mkdir()
            for name, text in (
                ("hdiutil", FAKE_HDIUTIL),
                ("lsof", FAKE_LSOF),
                ("sleep", FAKE_SLEEP),
            ):
                tool = tools / name
                tool.write_text(text, encoding="utf-8")
                tool.chmod(0o755)
            calls = Path(folder) / "calls.txt"
            environment = {
                "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}",
                "RUNNER_TEMP": folder,
                "APP_VERSION": "1.2.3",
                "CALLS": str(calls),
                "BUSY_COUNT": str(busy_count),
            }
            result = subprocess.run(
                [*BASH, "-c", f"{_read_step_setup()}\nexit {check_status}\n"],
                env=environment,
                capture_output=True,
                text=True,
                timeout=SCRIPT_TIMEOUT_SECONDS,
                check=False,
            )
            ejects = calls.read_text(encoding="utf-8").splitlines()
            self.assertEqual(set(ejects), {f"{folder}/dmg-mount"})
            return result.returncode, len(ejects), result.stdout + result.stderr

    def test_free_image_ejects_once(self) -> None:
        """An image that nothing uses needs one eject."""
        status, ejects, _output = self._run_step(busy_count=0)
        self.assertEqual((status, ejects), (0, 1))

    def test_busy_image_ejects_after_retry(self) -> None:
        """The step passes when the image becomes free on the last attempt."""
        status, ejects, _output = self._run_step(busy_count=EJECT_ATTEMPTS - 1)
        self.assertEqual((status, ejects), (0, EJECT_ATTEMPTS))

    def test_stuck_image_fails_with_holders(self) -> None:
        """The step fails after the last attempt and lists what uses the image."""
        status, ejects, output = self._run_step(busy_count=EJECT_ATTEMPTS)
        self.assertEqual((status, ejects), (1, EJECT_ATTEMPTS))
        self.assertIn("holder of the image", output)

    def test_failed_check_keeps_its_status(self) -> None:
        """A retried eject never hides a failed check of the app."""
        status, ejects, _output = self._run_step(busy_count=1, check_status=CHECK_FAILURE)
        self.assertEqual((status, ejects), (CHECK_FAILURE, 2))


if __name__ == "__main__":
    unittest.main()
