"""Store the cues and the beat grid that a source library holds for a track (D333).

Imported data never replaces the DJ's own work. A track without cues takes the imported
cues. A track with cues keeps them, and the imported cues wait as candidates. An unsaved cue
draft takes the imported cues as candidates too. An imported grid replaces only the estimated
stand-in.
"""

from __future__ import annotations

import logging
import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import Final

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import BeatGridSource, BeatGridState, CueSource
from infiniteprep.domain.models import BeatGrid, BeatMarker, CuePoint, CueSet
from infiniteprep.services.cue_edits import CueFeature, decode_cues, encode_cues
from infiniteprep.services.edit_lifecycle import EditLifecycle, Payload
from infiniteprep.services.library_import.merge import FieldConflict
from infiniteprep.services.library_import.models import TempoMarker

logger = logging.getLogger(__name__)

CUES_FIELD: Final[str] = "cues"
GRID_FIELD: Final[str] = "beat_grid"
SECONDS_PER_MINUTE: Final[float] = 60.0
# Ten hours at 200 BPM hold 120,000 beats.
MAX_GRID_BEATS: Final[int] = 200_000
# Float noise must not add a beat at the end of a section.
SPAN_DECIMALS: Final[int] = 6
# A source library rounds a position to milliseconds.
POSITION_TOLERANCE_SECONDS: Final[float] = 0.0015


@dataclass(frozen=True)
class TrackPerformanceData:
    """Hold the imported cues and the tempo markers of one library track.

    The markers stay short until the commit. A large library holds millions of single beats,
    so no more than one expanded grid exists at a time.
    """

    file_id: str
    cues: tuple[CuePoint, ...] = ()
    tempo_markers: tuple[TempoMarker, ...] = ()
    duration: float | None = None

    def build_grid(self) -> BeatGrid | None:
        """Return the imported grid with its single beats, or None when none can be built."""
        return expand_tempo_markers(self.file_id, self.tempo_markers, self.duration)


def expand_tempo_markers(
    file_id: str, markers: Sequence[TempoMarker], duration: float | None
) -> BeatGrid | None:
    """Return the grid with one entry per beat, or None without a usable beat.

    Each marker rules until the next one starts. The last one rules until the track ends. A
    beat closer than half a beat to the next marker gives way to that marker.
    """
    if not markers or duration is None:
        return None
    ordered = sorted(markers, key=lambda marker: marker.start_seconds)
    beats: list[BeatMarker] = []
    for marker, following in pairwise([*ordered, None]):
        step = SECONDS_PER_MINUTE / marker.bpm
        end = duration if following is None else min(following.start_seconds - step / 2, duration)
        # The marker itself is a beat, also when the next marker sits closer than half a beat.
        is_first_kept = marker.start_seconds < duration and (
            following is None or marker.start_seconds < following.start_seconds
        )
        # Rounding first keeps a beat that lands on the end out.
        span = round((end - marker.start_seconds) / step, SPAN_DECIMALS)
        count = max(math.ceil(min(span, MAX_GRID_BEATS + 1)), int(is_first_kept))
        if len(beats) + count > MAX_GRID_BEATS:
            return None
        beats.extend(
            BeatMarker(
                marker.start_seconds + index * step,
                (marker.beat_in_bar - 1 + index) % marker.beats_per_bar == 0,
            )
            for index in range(count)
        )
    if not beats:
        return None
    meters = {marker.beats_per_bar for marker in ordered}
    return BeatGrid(
        file_id=file_id,
        state=BeatGridState.SAVED,
        source=BeatGridSource.IMPORTED,
        beats=tuple(beats),
        beats_per_bar=ordered[0].beats_per_bar,
        # A grid holds one meter. A change of meter or a missing downbeat needs a check.
        unsure=len(meters) > 1 or not any(beat.is_downbeat for beat in beats),
    )


def find_data_conflicts(
    repository: Repository, data: TrackPerformanceData, grid: BeatGrid | None
) -> list[FieldConflict]:
    """Return a conflict for the cues and the grid that the track keeps over the import."""
    conflicts: list[FieldConflict] = []
    current = repository.get_cues(data.file_id)
    if current.saved and _new_cues(current, data.cues):
        conflicts.append(
            FieldConflict(CUES_FIELD, _count(current.saved, "cue"), _count(data.cues, "cue"))
        )
    own = repository.get_beat_grid(data.file_id)
    if own is not None and grid is not None and _keeps_own_grid(own, grid):
        conflicts.append(FieldConflict(GRID_FIELD, _describe_grid(own), _describe_grid(grid)))
    return conflicts


def store_track_data(repository: Repository, data: TrackPerformanceData) -> None:
    """Write the cues and the grid inside the open batch of the import.

    The current rows are read again here, so an edit made during the review survives.
    """
    current = repository.get_cues(data.file_id)
    added = _new_cues(current, data.cues)
    if added and current.saved:
        repository.replace_cues(data.file_id, CueSet(current.saved, (*current.candidates, *added)))
    elif added:
        repository.replace_cues(data.file_id, CueSet(added, current.candidates))
    _add_to_draft(repository, data)
    own = repository.get_beat_grid(data.file_id)
    if own is not None and own.source is not BeatGridSource.ESTIMATED:
        return
    grid = data.build_grid()
    if grid is not None:
        repository.upsert_beat_grid(grid)


def _add_to_draft(repository: Repository, data: TrackPerformanceData) -> None:
    """Add the imported cues to an unsaved cue draft as candidates.

    A save of the draft replaces every stored cue. Without this step it would drop the import.
    """
    if not data.cues:
        return

    def add_candidates(payload: Payload | None) -> Payload | None:
        draft = decode_cues(payload)
        added = _new_cues(draft, data.cues)
        return encode_cues(draft.with_candidates((*draft.candidates, *added)))

    try:
        EditLifecycle(repository, CueFeature(repository)).change_draft(data.file_id, add_candidates)
    except (LookupError, ValueError):
        # One unreadable draft must not stop the import of a whole library. The stored cues
        # hold the import, and a discard of the draft shows them.
        logger.warning("An unsaved cue draft is unreadable. It stays as it is.", exc_info=True)


def _new_cues(current: CueSet, imported: Sequence[CuePoint]) -> tuple[CuePoint, ...]:
    """Return the imported cues that the track lacks, each with an ID of its own."""
    known = (*current.saved, *current.candidates)
    return tuple(
        replace(cue, id=str(uuid.uuid4()), source=CueSource.IMPORTED)
        for cue in imported
        if not any(_is_same_cue(cue, other) for other in known)
    )


def _is_same_cue(first: CuePoint, second: CuePoint) -> bool:
    """Return True when two cues differ only in their ID, source, or rounding."""
    return (first.kind, first.slot, first.name, first.color) == (
        second.kind,
        second.slot,
        second.name,
        second.color,
    ) and _is_same_position(first.position_seconds, second.position_seconds)


def _is_same_position(first: float, second: float) -> bool:
    return abs(first - second) <= POSITION_TOLERANCE_SECONDS


def _keeps_own_grid(own: BeatGrid, imported: BeatGrid) -> bool:
    """Return True when the track keeps a grid that differs from the imported one."""
    if own.source is BeatGridSource.ESTIMATED:
        return False
    return len(own.beats) != len(imported.beats) or any(
        mine.is_downbeat != other.is_downbeat
        or not _is_same_position(mine.position_seconds, other.position_seconds)
        for mine, other in zip(own.beats, imported.beats, strict=True)
    )


def _describe_grid(grid: BeatGrid) -> str:
    """Return the beat count and the first beat, so two grids of one length differ."""
    return f"{_count(grid.beats, 'beat')} from {grid.beats[0].position_seconds:.3f} s"


def _count(items: Sequence[object], noun: str) -> str:
    """Return the number of items with the noun that fits it."""
    return f"{len(items)} {noun if len(items) == 1 else noun + 's'}"
