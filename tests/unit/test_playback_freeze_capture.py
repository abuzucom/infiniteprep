"""Capture the native thread stacks when playback freezes around a waveform seek.

The freeze needs both the UI thread and the audio thread of Qt. A Python stack shows no
frame of the audio thread, so a debugger reads the native stacks. The probe runs in
processes of its own, so a freeze ends this test and not the whole job.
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
WORKER_COUNT = 4
PROBE_SECONDS = 480
# A cycle takes about a second. A worker without a new heartbeat for this long is frozen.
FREEZE_SECONDS = 45
EXIT_GRACE_SECONDS = 60
POLL_SECONDS = 1.0
DEBUGGER_TIMEOUT_SECONDS = 180


@dataclass
class ProbeWorker:
    """One probe process with its last heartbeat."""

    process: subprocess.Popen[bytes]
    work_dir: Path
    cycles: int = 0
    last_change: float = 0.0

    def update_heartbeat(self) -> None:
        """Read the finished cycle count and note the time of a change."""
        heartbeat = self.work_dir / "heartbeat.txt"
        if not heartbeat.exists():
            return
        cycles = len(heartbeat.read_text(encoding="utf-8").splitlines())
        if cycles != self.cycles:
            self.cycles = cycles
            self.last_change = time.monotonic()

    def is_frozen(self) -> bool:
        """Return True when the running process stopped making progress."""
        idle = time.monotonic() - self.last_change
        return self.process.poll() is None and idle > FREEZE_SECONDS


def start_worker(work_dir: Path) -> ProbeWorker:
    """Start one probe under coverage, because every known freeze ran under coverage."""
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


def read_native_stacks(process_id: int) -> str:
    """Return the native stack of every thread of the process."""
    command = ["sudo", "-n", "gdb", "-p", str(process_id), "-batch"]
    command += ["-ex", "set pagination off", "-ex", "thread apply all backtrace"]
    result = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=DEBUGGER_TIMEOUT_SECONDS,
        check=False,
    )
    return result.stdout.decode("utf-8", errors="replace")


def watch_workers(workers: list[ProbeWorker]) -> ProbeWorker | None:
    """Return the first frozen worker, or None when every worker ends."""
    deadline = time.monotonic() + PROBE_SECONDS + EXIT_GRACE_SECONDS
    while time.monotonic() < deadline:
        for worker in workers:
            worker.update_heartbeat()
            if worker.is_frozen():
                return worker
        if all(worker.process.poll() is not None for worker in workers):
            return None
        time.sleep(POLL_SECONDS)
    raise TimeoutError("The probe processes did not end in time.")


@pytest.mark.skipif(sys.platform != "linux", reason="The freeze occurs on Linux only.")
def test_seek_and_stop_never_freeze(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Many waveform seeks and stops end without a frozen process."""
    workers: list[ProbeWorker] = []
    try:
        workers.extend(start_worker(tmp_path / f"worker-{index}") for index in range(WORKER_COUNT))
        frozen = watch_workers(workers)
        stacks = read_native_stacks(frozen.process.pid) if frozen is not None else ""
    finally:
        for worker in workers:
            worker.process.kill()
            worker.process.wait()

    outputs = [(worker.work_dir / "output.txt").read_text(errors="replace") for worker in workers]
    with capsys.disabled():
        print(f"\nFinished cycles per worker: {[worker.cycles for worker in workers]}")
    assert frozen is None, f"Frozen after {frozen.cycles} cycles.\n{stacks}"
    assert [worker.process.returncode for worker in workers] == [0] * WORKER_COUNT, outputs
