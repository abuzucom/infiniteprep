"""The contract between the preparation model and one export destination (D124)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from infiniteprep.domain.export_mappings import ExporterKey, ValueMapping
from infiniteprep.services.export.preparation import Omission, PreparedTrack


class TrackResult(StrEnum):
    """What the destination did with one track."""

    EXPORTED = "exported"
    SKIPPED = "skipped"
    FAILED = "failed"


@dataclass(frozen=True)
class TrackReview:
    """What a destination cannot hold exactly for one track."""

    omissions: tuple[Omission, ...] = ()
    # A value with a close match. It stays out until the DJ approves the match (D168).
    approximations: tuple[ValueMapping, ...] = ()
    # Plain text that tells the DJ why the destination cannot take the track at all. write() then
    # never gets the track, and the report shows it as skipped.
    skip_reason: str = ""


@dataclass(frozen=True)
class ApprovedTrack:
    """One track with the approximate values that the adapter can write.

    An adapter must leave out each approximation that mappings does not hold.
    """

    track: PreparedTrack
    mappings: frozenset[ValueMapping]


@dataclass(frozen=True)
class TrackOutcome:
    """The result of one written track."""

    file_id: str
    result: TrackResult
    # True when the audio file of the track reached the destination too.
    audio_exported: bool
    # Plain text that tells the DJ why the track was skipped or failed.
    message: str = ""

    def __post_init__(self) -> None:
        """Turn plain text into a result, and refuse a result that the report cannot show."""
        object.__setattr__(self, "result", TrackResult(self.result))


class ExportAdapter(Protocol):
    """Write the reviewed tracks to one destination."""

    @property
    def key(self) -> ExporterKey:
        """Return the exporter, its version, and the destination profile."""

    @property
    def display_name(self) -> str:
        """Return the destination name that the report shows."""

    def review_track(self, track: PreparedTrack) -> TrackReview:
        """Report what the destination cannot hold exactly. This call writes nothing.

        An exception fails this track alone. write() then never gets the track.
        """

    def write(self, tracks: Sequence[ApprovedTrack]) -> Iterable[TrackOutcome]:
        """Write the tracks and yield one outcome per track once that track is safe.

        An OSError ends the export. The DJ sees the meaning of its number, not its text. Any
        other exception ends it too, with a general text. The report marks each track without an
        outcome as failed.
        """
