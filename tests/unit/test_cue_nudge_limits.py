"""A beat move that would leave the track keeps the cue in its place."""

from __future__ import annotations

from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from infiniteprep.domain.cue_review import find_nudge_position
from infiniteprep.domain.enums import BeatGridSource, BeatGridState
from infiniteprep.domain.models import BeatGrid, BeatMarker, CuePoint, CueSet
from tests.fixtures.cue_strip import build_cue_strip
from tests.fixtures.fake_edit_feature import FILE_ID

TRACK_END = 20.0
BEATS = (1.0, 1.5, 19.0, 19.6)
EDGE_TEXT = "The cue stayed in place. The next beat is outside the track."


@pytest.mark.parametrize(
    ("position", "direction", "beats", "expected"),
    [
        (0.2, -1, (), 0.2),
        (0.0, -1, (), 0.0),
        (19.8, 1, (), 19.8),
        (20.0, 1, (), 20.0),
        (0.3, -1, BEATS, 0.3),
        (19.6, 1, BEATS, 19.6),
        (19.0, 1, (1.0, 20.5), 19.0),
        (0.5, -1, (), 0.0),
        (19.5, 1, (), 20.0),
        (0.4999, -1, (), 0.0),
    ],
)
def test_nudge_stays_inside_track(
    position: float, direction: int, beats: tuple[float, ...], expected: float
) -> None:
    """A beat outside the track moves nothing. A beat on the edge still counts."""
    found = find_nudge_position(position, direction, beats, 120.0, TRACK_END)
    assert found == pytest.approx(expected, abs=1e-9)


def test_unknown_length_allows_nudge() -> None:
    """A track of unknown length has no end that could stop a cue."""
    assert find_nudge_position(19.8, 1, (), 120.0, 0.0) == pytest.approx(20.3)


@pytest.mark.parametrize(("position", "button"), [(0.4, "earlier_button"), (19.8, "later_button")])
def test_strip_explains_kept_cue(
    qtbot: QtBot, tmp_path: Path, position: float, button: str
) -> None:
    """The strip keeps the cue, adds no undo step, and says why."""
    cues = CueSet(saved=(CuePoint(id="edge", position_seconds=position),))
    strip, _player, repository = build_cue_strip(qtbot, tmp_path, cues)
    beats = tuple(BeatMarker(at) for at in (1.0, 2.0))
    repository.upsert_beat_grid(
        BeatGrid(FILE_ID, BeatGridState.SAVED, BeatGridSource.MANUAL, beats)
    )
    strip.refresh()
    getattr(strip, button).click()
    assert strip.cues == cues
    assert not strip.undo_button.isEnabled()
    assert strip.status_label.text() == EDGE_TEXT
