"""The freeze probe tells a slow start from a frozen playback."""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.unit.test_playback_freeze import FREEZE_SECONDS, ProbeWorker

SLEEP_COMMAND = [sys.executable, "-c", "import time; time.sleep(60)"]
IDLE_SECONDS = FREEZE_SECONDS + 5


@pytest.fixture
def idle_worker(tmp_path: Path) -> Iterator[ProbeWorker]:
    """Return a running process that made no progress for longer than the freeze limit."""
    process = subprocess.Popen(SLEEP_COMMAND)
    yield ProbeWorker(process, tmp_path, last_change=time.monotonic() - IDLE_SECONDS)
    process.kill()
    process.wait()


def test_slow_start_is_not_frozen(idle_worker: ProbeWorker) -> None:
    """A probe that still loads the app gets more time than a playback cycle."""
    idle_worker.update_heartbeat()

    assert not idle_worker.is_frozen()


def test_first_cycle_gets_full_limit(idle_worker: ProbeWorker) -> None:
    """The freeze clock starts when the probe enters its first cycle."""
    (idle_worker.work_dir / "heartbeat.txt").touch()
    idle_worker.update_heartbeat()

    assert not idle_worker.is_frozen()


def test_stalled_first_cycle_is_frozen(idle_worker: ProbeWorker) -> None:
    """A first cycle without an end counts as frozen after the freeze limit."""
    (idle_worker.work_dir / "heartbeat.txt").touch()
    idle_worker.update_heartbeat()
    idle_worker.last_change -= IDLE_SECONDS
    idle_worker.update_heartbeat()

    assert idle_worker.is_frozen()


def test_stalled_later_cycle_is_frozen(idle_worker: ProbeWorker) -> None:
    """A probe that stops after some cycles counts as frozen after the freeze limit."""
    (idle_worker.work_dir / "heartbeat.txt").write_text("1\n2\n", encoding="utf-8")
    idle_worker.update_heartbeat()
    idle_worker.last_change -= IDLE_SECONDS
    idle_worker.update_heartbeat()

    assert idle_worker.cycles == 2
    assert idle_worker.is_frozen()
