"""RequestLimiter.wait: the remaining-interval sleep, the timestamp, and thread serialization."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from infiniteprep.adapters import http_json
from infiniteprep.adapters.http_json import RequestLimiter

MIN_INTERVAL_SEC = 0.5
# A fake clock far past zero. The first request then owes no wait.
START_SECONDS = 1000.0
# Time that passes between two requests, shorter than the interval.
PARTIAL_GAP_SEC = 0.2
THREAD_COUNT = 2
# Upper bound on every real wait in the threaded test.
THREAD_TIMEOUT_SEC = 10.0
# Real pause inside the first sleep. The second thread reaches the lock during it.
CONTENTION_PAUSE_SEC = 0.05


class FakeClock:
    """A monotonic clock that moves only when a caller sleeps or advances it."""

    def __init__(self, start: float) -> None:
        """Start the clock at start seconds."""
        self.now = start
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        """Return the current fake time."""
        return self.now

    def sleep(self, seconds: float) -> None:
        """Record the sleep and move the clock past it."""
        self.sleeps.append(seconds)
        self.now += seconds


def _install_clock(monkeypatch: pytest.MonkeyPatch, clock: FakeClock) -> None:
    """Route the limiter clock and sleep through clock. The limiter reads both from time."""
    monkeypatch.setattr(
        http_json, "time", SimpleNamespace(monotonic=clock.monotonic, sleep=clock.sleep)
    )


def test_wait_sleeps_remaining_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    """A request inside the interval sleeps only the part of the interval that remains."""
    clock = FakeClock(START_SECONDS)
    _install_clock(monkeypatch, clock)
    limiter = RequestLimiter(MIN_INTERVAL_SEC)

    limiter.wait()
    clock.now += PARTIAL_GAP_SEC
    limiter.wait()

    assert clock.sleeps == [pytest.approx(MIN_INTERVAL_SEC - PARTIAL_GAP_SEC)]


def test_wait_records_request_timestamp(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each wait stores the clock reading after its sleep as the last request time."""
    clock = FakeClock(START_SECONDS)
    _install_clock(monkeypatch, clock)
    limiter = RequestLimiter(MIN_INTERVAL_SEC)

    limiter.wait()
    first_timestamp = limiter._last_request_ts
    clock.now += PARTIAL_GAP_SEC
    limiter.wait()

    assert first_timestamp == START_SECONDS
    assert limiter._last_request_ts == pytest.approx(START_SECONDS + MIN_INTERVAL_SEC)


def test_wait_after_interval_skips_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    """A request after the full interval goes out without a sleep."""
    clock = FakeClock(START_SECONDS)
    _install_clock(monkeypatch, clock)
    limiter = RequestLimiter(MIN_INTERVAL_SEC)

    limiter.wait()
    clock.now += MIN_INTERVAL_SEC
    limiter.wait()

    assert clock.sleeps == []
    assert limiter._last_request_ts == START_SECONDS + MIN_INTERVAL_SEC


def test_zero_interval_reads_no_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """A limiter without an interval returns before it reads the clock."""

    def fail_clock() -> float:
        raise AssertionError("A zero interval must not read the clock.")

    monkeypatch.setattr(http_json, "time", SimpleNamespace(monotonic=fail_clock, sleep=fail_clock))
    limiter = RequestLimiter(0.0)

    limiter.wait()

    assert limiter._last_request_ts == 0.0


class ContendedClock(FakeClock):
    """A fake clock with sleeps that record overlap and hold the first sleeper briefly."""

    def __init__(self, start: float, second_started: threading.Event) -> None:
        """Start the clock and keep the event that the second thread sets."""
        super().__init__(start)
        self.second_started = second_started
        self.guard = threading.Lock()
        self.active = 0
        self.max_active = 0
        self.entries: list[float] = []

    def sleep(self, seconds: float) -> None:
        """Record the clock at entry, hold the first sleep, and count overlapping sleeps."""
        with self.guard:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            self.entries.append(self.now)
            is_first = len(self.entries) == 1
        if is_first:
            self.second_started.wait(THREAD_TIMEOUT_SEC)
            threading.Event().wait(CONTENTION_PAUSE_SEC)
        with self.guard:
            self.sleeps.append(seconds)
            self.now += seconds
            self.active -= 1


def test_concurrent_waits_are_serialized(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two threads that wait together sleep one after the other, one full interval each."""
    second_started = threading.Event()
    first_sleeping = threading.Event()
    clock = ContendedClock(0.0, second_started)
    original_sleep = clock.sleep

    def mark_first_sleep(seconds: float) -> None:
        first_sleeping.set()
        original_sleep(seconds)

    monkeypatch.setattr(
        http_json, "time", SimpleNamespace(monotonic=clock.monotonic, sleep=mark_first_sleep)
    )
    limiter = RequestLimiter(MIN_INTERVAL_SEC)

    def second_caller() -> None:
        first_sleeping.wait(THREAD_TIMEOUT_SEC)
        second_started.set()
        limiter.wait()

    threads = [threading.Thread(target=limiter.wait), threading.Thread(target=second_caller)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(THREAD_TIMEOUT_SEC)

    assert not any(thread.is_alive() for thread in threads)
    assert clock.max_active == 1
    assert clock.entries == [0.0, pytest.approx(MIN_INTERVAL_SEC)]
    assert clock.sleeps == [pytest.approx(MIN_INTERVAL_SEC)] * THREAD_COUNT
    assert limiter._last_request_ts == pytest.approx(MIN_INTERVAL_SEC * THREAD_COUNT)
