"""Turn a beat grid into the TEMPO entries of a rekordbox XML track (EXPORT-2).

A TEMPO entry holds a start, a tempo, a meter, and a beat number. It applies until the next
entry. rekordbox shows a tempo with two decimals, so one entry drifts on a long track. A new
entry starts wherever a beat would sit more than BEAT_TOLERANCE_SECONDS off.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from infiniteprep.domain.models import BeatGrid

SECONDS_PER_MINUTE: Final[int] = 60
# A start has three decimals and a tempo has two, as in the files that rekordbox writes.
POSITION_DECIMALS: Final[int] = 3
TEMPO_DECIMALS: Final[int] = 2
BEAT_TOLERANCE_SECONDS: Final[float] = 0.001


@dataclass(frozen=True)
class TempoEntry:
    """One stretch of a grid with a steady tempo."""

    start_seconds: float
    bpm: float
    beats_per_bar: int
    # The place of the first beat in its bar, counted from 1.
    beat_number: int


def build_tempo_entries(grid: BeatGrid, single_beat_bpm: float | None) -> tuple[TempoEntry, ...]:
    """Return the entries that place every beat of the grid.

    A grid of one beat holds no tempo, so it takes single_beat_bpm. Without that value the
    result is empty. A grid without a downbeat counts its first beat as beat one.
    """
    positions = [beat.position_seconds for beat in grid.beats]
    numbers, restarts = _number_beats(grid)
    if len(positions) == 1:
        if single_beat_bpm is None:
            return ()
        return (TempoEntry(positions[0], single_beat_bpm, grid.beats_per_bar, numbers[0]),)
    entries: list[TempoEntry] = []
    stops = [*restarts, len(positions) - 1]
    start = 0
    for stop in stops:
        while start < stop:
            bpm, end = _fit_section(positions, start, stop)
            if bpm <= 0:
                return ()
            entries.append(TempoEntry(positions[start], bpm, grid.beats_per_bar, numbers[start]))
            start = end
    if start in restarts:
        # The last beat opens a bar early. It keeps the tempo of the beat before it.
        last = TempoEntry(positions[start], entries[-1].bpm, grid.beats_per_bar, numbers[start])
        entries.append(last)
    return tuple(entries)


def _number_beats(grid: BeatGrid) -> tuple[list[int], list[int]]:
    """Return the place of each beat in its bar, and each beat where the count restarts."""
    meter = grid.beats_per_bar
    first = next((index for index, beat in enumerate(grid.beats) if beat.is_downbeat), 0)
    number = -first % meter
    numbers: list[int] = []
    restarts: list[int] = []
    for index, beat in enumerate(grid.beats):
        if beat.is_downbeat and number != 0:
            restarts.append(index)
            number = 0
        numbers.append(number + 1)
        number = (number + 1) % meter
    return numbers, restarts


def _fit_section(positions: list[float], start: int, stop: int) -> tuple[float, int]:
    """Return the tempo from one beat on, and the last beat that the tempo still places.

    Each further beat narrows the range of tempos that keep all beats within the tolerance.
    """
    origin = round(positions[start], POSITION_DECIMALS)
    low, high = 0.0, float("inf")
    interval = positions[start + 1] - positions[start]
    fitted = round(SECONDS_PER_MINUTE / interval, TEMPO_DECIMALS)
    end = start + 1
    for index in range(start + 1, stop + 1):
        minutes = (index - start) * SECONDS_PER_MINUTE
        elapsed = positions[index] - origin
        low = max(low, minutes / (elapsed + BEAT_TOLERANCE_SECONDS))
        if elapsed > BEAT_TOLERANCE_SECONDS:
            high = min(high, minutes / (elapsed - BEAT_TOLERANCE_SECONDS))
        middle = low if high == float("inf") else (low + high) / 2
        candidate = round(middle, TEMPO_DECIMALS)
        if not low <= candidate <= high:
            break
        fitted, end = candidate, index
    return fitted, end
