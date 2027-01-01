"""A beat position that the library cannot hold fails with ValueError."""

from __future__ import annotations

import math
import sys

import pytest

from infiniteprep.domain.models import BeatMarker

# A float ends near 1.8e308. Python whole numbers have no end.
TOO_LARGE_POSITION = 10**400


@pytest.mark.parametrize(
    "position", [TOO_LARGE_POSITION, -TOO_LARGE_POSITION], ids=["past-end", "past-start"]
)
def test_marker_rejects_huge_position(position: int) -> None:
    """A whole number past the float range fails like every other unusable position."""
    with pytest.raises(ValueError, match="beat position"):
        BeatMarker(position)


@pytest.mark.parametrize("position", [math.nan, math.inf, -math.inf, -0.5])
def test_marker_rejects_unusable_position(position: float) -> None:
    """A position that is not a number, has no end, or is negative still fails."""
    with pytest.raises(ValueError, match="beat position"):
        BeatMarker(position)


@pytest.mark.parametrize("position", [0, 0.0, 12.5, sys.float_info.max])
def test_marker_keeps_valid_position(position: float) -> None:
    """Every position from zero to the largest float stays as given."""
    assert BeatMarker(position).position_seconds == position
