"""Build the one reviewed preparation model that every export destination reads (D124).

The model holds saved cues, saved grids, approved field values, and the tags of the file. A
pending proposal or a draft never reaches it. The omission types name what stays out, with its
reason and its source value (D102, D168).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from infiniteprep.db.edits import OpenDraft
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import AudioFormat, BeatGridSource, CueKind, FieldName
from infiniteprep.domain.models import ApprovedField, BeatGrid, CuePoint, CueSet, FileAsset

CUE_FIELD: Final[str] = "cue"
# An adapter that cannot hold a grid reports it under this name with the describe_grid() text.
GRID_FIELD: Final[str] = "beat_grid"
MILLISECONDS_PER_SECOND: Final[int] = 1000
SECONDS_PER_MINUTE: Final[int] = 60
MINUTES_PER_HOUR: Final[int] = 60
# Players letter the hot cue slots from A. A slot past Z shows its number.
SLOT_LETTERS: Final[str] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


class OmissionReason(StrEnum):
    """Why a value did not reach a destination."""

    # The destination has no place for the value.
    UNSUPPORTED = "unsupported"
    # The destination holds only a close value, and no approval exists for it (D168).
    NEEDS_APPROVAL = "needs_approval"
    # A candidate cue waits for a review.
    NOT_REVIEWED = "not_reviewed"
    # The grid stands in until an analyzer runs. It never leaves the app.
    ESTIMATED_GRID = "estimated_grid"


@dataclass(frozen=True)
class Omission:
    """One value that a destination does not get, with its source value (D102)."""

    field_name: str
    reason: OmissionReason
    source_value: str


@dataclass(frozen=True)
class PreparedTrack:
    """The reviewed data of one track. Every destination reads the same object."""

    file_id: str
    path: str
    audio_format: AudioFormat
    duration: float | None
    fields: Mapping[FieldName, str]
    cues: tuple[CuePoint, ...] = ()
    grid: BeatGrid | None = None
    # Fields that the DJ approved as blank. fields leaves them out, as it does an unknown field.
    cleared_fields: frozenset[FieldName] = frozenset()
    # Values that no destination gets.
    held_back: tuple[Omission, ...] = ()

    @property
    def has_unsure_grid(self) -> bool:
        """Return True when the exported grid needs a check by the DJ."""
        return self.grid is not None and self.grid.unsure


@dataclass(frozen=True)
class PreparationModel:
    """The reviewed tracks of one export, in the order the caller chose."""

    tracks: tuple[PreparedTrack, ...]


class OpenDraftsError(RuntimeError):
    """An unsaved edit blocks the export."""

    def __init__(self, drafts: Sequence[OpenDraft]) -> None:
        """Keep the drafts, so a dialog can name each track."""
        self.drafts = tuple(drafts)
        super().__init__(
            f"{len(self.drafts)} unsaved edit(s) block the export. Save or discard each one, "
            "then export again."
        )


class UnknownTracksError(LookupError):
    """A chosen track is not in the library."""

    def __init__(self, file_ids: Sequence[str]) -> None:
        """Keep the IDs of the missing tracks."""
        self.file_ids = tuple(file_ids)
        super().__init__(
            f"The library no longer holds {len(self.file_ids)} chosen track(s). Reload the "
            "library, then choose the tracks again."
        )


def describe_cue(cue: CuePoint) -> str:
    """Return the report text of a cue: its kind, slot, time, and name."""
    label = "Memory cue"
    if cue.kind is CueKind.HOT and cue.slot is not None:
        has_letter = cue.slot < len(SLOT_LETTERS)
        label = f"Hot cue {SLOT_LETTERS[cue.slot] if has_letter else cue.slot + 1}"
    text = f"{label} at {_format_position(cue.position_seconds)}"
    return text if cue.name is None else f"{text}, {cue.name}"


def describe_grid(grid: BeatGrid) -> str:
    """Return the report text of a grid: its beat count and its meter."""
    count = len(grid.beats)
    return f"{count} {'beat' if count == 1 else 'beats'}, {grid.beats_per_bar} per bar"


def _format_position(position_seconds: float) -> str:
    """Return a position such as 1:04.250, with hours only when needed."""
    # Whole milliseconds first. A rounded part then never shows 60 seconds.
    total_milliseconds = round(position_seconds * MILLISECONDS_PER_SECOND)
    total_seconds, milliseconds = divmod(total_milliseconds, MILLISECONDS_PER_SECOND)
    total_minutes, seconds = divmod(total_seconds, SECONDS_PER_MINUTE)
    hours, minutes = divmod(total_minutes, MINUTES_PER_HOUR)
    tail = f"{seconds:02}.{milliseconds:03}"
    return f"{hours}:{minutes:02}:{tail}" if hours else f"{minutes}:{tail}"


def list_open_drafts(repository: Repository, file_ids: Sequence[str]) -> list[OpenDraft]:
    """Return the unsaved edits of the chosen tracks. An export needs an empty list."""
    return repository.edits.list_open_drafts(file_ids)


def build_preparation_model(repository: Repository, file_ids: Iterable[str]) -> PreparationModel:
    """Read the reviewed data of the chosen tracks at one moment.

    A repeated track appears once. Raises OpenDraftsError while a chosen track has an unsaved
    edit, and UnknownTracksError for a track outside the library. The function opens its own
    Repository.batch(). Call it outside any open batch.
    """
    chosen = list(dict.fromkeys(file_ids))
    # One read transaction keeps an edit on another thread from splitting the data.
    with repository.batch():
        assets = repository.files_by_id(chosen)
        missing = [file_id for file_id in chosen if file_id not in assets]
        if missing:
            raise UnknownTracksError(missing)
        drafts = list_open_drafts(repository, chosen)
        if drafts:
            raise OpenDraftsError(drafts)
        approved = repository.approved_fields_by_file(chosen)
        cues = repository.cues_by_file(chosen)
        grids = repository.saved_beat_grids_by_file(chosen)
    return PreparationModel(
        tuple(
            _prepare_track(
                assets[file_id],
                approved.get(file_id, {}),
                cues.get(file_id, CueSet()),
                grids.get(file_id),
            )
            for file_id in chosen
        )
    )


def _prepare_track(
    asset: FileAsset,
    approved: Mapping[str, ApprovedField],
    cues: CueSet,
    grid: BeatGrid | None,
) -> PreparedTrack:
    """Join the stored parts of one track and split off what stays in the app."""
    held_back = [
        Omission(CUE_FIELD, OmissionReason.NOT_REVIEWED, describe_cue(cue))
        for cue in cues.candidates
    ]
    if grid is not None and grid.source is BeatGridSource.ESTIMATED:
        held_back.append(Omission(GRID_FIELD, OmissionReason.ESTIMATED_GRID, describe_grid(grid)))
        grid = None
    return PreparedTrack(
        file_id=asset.id,
        path=asset.current_path,
        audio_format=asset.format,
        duration=asset.duration,
        fields=_resolve_fields(asset, approved),
        cues=cues.saved,
        grid=grid,
        cleared_fields=frozenset(
            field_name
            for field_name in FieldName
            if field_name in approved and not approved[field_name].approved_value.strip()
        ),
        held_back=tuple(held_back),
    )


def _resolve_fields(
    asset: FileAsset, approved: Mapping[str, ApprovedField]
) -> Mapping[FieldName, str]:
    """Return each approved value, or the tag of the file without an approval.

    A blank approval clears the field, so its tag stays out too.
    """
    tags = asset.original_tags.get("standard_tags") or {}
    values: dict[FieldName, str] = {}
    for field_name in FieldName:
        if field_name in approved:
            value = approved[field_name].approved_value
        else:
            value = str(tags.get(field_name) or "")
        if value.strip():
            values[field_name] = value
    return MappingProxyType(values)
