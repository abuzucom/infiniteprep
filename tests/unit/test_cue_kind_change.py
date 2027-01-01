"""A cue changes between hot and memory with the closest color, and a new cue starts plain."""

from __future__ import annotations

import pytest

from infiniteprep.domain.cue_colors import (
    HOT_CUE_COLOR_COUNT,
    CueColor,
    HotCueColor,
    match_cue_color,
)
from infiniteprep.domain.cue_review import HOT_CUE_SLOT_COUNT, add_cue, change_cue_kind
from infiniteprep.domain.enums import CueKind, CueSource
from infiniteprep.domain.models import CuePoint, CueSet

MEMORY = CuePoint(id="memory", position_seconds=8, name="Intro", color=CueColor.PURPLE)
HOT_A = CuePoint(id="hot-a", position_seconds=30, kind=CueKind.HOT, slot=0, color=HotCueColor(42))
HOT_C = CuePoint(id="hot-c", position_seconds=60, kind=CueKind.HOT, slot=2)
CUES = CueSet(saved=(MEMORY, HOT_A, HOT_C))
FULL = CueSet(
    saved=(
        MEMORY,
        *(
            CuePoint(id=f"hot-{slot}", position_seconds=slot, kind=CueKind.HOT, slot=slot)
            for slot in range(HOT_CUE_SLOT_COUNT)
        ),
    )
)


def find_cue(cues: CueSet, cue_id: str) -> CuePoint:
    """Return one saved cue."""
    return next(cue for cue in cues.saved if cue.id == cue_id)


@pytest.mark.parametrize("color", list(CueColor))
def test_memory_color_survives_round_trip(color: CueColor) -> None:
    """Each named color returns to itself through the closest hot cue shade."""
    shade = match_cue_color(CueKind.HOT, color)
    assert isinstance(shade, HotCueColor)
    assert match_cue_color(CueKind.MEMORY, shade) is color


@pytest.mark.parametrize(
    ("code", "expected"),
    [(42, CueColor.RED), (57, CueColor.PURPLE), (31, CueColor.YELLOW), (1, CueColor.BLUE)],
)
def test_shade_keeps_color_family(code: int, expected: CueColor) -> None:
    """A hot cue shade takes the memory color with the closest hue."""
    assert match_cue_color(CueKind.MEMORY, HotCueColor(code)) is expected


def test_every_shade_has_match() -> None:
    """Each of the 62 shades has a memory color. A color of the same set stays."""
    for code in range(1, HOT_CUE_COLOR_COUNT + 1):
        shade = HotCueColor(code)
        assert isinstance(match_cue_color(CueKind.MEMORY, shade), CueColor)
        assert match_cue_color(CueKind.HOT, shade) == shade
    assert match_cue_color(CueKind.HOT, None) is None


def test_memory_cue_takes_free_slot() -> None:
    """A memory cue takes the first free slot and keeps its name and position."""
    changed = change_cue_kind(CUES, "memory", CueKind.HOT)
    cue = find_cue(changed, "memory")
    assert (cue.kind, cue.slot, cue.name, cue.position_seconds) == (CueKind.HOT, 1, "Intro", 8.0)
    assert cue.color == match_cue_color(CueKind.HOT, CueColor.PURPLE)
    assert (find_cue(changed, "hot-a"), find_cue(changed, "hot-c")) == (HOT_A, HOT_C)


def test_hot_cue_frees_slot() -> None:
    """A hot cue loses its slot and takes a named color."""
    cue = find_cue(change_cue_kind(CUES, "hot-a", CueKind.MEMORY), "hot-a")
    assert (cue.kind, cue.slot, cue.color) == (CueKind.MEMORY, None, CueColor.RED)


def test_same_kind_changes_nothing() -> None:
    """A change to the present kind keeps the slot and the color."""
    assert change_cue_kind(CUES, "hot-a", CueKind.HOT) == CUES


def test_full_slots_refuse_change() -> None:
    """A ninth hot cue never replaces another one."""
    with pytest.raises(ValueError, match="hot cue slots"):
        change_cue_kind(FULL, "memory", CueKind.HOT)


def test_change_names_missing_cue() -> None:
    """A stale ID raises an error."""
    with pytest.raises(LookupError, match="Reload the cues"):
        change_cue_kind(CUES, "gone", CueKind.HOT)


def test_new_cue_starts_plain() -> None:
    """A new cue is a saved manual memory cue. Every other cue stays."""
    added = add_cue(CUES, 12.5)
    new = [cue for cue in added.saved if cue not in CUES.saved]
    assert len(new) == 1
    assert (new[0].position_seconds, new[0].kind, new[0].source, new[0].name, new[0].color) == (
        12.5,
        CueKind.MEMORY,
        CueSource.MANUAL,
        None,
        None,
    )
    assert set(CUES.saved) < set(added.saved)
    assert len(add_cue(added, 12.5).saved) == len(added.saved) + 1
