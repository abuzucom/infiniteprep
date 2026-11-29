"""Check that a hung test prints thread stacks before the CI job limit."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT_PATH = REPOSITORY_ROOT / "pyproject.toml"
CI_WORKFLOW_PATH = REPOSITORY_ROOT / ".github" / "workflows" / "ci.yml"
SECONDS_PER_MINUTE = 60
TEST_MATRIX_JOB_PATTERN = re.compile(r"^  test-matrix:\s*$", re.MULTILINE)
JOB_HEADER_PATTERN = re.compile(r"^  [A-Za-z0-9_-]+:\s*$", re.MULTILINE)
JOB_TIMEOUT_PATTERN = re.compile(r"^    timeout-minutes:\s*(\d+)\s*$", re.MULTILINE)


def read_faulthandler_timeout() -> object:
    """Return the configured pytest faulthandler timeout or None."""
    with PYPROJECT_PATH.open("rb") as pyproject_file:
        pyproject = tomllib.load(pyproject_file)
    return pyproject["tool"]["pytest"]["ini_options"].get("faulthandler_timeout")


def read_test_matrix_timeout_sec() -> int:
    """Return the test-matrix job limit from the CI workflow in seconds."""
    workflow_text = CI_WORKFLOW_PATH.read_text(encoding="utf-8")
    job_match = TEST_MATRIX_JOB_PATTERN.search(workflow_text)
    assert job_match is not None, "ci.yml defines no test-matrix job"
    # The block ends at the next job header. A later job's timeout must not stand in.
    next_job_match = JOB_HEADER_PATTERN.search(workflow_text, job_match.end())
    block_end = len(workflow_text) if next_job_match is None else next_job_match.start()
    timeout_match = JOB_TIMEOUT_PATTERN.search(workflow_text, job_match.end(), block_end)
    assert timeout_match is not None, "test-matrix job sets no timeout-minutes"
    return int(timeout_match.group(1)) * SECONDS_PER_MINUTE


def test_faulthandler_timeout_is_configured() -> None:
    """A hung test dumps every thread stack after a fixed delay."""
    timeout_sec = read_faulthandler_timeout()

    assert isinstance(timeout_sec, int)
    assert timeout_sec > 0


def test_faulthandler_timeout_precedes_job_limit() -> None:
    """The stack dump reaches the log before the runner cancels the job."""
    timeout_sec = read_faulthandler_timeout()

    assert isinstance(timeout_sec, int)
    assert timeout_sec < read_test_matrix_timeout_sec()
