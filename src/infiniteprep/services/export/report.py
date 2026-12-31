"""The per-track report of one export destination (D100 to D102)."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from enum import StrEnum

from infiniteprep.domain.export_mappings import ExporterKey, ValueMapping
from infiniteprep.services.export.preparation import Omission


class ExportStatus(StrEnum):
    """The state of one track in a destination report (D101)."""

    # A preview shows this state. Nothing was written yet.
    PLANNED = "planned"
    EXPORTED = "exported"
    EXPORTED_WITH_OMISSIONS = "exported_with_omissions"
    SKIPPED = "skipped"
    FAILED = "failed"


@dataclass(frozen=True)
class TrackReport:
    """What one destination got, and did not get, from one track."""

    file_id: str
    path: str
    status: ExportStatus
    audio_exported: bool = False
    omissions: tuple[Omission, ...] = ()
    # Approved close matches that stand in for the source values.
    approximations: tuple[ValueMapping, ...] = ()
    # Close matches that wait for an approval. omissions lists the same values.
    unapproved: tuple[ValueMapping, ...] = ()
    # Describes a grid that needs a check and still goes to the destination. Empty without one.
    unsure_grid: str = ""
    message: str = ""


@dataclass(frozen=True)
class DestinationReport:
    """The report of one destination, with its tracks in export order."""

    key: ExporterKey
    destination_name: str
    tracks: tuple[TrackReport, ...]


def list_unapproved_mappings(report: DestinationReport) -> dict[ValueMapping, int]:
    """Return each close match that waits for an approval, with its number of tracks."""
    return dict(Counter(mapping for track in report.tracks for mapping in track.unapproved))
