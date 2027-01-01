"""A cue that becomes a hot cue leaves the pads of suggested cues free."""

from __future__ import annotations

import pytest

from infiniteprep.domain.cue_review import HOT_CUE_SLOT_COUNT, change_cue_kind, plan_bulk_accept
from infiniteprep.domain.enums import CueKind
from infiniteprep.domain.models import CuePoint, CueSet

MEMORY = CuePoint(id="memory", position_seconds=8)


def suggest_hot(slot: int) -> CuePoint:
    """Return a suggested cue that claims one pad."""
    return CuePoint(id=f"new-{slot}", position_seconds=20 + slot, kind=CueKind.HOT, slot=slot)


@pytest.mark.parametrize(("claimed", "expected"), [((0,), 1), ((0, 1), 2), ((1,), 0)])
def test_new_pad_avoids_suggestions(claimed: tuple[int, ...], expected: int) -> None:
    """The new hot cue survives an accept of every suggestion."""
    cues = CueSet((MEMORY,), tuple(suggest_hot(slot) for slot in claimed))
    changed = change_cue_kind(cues, MEMORY.id, CueKind.HOT)
    assert changed.saved[0].slot == expected
    assert plan_bulk_accept(changed).replaced == ()


def test_claimed_pads_are_last_choice() -> None:
    """With every pad claimed, the cue still takes the first pad without a saved cue."""
    cues = CueSet((MEMORY,), tuple(suggest_hot(slot) for slot in range(HOT_CUE_SLOT_COUNT)))
    assert change_cue_kind(cues, MEMORY.id, CueKind.HOT).saved[0].slot == 0


def test_suggestion_avoids_other_pads() -> None:
    """A suggested memory cue takes a pad that no other cue claims."""
    cues = CueSet((), (MEMORY, suggest_hot(0)))
    changed = change_cue_kind(cues, MEMORY.id, CueKind.HOT)
    assert next(cue.slot for cue in changed.candidates if cue.id == MEMORY.id) == 1
