"""Playback never freezes when it stops around a waveform seek.

The UI thread and the audio thread of Qt could wait for each other. The probe runs in
processes of its own, so a freeze ends this test and not the whole test run.
"""

from __future__ import annotations

import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
PROBE_MODULE = "tests.fixtures.playback_freeze_probe"
# Without the fix, one Linux run finished 8, 395, 37, and 53 cycles. A debugger confirmed
# the freeze after 8 cycles. The freeze depends on timing, so a pass is no proof.
WORKER_COUNT = 4
PROBE_SECONDS = 30
# The app and the track load before the first cycle. A slow computer needs more time for that.
START_SECONDS = 90
# A started worker without a new heartbeat for this long is frozen.
FREEZE_SECONDS = 45
EXIT_GRACE_SECONDS = 90
POLL_SECONDS = 0.5


@dataclass
class ProbeWorker:
    """One probe process with its last heartbeat."""

    process: subprocess.Popen[bytes]
    work_dir: Path
    cycles: int = 0
    last_change: float = 0.0
    started: bool = False

    def update_heartbeat(self) -> None:
        """Read the finished cycle count and note the time of a change."""
        heartbeat = self.work_dir / "heartbeat.txt"
        if not heartbeat.exists():
            return
        if not self.started:
            # The probe creates the empty file right before its first cycle.
            self.started = True
            self.last_change = time.monotonic()
        cycles = len(heartbeat.read_text(encoding="utf-8").splitlines())
        if cycles != self.cycles:
            self.cycles = cycles
            self.last_change = time.monotonic()

    def is_frozen(self) -> bool:
        """Return True when the running process stopped making progress."""
        idle = time.monotonic() - self.last_change
        limit = FREEZE_SECONDS if self.started else START_SECONDS
        return self.process.poll() is None and idle > limit

    def read_output(self) -> str:
        """Return the output of the process with the stacks of a frozen cycle."""
        return (self.work_dir / "output.txt").read_text(encoding="utf-8", errors="replace")


def start_worker(work_dir: Path) -> ProbeWorker:
    """Start one probe under coverage, because its overhead makes the freeze more likely."""
    work_dir.mkdir()
    command = [
        sys.executable,
        "-m",
        "coverage",
        "run",
        f"--data-file={work_dir / 'coverage.data'}",
        "-m",
        PROBE_MODULE,
        str(work_dir),
        str(PROBE_SECONDS),
    ]
    with (work_dir / "output.txt").open("wb") as output:
        process = subprocess.Popen(
            command, cwd=REPOSITORY_ROOT, stdout=output, stderr=subprocess.STDOUT
        )
    return ProbeWorker(process, work_dir, last_change=time.monotonic())


def watch_workers(workers: list[ProbeWorker]) -> ProbeWorker | None:
    """Return the first frozen worker, or None when every worker ends."""
    deadline = time.monotonic() + START_SECONDS + PROBE_SECONDS + EXIT_GRACE_SECONDS
    while time.monotonic() < deadline:
        for worker in workers:
            worker.update_heartbeat()
            if worker.is_frozen():
                return worker
        if all(worker.process.poll() is not None for worker in workers):
            return None
        time.sleep(POLL_SECONDS)
    raise TimeoutError("The probe processes did not end in time.")


def test_seek_and_stop_never_freeze(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Many waveform seeks and stops end without a frozen process."""
    workers: list[ProbeWorker] = []
    try:
        workers.extend(start_worker(tmp_path / f"worker-{index}") for index in range(WORKER_COUNT))
        frozen = watch_workers(workers)
    finally:
        for worker in workers:
            worker.process.kill()
            worker.process.wait()

    cycles = [worker.cycles for worker in workers]
    with capsys.disabled():
        print(f"\nFinished cycles per worker: {cycles}")
    assert frozen is None, f"Frozen after {frozen.cycles} cycles.\n{frozen.read_output()}"
    outputs = "\n".join(worker.read_output() for worker in workers)
    assert [worker.process.returncode for worker in workers] == [0] * WORKER_COUNT, outputs
    assert min(cycles) > 0, outputs
