"""The cue review moves, rejects, and accepts cues without a change to any other cue."""

from __future__ import annotations

import pytest

from infiniteprep.domain.cue_colors import CueColor, HotCueColor
from infiniteprep.domain.cue_review import move_cue, plan_bulk_accept, reject_candidate
from infiniteprep.domain.enums import CueKind, CueSource
from infiniteprep.domain.models import CuePoint, CueSet

DURATION = 200.0
INTRO = CuePoint(id="intro", position_seconds=8, name="Intro", color=CueColor.GREEN)
SAVED_HOT = CuePoint(id="saved-a", position_seconds=30, kind=CueKind.HOT, slot=0)
EARLY = CuePoint(
    id="early",
    position_seconds=31,
    kind=CueKind.HOT,
    slot=0,
    color=HotCueColor(42),
    source=CueSource.ANALYZED,
)
LATE = CuePoint(id="late", position_seconds=90, kind=CueKind.HOT, slot=0)
FREE_SLOT = CuePoint(id="free", position_seconds=60, kind=CueKind.HOT, slot=1)
MEMORY = CuePoint(id="memory", position_seconds=120)
CUES = CueSet(saved=(INTRO, SAVED_HOT), candidates=(EARLY, LATE, FREE_SLOT, MEMORY))


def find_cue(cues: CueSet, cue_id: str) -> CuePoint:
    """Return one cue of either list."""
    return next(cue for cue in (*cues.saved, *cues.candidates) if cue.id == cue_id)


@pytest.mark.parametrize("cue_id", ["intro", "early"])
def test_move_changes_position_only(cue_id: str) -> None:
    """A saved cue and a candidate both move. Each other value and cue stays."""
    moved = move_cue(CUES, cue_id, 45.5, DURATION)

    before = find_cue(CUES, cue_id)
    after = find_cue(moved, cue_id)
    assert after.position_seconds == 45.5
    assert (after.kind, after.slot, after.name, after.color, after.source) == (
        before.kind,
        before.slot,
        before.name,
        before.color,
        before.source,
    )
    assert {cue.id for cue in moved.saved} == {cue.id for cue in CUES.saved}
    for cue in (*CUES.saved, *CUES.candidates):
        if cue.id != cue_id:
            assert find_cue(moved, cue.id) == cue


@pytest.mark.parametrize(
    ("position", "duration", "expected"),
    [(-3.0, DURATION, 0.0), (250.0, DURATION, DURATION), (250.0, 0.0, 250.0)],
)
def test_move_stays_inside_track(position: float, duration: float, expected: float) -> None:
    """A cue stops at both ends of the track. An unknown duration of zero sets no end."""
    moved = move_cue(CUES, "intro", position, duration)
    assert find_cue(moved, "intro").position_seconds == expected


@pytest.mark.parametrize("position", [float("nan"), float("inf"), float("-inf")])
def test_move_rejects_unreal_position(position: float) -> None:
    """A position that is not a finite number never moves a cue."""
    with pytest.raises(ValueError, match="finite"):
        move_cue(CUES, "intro", position, DURATION)


def test_move_names_missing_cue() -> None:
    """A stale ID raises an error in place of a silent no-op."""
    with pytest.raises(LookupError, match="Reload the cues"):
        move_cue(CUES, "gone", 1.0, DURATION)


def test_reject_removes_one_candidate() -> None:
    """A reject leaves every saved cue and every other candidate."""
    rejected = reject_candidate(CUES, "early")
    assert rejected.saved == CUES.saved
    assert rejected.candidates == (FREE_SLOT, LATE, MEMORY)


@pytest.mark.parametrize("cue_id", ["intro", "gone"])
def test_reject_needs_a_candidate(cue_id: str) -> None:
    """A reject never removes a saved cue."""
    with pytest.raises(LookupError, match="Reload the cues"):
        reject_candidate(CUES, cue_id)


def test_bulk_plan_lists_outcome() -> None:
    """The plan names the accepted, the replaced, and the waiting cues before any change."""
    plan = plan_bulk_accept(CUES)

    assert plan.accepted == (EARLY, FREE_SLOT, MEMORY)
    assert plan.replaced == (SAVED_HOT,)
    assert plan.waiting == (LATE,)
    assert plan.result == CueSet(saved=(INTRO, EARLY, FREE_SLOT, MEMORY), candidates=(LATE,))


def test_bulk_plan_without_candidates() -> None:
    """A track without candidates gives a plan that changes nothing."""
    saved_only = CueSet(saved=CUES.saved)
    plan = plan_bulk_accept(saved_only)
    assert plan.result == saved_only
    assert (plan.accepted, plan.replaced, plan.waiting) == ((), (), ())
