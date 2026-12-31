"""A cue moves by one beat, and a delete removes one saved cue."""

from __future__ import annotations

import pytest

from infiniteprep.domain.cue_review import delete_cue, find_nudge_position
from infiniteprep.domain.enums import CueKind
from infiniteprep.domain.models import CuePoint, CueSet

SAVED = CuePoint(id="saved", position_seconds=8)
OTHER = CuePoint(id="other", position_seconds=9, kind=CueKind.HOT, slot=0)
CANDIDATE = CuePoint(id="candidate", position_seconds=10)
CUES = CueSet((SAVED, OTHER), (CANDIDATE,))
# The gaps grow, so a constant tempo gives other positions.
BEATS = (1.0, 1.5, 2.1, 2.8)


@pytest.mark.parametrize(("direction", "expected"), [(1, 10.5), (-1, 9.5)])
def test_nudge_uses_tempo(direction: int, expected: float) -> None:
    """Without a grid, one beat at 120 BPM lasts half a second."""
    assert find_nudge_position(10.0, direction, (), 120.0) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("position", "direction", "expected"),
    [(1.5, 1, 2.1), (1.5, -1, 1.0), (1.7, 1, 2.1), (1.7, -1, 1.5), (1.50001, -1, 1.0)],
)
def test_nudge_follows_grid(position: float, direction: int, expected: float) -> None:
    """With a grid, the cue lands on the next or the earlier beat. A grid beats the BPM."""
    assert find_nudge_position(position, direction, BEATS, 60.0) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("position", "direction", "expected"), [(2.8, 1, 3.5), (1.0, -1, 0.5), (0.2, -1, 0.2)]
)
def test_nudge_continues_past_grid(position: float, direction: int, expected: float) -> None:
    """Outside the grid, the closest beat length continues.

    A beat before the track start moves nothing.
    """
    assert find_nudge_position(position, direction, BEATS, None) == pytest.approx(expected)


@pytest.mark.parametrize("bpm", [None, 0.0, -120.0, float("nan"), float("inf")])
def test_nudge_needs_tempo(bpm: float | None) -> None:
    """Without a grid and without a usable BPM, no nudge exists."""
    assert find_nudge_position(10.0, 1, (), bpm) is None


def test_delete_removes_saved_cue() -> None:
    """A delete leaves every other saved cue and every candidate."""
    assert delete_cue(CUES, "saved") == CueSet((OTHER,), (CANDIDATE,))


@pytest.mark.parametrize("cue_id", ["candidate", "gone"])
def test_delete_needs_saved_cue(cue_id: str) -> None:
    """A candidate leaves through a reject. A stale ID raises an error."""
    with pytest.raises(LookupError, match="Reload the cues"):
        delete_cue(CUES, cue_id)
