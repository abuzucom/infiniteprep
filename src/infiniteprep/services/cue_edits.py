"""Connect the cues of a track to the shared edit lifecycle (D351).

One payload holds the saved cues and the candidates. An accept or a reject changes both lists
in one step, so one undo returns both.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.cue_colors import read_cue_color
from infiniteprep.domain.enums import CueKind, CueSource
from infiniteprep.domain.models import CuePoint, CueSet
from infiniteprep.services.edit_lifecycle import EditFeature, Payload


def _encode_cue(cue: CuePoint) -> Payload:
    return {
        "id": cue.id,
        "position_seconds": cue.position_seconds,
        "kind": cue.kind.value,
        "slot": cue.slot,
        "name": cue.name,
        "color": None if cue.color is None else cue.color.rekordbox_id,
        "source": cue.source.value,
    }


def _read_field(data: object, field: str) -> Any:
    """Return one field of a stored cue edit, or raise ValueError when the edit lacks it."""
    if not isinstance(data, Mapping) or field not in data:
        raise ValueError(
            f"A cue edit is incomplete. It has no {field!r} value. Undo or discard this edit."
        )
    return data[field]


def _decode_cue(data: object) -> CuePoint:
    kind = CueKind(_read_field(data, "kind"))
    return CuePoint(
        id=_read_field(data, "id"),
        position_seconds=_read_field(data, "position_seconds"),
        kind=kind,
        slot=_read_field(data, "slot"),
        name=_read_field(data, "name"),
        color=read_cue_color(kind, _read_field(data, "color")),
        source=CueSource(_read_field(data, "source")),
    )


def _decode_cue_list(payload: Mapping[str, Any], list_name: str) -> tuple[CuePoint, ...]:
    cues = _read_field(payload, list_name)
    # Empty text and an empty object would read as a track without cues.
    if not isinstance(cues, (list, tuple)):
        raise ValueError(
            f"A cue edit is damaged. Its {list_name!r} value is not a list. Undo or discard "
            "this edit."
        )
    return tuple(_decode_cue(cue) for cue in cues)


def encode_cues(cues: CueSet) -> Payload | None:
    """Return the edit payload of a cue set, or None without any cue."""
    if not cues.saved and not cues.candidates:
        return None
    return {
        "saved": [_encode_cue(cue) for cue in cues.saved],
        "candidates": [_encode_cue(cue) for cue in cues.candidates],
    }


def decode_cues(payload: Mapping[str, Any] | None) -> CueSet:
    """Return the cue set of an edit payload.

    ValueError names a value the app does not know, or a value that the payload lacks.
    """
    if payload is None:
        return CueSet()
    return CueSet(
        saved=_decode_cue_list(payload, "saved"),
        candidates=_decode_cue_list(payload, "candidates"),
    )


class CueFeature(EditFeature):
    """Read and write the cues of a track for the edit lifecycle."""

    name = "cues"

    def __init__(self, repository: Repository) -> None:
        """Bind the feature to a library."""
        self._repository = repository

    def read_saved(self, file_id: str) -> Payload | None:
        """Return the stored cues of a track, or None without any cue."""
        return encode_cues(self._repository.get_cues(file_id))

    def write_saved(self, file_id: str, payload: Mapping[str, Any] | None) -> None:
        """Replace the stored cues of a track inside the lifecycle's transaction."""
        self._repository.replace_cues(file_id, decode_cues(payload))
