"""A cue that the library cannot hold fails with ValueError, and the saved cues stay."""

from __future__ import annotations

from typing import Any

import pytest

from infiniteprep.domain.enums import CueKind
from infiniteprep.domain.models import CuePoint, CueSet
from infiniteprep.services.cue_edits import CueFeature, decode_cues, encode_cues
from infiniteprep.services.edit_lifecycle import EditLifecycle, EditMode
from tests.fixtures.fake_edit_feature import FILE_ID, add_track
from tests.fixtures.memory_repository import build_memory_repository

SAVED = CuePoint(id="saved", position_seconds=8, name="Intro")
CANDIDATE = CuePoint(id="candidate", position_seconds=4.5, kind=CueKind.HOT, slot=1)
CUES = CueSet(saved=(SAVED,), candidates=(CANDIDATE,))
CUE_FIELDS = ("id", "position_seconds", "kind", "slot", "name", "color", "source")
# A float ends near 1.8e308. An SQLite integer has 64 bits with a sign.
LARGEST_SLOT = 2**63 - 1
TOO_LARGE_POSITION = 10**400


def build_payload() -> dict[str, Any]:
    """Return a complete edit payload that a test can damage."""
    payload = encode_cues(CUES)
    assert payload is not None
    return payload


@pytest.mark.parametrize(
    "position", [TOO_LARGE_POSITION, -TOO_LARGE_POSITION], ids=["past-end", "past-start"]
)
def test_model_rejects_huge_position(position: int) -> None:
    """A whole number past the float range fails like every other unusable position."""
    with pytest.raises(ValueError, match="cue position"):
        CuePoint(id="cue", position_seconds=position)


def test_model_rejects_huge_slot() -> None:
    """A slot past the database range fails in the model, before any write."""
    with pytest.raises(ValueError, match="slot"):
        CuePoint(id="cue", position_seconds=1, kind=CueKind.HOT, slot=LARGEST_SLOT + 1)


def test_largest_numbers_round_trip() -> None:
    """The library returns the largest position and slot that the model accepts."""
    repository = build_memory_repository()
    add_track(repository, FILE_ID)
    cues = CueSet((CuePoint("cue", 1.7e308, kind=CueKind.HOT, slot=LARGEST_SLOT),))

    repository.replace_cues(FILE_ID, cues)

    assert repository.get_cues(FILE_ID) == cues


@pytest.mark.parametrize("field", CUE_FIELDS)
def test_payload_names_missing_field(field: str) -> None:
    """A cue without one of its fields fails with an error that names the field."""
    payload = build_payload()
    del payload["saved"][0][field]

    with pytest.raises(ValueError, match=field):
        decode_cues(payload)


@pytest.mark.parametrize("cue_list", ["saved", "candidates"])
def test_payload_names_missing_list(cue_list: str) -> None:
    """A payload without one of its lists fails with an error that names the list."""
    payload = build_payload()
    del payload[cue_list]

    with pytest.raises(ValueError, match=cue_list):
        decode_cues(payload)


@pytest.mark.parametrize("value", [None, 5, "", "text", {}, [None], [5], ["text"]])
def test_payload_rejects_wrong_list(value: object) -> None:
    """A list of the wrong shape never reads as a track without cues."""
    payload = build_payload()
    payload["saved"] = value

    with pytest.raises(ValueError, match="cue"):
        decode_cues(payload)


@pytest.mark.parametrize("mode", list(EditMode))
@pytest.mark.parametrize("damage", ["position", "slot", "field", "list"])
def test_damaged_edit_keeps_cues(mode: EditMode, damage: str) -> None:
    """A save of a damaged edit fails with ValueError and leaves the saved cues alone."""
    repository = build_memory_repository()
    add_track(repository, FILE_ID)
    repository.replace_cues(FILE_ID, CUES)
    edits = EditLifecycle(repository, CueFeature(repository), mode=mode)
    payload = build_payload()
    if damage == "position":
        payload["saved"][0]["position_seconds"] = TOO_LARGE_POSITION
    elif damage == "slot":
        payload["candidates"][0]["slot"] = LARGEST_SLOT + 1
    elif damage == "field":
        del payload["saved"][0]["source"]
    else:
        del payload["candidates"]

    with pytest.raises(ValueError, match="cue"):
        edits.apply(FILE_ID, payload)
        edits.save(FILE_ID)

    assert repository.get_cues(FILE_ID) == CUES
