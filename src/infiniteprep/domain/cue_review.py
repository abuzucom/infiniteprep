"""The rules of the cue review: add, move, change, delete, reject, and bulk accept.

Each function returns a new cue set. The caller hands that set to the shared edit lifecycle
(D351), so one undo reverses one review action.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Final
from uuid import uuid4

from infiniteprep.domain.cue_colors import match_cue_color
from infiniteprep.domain.enums import CueKind
from infiniteprep.domain.models import CuePoint, CueSet

# The pads A to H.
HOT_CUE_SLOT_COUNT: Final[int] = 8
SECONDS_PER_MINUTE: Final[float] = 60.0
# A cue this close to a beat sits on the beat. The nudge then goes to the beat after it.
BEAT_TOLERANCE_SECONDS: Final[float] = 0.001


@dataclass(frozen=True)
class BulkAcceptPlan:
    """Describe a bulk accept before it changes a cue."""

    result: CueSet
    accepted: tuple[CuePoint, ...]
    # The saved hot cues that lose their slot to an accepted candidate.
    replaced: tuple[CuePoint, ...]
    # The candidates that stay in review, because an earlier candidate takes the same slot.
    waiting: tuple[CuePoint, ...]


def _edit_cue(cues: CueSet, cue_id: str, edit: Callable[[CuePoint], CuePoint]) -> CueSet:
    """Return the set with one edited cue. The cue stays in its list."""
    if all(cue.id != cue_id for cue in (*cues.saved, *cues.candidates)):
        raise LookupError("The track holds no cue with this ID. Reload the cues.")
    saved, candidates = (
        tuple(edit(cue) if cue.id == cue_id else cue for cue in cue_list)
        for cue_list in (cues.saved, cues.candidates)
    )
    return CueSet(saved, candidates)


def add_cue(cues: CueSet, position_seconds: float) -> CueSet:
    """Return the set with a new saved memory cue. The cue has no name and no color."""
    return CueSet((*cues.saved, CuePoint(str(uuid4()), position_seconds)), cues.candidates)


def change_cue_kind(cues: CueSet, cue_id: str, kind: CueKind) -> CueSet:
    """Return the set with one cue as a hot cue or a memory cue, in the closest color (D340).

    A new hot cue takes the first slot that no cue holds. With suggestions on the rest, it takes
    the first slot that no saved cue holds.
    """

    def convert(cue: CuePoint) -> CuePoint:
        if cue.kind is kind:
            return cue
        slot = _find_free_slot(cues) if kind is CueKind.HOT else None
        return replace(cue, kind=kind, slot=slot, color=match_cue_color(kind, cue.color))

    return _edit_cue(cues, cue_id, convert)


def _find_free_slot(cues: CueSet) -> int:
    taken = {cue.slot for cue in cues.saved}
    free = [slot for slot in range(HOT_CUE_SLOT_COUNT) if slot not in taken]
    if free:
        # An accepted suggestion replaces the saved cue in its slot.
        claimed = {cue.slot for cue in cues.candidates}
        return next((slot for slot in free if slot not in claimed), free[0])
    raise ValueError(
        f"All {HOT_CUE_SLOT_COUNT} hot cue slots hold a cue. "
        "Change a hot cue to a memory cue first."
    )


def move_cue(cues: CueSet, cue_id: str, position_seconds: float, duration_seconds: float) -> CueSet:
    """Return the set with one saved cue or candidate at a new position inside the track.

    A duration of zero means that the duration is unknown. The track then has no end limit.
    """
    if not math.isfinite(position_seconds):
        raise ValueError("A cue position must be a finite number of seconds.")
    target = max(0.0, position_seconds)
    if duration_seconds > 0:
        target = min(target, duration_seconds)
    return _edit_cue(cues, cue_id, lambda cue: replace(cue, position_seconds=target))


def find_nudge_position(
    position_seconds: float,
    direction: int,
    beats: Sequence[float],
    bpm: float | None,
    duration_seconds: float = 0.0,
) -> float | None:
    """Return the position one beat later or earlier, or None without a known tempo.

    direction is 1 or -1. beats holds the positions of the beat grid in time order. The grid
    wins over the BPM, and a cue between two beats lands on a beat. An empty grid leaves the
    BPM. A grid of one beat has no beat length.

    A beat outside the track returns the position itself, because a cue at the track edge
    would leave the beat. A duration of zero is unknown and sets no end.
    """
    if direction > 0:
        index = bisect_right(beats, position_seconds + BEAT_TOLERANCE_SECONDS)
    else:
        index = bisect_left(beats, position_seconds - BEAT_TOLERANCE_SECONDS) - 1
    if beats and 0 <= index < len(beats):
        target = beats[index]
    elif len(beats) > 1:
        length = beats[-1] - beats[-2] if direction > 0 else beats[1] - beats[0]
        target = position_seconds + direction * length
    elif bpm is not None and math.isfinite(bpm) and bpm > 0:
        target = position_seconds + direction * SECONDS_PER_MINUTE / bpm
    else:
        return None
    end = duration_seconds if duration_seconds > 0 else math.inf
    if not -BEAT_TOLERANCE_SECONDS <= target <= end + BEAT_TOLERANCE_SECONDS:
        return position_seconds
    return min(max(0.0, target), end)


def delete_cue(cues: CueSet, cue_id: str) -> CueSet:
    """Return the set without one saved cue. A candidate leaves through a reject."""
    kept = tuple(cue for cue in cues.saved if cue.id != cue_id)
    if len(kept) == len(cues.saved):
        raise LookupError("The track holds no saved cue with this ID. Reload the cues.")
    return CueSet(kept, cues.candidates)


def reject_candidate(cues: CueSet, cue_id: str) -> CueSet:
    """Return the set without one candidate. A saved cue never leaves through a reject."""
    waiting = tuple(cue for cue in cues.candidates if cue.id != cue_id)
    if len(waiting) == len(cues.candidates):
        raise LookupError("The track holds no candidate cue with this ID. Reload the cues.")
    return CueSet(cues.saved, waiting)


def plan_bulk_accept(cues: CueSet) -> BulkAcceptPlan:
    """Return what an accept of every candidate would do.

    The earliest candidate takes a contested slot. A later one stays in review, because an
    accept of both would drop the first one without a trace.
    """
    result = cues
    accepted: list[CuePoint] = []
    waiting: list[CuePoint] = []
    taken_slots: set[int] = set()
    # CueSet keeps the candidates in time order.
    for candidate in cues.candidates:
        if candidate.slot is not None and candidate.slot in taken_slots:
            waiting.append(candidate)
            continue
        if candidate.slot is not None:
            taken_slots.add(candidate.slot)
        accepted.append(candidate)
        result = result.accept_candidate(candidate.id)
    replaced = tuple(cue for cue in cues.saved if cue.slot is not None and cue.slot in taken_slots)
    return BulkAcceptPlan(result, tuple(accepted), replaced, tuple(waiting))
