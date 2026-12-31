"""The rules of the cue review: move, reject, and bulk accept.

Each function returns a new cue set. The caller hands that set to the shared edit lifecycle
(D351), so one undo reverses one review action.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

from infiniteprep.domain.models import CuePoint, CueSet


@dataclass(frozen=True)
class BulkAcceptPlan:
    """Describe a bulk accept before it changes a cue."""

    result: CueSet
    accepted: tuple[CuePoint, ...]
    # The saved hot cues that lose their slot to an accepted candidate.
    replaced: tuple[CuePoint, ...]
    # The candidates that stay in review, because an earlier candidate takes the same slot.
    waiting: tuple[CuePoint, ...]


def move_cue(cues: CueSet, cue_id: str, position_seconds: float, duration_seconds: float) -> CueSet:
    """Return the set with one saved cue or candidate at a new position inside the track.

    A duration of zero means that the duration is unknown. The track then has no end limit.
    """
    if not math.isfinite(position_seconds):
        raise ValueError("A cue position must be a finite number of seconds.")
    if all(cue.id != cue_id for cue in (*cues.saved, *cues.candidates)):
        raise LookupError("The track holds no cue with this ID. Reload the cues.")
    target = max(0.0, position_seconds)
    if duration_seconds > 0:
        target = min(target, duration_seconds)

    def place(cue: CuePoint) -> CuePoint:
        return replace(cue, position_seconds=target) if cue.id == cue_id else cue

    return CueSet(tuple(map(place, cues.saved)), tuple(map(place, cues.candidates)))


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
