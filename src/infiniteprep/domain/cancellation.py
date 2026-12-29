"""The progress and cancel contract of a long operation that changes nothing."""

from __future__ import annotations

from collections.abc import Callable

# (file number, total, path) before each file.
ProgressCallback = Callable[[int, int, str], None]
CancelCheck = Callable[[], bool]


class OperationCancelledError(Exception):
    """Raised by an operation that stops at a cancel request. No result exists."""


def report_step(
    progress: ProgressCallback | None,
    should_cancel: CancelCheck | None,
    number: int,
    total: int,
    path: str,
) -> None:
    """Report the file that starts now, or raise OperationCancelledError after a cancel."""
    if should_cancel is not None and should_cancel():
        raise OperationCancelledError("The operation stopped at a cancel request.")
    if progress is not None:
        progress(number, total, path)
