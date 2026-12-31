"""A fake export destination that supports few fields, for the export package tests."""

from __future__ import annotations

import errno
from collections.abc import Iterator, Sequence

from infiniteprep.domain.cue_colors import HotCueColor
from infiniteprep.domain.enums import CueKind
from infiniteprep.domain.export_mappings import ExporterKey, ValueMapping
from infiniteprep.services.export.adapter import (
    ApprovedTrack,
    TrackOutcome,
    TrackResult,
    TrackReview,
)
from infiniteprep.services.export.preparation import (
    GRID_FIELD,
    Omission,
    OmissionReason,
    PreparedTrack,
    describe_cue,
    describe_grid,
)

FAKE_KEY = ExporterKey("fake-exporter", "1.0", "fake-profile")
FAKE_NAME = "Fake DJ"
COLOR_FIELD = "hot_cue_color"
CUE_FIELD = "memory_cue"
NEAREST_COLOR = "Red"


def map_color(color: HotCueColor) -> ValueMapping:
    """Return the nearest fake color of a hot cue shade."""
    return ValueMapping(COLOR_FIELD, f"Color {color.rekordbox_id}", NEAREST_COLOR)


class FakeExportAdapter:
    """Write tracks to a list. The destination holds hot cues in one color and no memory cue."""

    key = FAKE_KEY
    display_name = FAKE_NAME

    def __init__(
        self,
        *,
        key: ExporterKey = FAKE_KEY,
        fail_after: int | None = None,
        holds_grids: bool = True,
    ) -> None:
        """Set the number of tracks that succeed before the destination fails."""
        self.key = key
        self.written: list[ApprovedTrack] = []
        self.results: dict[str, TrackResult] = {}
        self._fail_after = fail_after
        self._holds_grids = holds_grids

    def review_track(self, track: PreparedTrack) -> TrackReview:
        """Report memory cues as unsupported and each hot cue color as approximate."""
        omissions = [
            Omission(CUE_FIELD, OmissionReason.UNSUPPORTED, describe_cue(cue))
            for cue in track.cues
            if cue.kind is CueKind.MEMORY
        ]
        if track.grid is not None and not self._holds_grids:
            text = describe_grid(track.grid)
            omissions.append(Omission(GRID_FIELD, OmissionReason.UNSUPPORTED, text))
        return TrackReview(
            omissions=tuple(omissions),
            approximations=tuple(
                map_color(cue.color) for cue in track.cues if isinstance(cue.color, HotCueColor)
            ),
        )

    def write(self, tracks: Sequence[ApprovedTrack]) -> Iterator[TrackOutcome]:
        """Keep each track and report the result that the test set for it."""
        for number, approved in enumerate(tracks):
            if number == self._fail_after:
                raise OSError(errno.ENOSPC, "The fake drive is full.")
            self.written.append(approved)
            result = self.results.get(approved.track.file_id, TrackResult.EXPORTED)
            yield TrackOutcome(
                approved.track.file_id, result, audio_exported=result is TrackResult.EXPORTED
            )
