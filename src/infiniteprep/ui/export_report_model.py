"""Texts and rows for the export report dialog.

Cue names, tags, and paths come from files and imported libraries. Each one is untrusted, so
the dialog renders every text from this module as plain text.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Sequence
from pathlib import PurePath
from typing import Final

from infiniteprep.domain.export_mappings import ValueMapping
from infiniteprep.services.export.preparation import GRID_FIELD, Omission, OmissionReason
from infiniteprep.services.export.report import DestinationReport, ExportStatus, TrackReport
from infiniteprep.ui.detail_panel import FIELD_LABELS, field_label

STATUS_LABELS: Final[dict[ExportStatus, str]] = {
    ExportStatus.PLANNED: "Not exported yet",
    ExportStatus.EXPORTED: "Exported",
    ExportStatus.EXPORTED_WITH_OMISSIONS: "Exported with omissions",
    ExportStatus.SKIPPED: "Skipped",
    ExportStatus.FAILED: "Failed",
}
# The text of an open approval names the closest match, so it has its own format.
REASON_TEXTS: Final[dict[OmissionReason, str]] = {
    OmissionReason.UNSUPPORTED: "Left out. {destination} has no place for it.",
    OmissionReason.NOT_REVIEWED: "Left out. Accept this suggested cue to export it.",
    OmissionReason.ESTIMATED_GRID: "Left out. This grid is only an estimate.",
}
NEEDS_APPROVAL_FORMAT: Final[str] = "Left out until you approve the closest match: {target}"
NO_EXACT_MATCH_FORMAT: Final[str] = "Left out. {destination} has no exact match for it."
JUST_APPROVED_FORMAT: Final[str] = "Approved. Export again to use {target}."
APPROVED_MATCH_FORMAT: Final[str] = "Uses the closest match you approved: {target}"
UNSURE_GRID_TEXT: Final[str] = "Included, but marked unsure. Check this grid."
MATCH_FORMAT: Final[str] = "{field}: {source} becomes {target} ({count} {tracks})"
APPROVAL_REACH_FORMAT: Final[str] = (
    "An approval covers every track, in this and later exports to {destination}. "
    "An update of the exporter asks again."
)
AUDIO_EXPORTED_TEXT: Final[str] = "Exported"
AUDIO_NOT_EXPORTED_TEXT: Final[str] = "Not exported"
NO_TRACKS_TEXT: Final[str] = "no tracks"
NOTHING_LEFT_OUT_TEXT: Final[str] = "Nothing was left out of this track."
NOTHING_TO_LEAVE_OUT_TEXT: Final[str] = "Nothing will be left out of this track."
NO_REASON_TEXT: Final[str] = "The export gave no reason. Export this track again."
NO_SELECTION_TEXT: Final[str] = "Pick a track to see what was left out."
APPROVE_HINT_TEXT: Final[str] = "Check a match to approve it."
APPROVED_TEXT: Final[str] = "Approved for every track. Export again to include these values."
APPROVE_FAILED_TEXT: Final[str] = (
    "Couldn't save your approval. Close other copies of InfinitePrep, check that your disk has "
    "free space, and try again."
)

DetailRow = tuple[str, str, str]


def value_label(field_name: str) -> str:
    """Return the name of a reported field, such as "Hot cue color"."""
    spoken = field_label(field_name)
    return FIELD_LABELS.get(field_name, spoken[:1].upper() + spoken[1:])


def summary_text(report: DestinationReport) -> str:
    """Return the destination name and its number of tracks in each state."""
    counts = Counter(track.status for track in report.tracks)
    parts = [
        f"{counts[status]} {label[:1].lower()}{label[1:]}"
        for status, label in STATUS_LABELS.items()
        if counts[status]
    ]
    return f"{report.destination_name}: {', '.join(parts) or NO_TRACKS_TEXT}"


def track_names(tracks: Sequence[TrackReport]) -> list[str]:
    """Return the file name of each track. A repeated name also shows its folder."""
    paths = [PurePath(track.path) for track in tracks]
    counts = Counter(path.name for path in paths)
    return [
        path.name if counts[path.name] == 1 else f"{path.name} ({path.parent})" for path in paths
    ]


def audio_text(track: TrackReport) -> str:
    """Return whether the audio file of a track reached the destination."""
    return AUDIO_EXPORTED_TEXT if track.audio_exported else AUDIO_NOT_EXPORTED_TEXT


def track_message(track: TrackReport) -> str:
    """Return the line above the values of a track. Empty when the values say it all."""
    if track.message:
        return track.message
    if track.status in (ExportStatus.SKIPPED, ExportStatus.FAILED):
        return NO_REASON_TEXT
    if track.omissions:
        return ""
    is_planned = track.status is ExportStatus.PLANNED
    return NOTHING_TO_LEAVE_OUT_TEXT if is_planned else NOTHING_LEFT_OUT_TEXT


def spoken_summary(track: TrackReport, value_count: int) -> str:
    """Return what a screen reader says about a chosen track: its message and its values."""
    values = f"{value_count} {'value' if value_count == 1 else 'values'} listed"
    return " ".join(part for part in (track_message(track), values if value_count else "") if part)


def detail_rows(
    track: TrackReport,
    destination_name: str,
    just_approved: Collection[ValueMapping] = frozenset(),
) -> list[DetailRow]:
    """Return the field, the source value, and the result of each reported value.

    just_approved holds the matches that got their approval after the export.
    """
    match_texts = {
        (item.field_name, item.source_value): (
            JUST_APPROVED_FORMAT if item in just_approved else NEEDS_APPROVAL_FORMAT
        ).format(target=item.target_value)
        for item in track.unapproved
    }
    rows = [
        (
            value_label(item.field_name),
            item.source_value,
            _omission_text(item, match_texts, destination_name),
        )
        for item in track.omissions
    ]
    rows.extend(
        (
            value_label(item.field_name),
            item.source_value,
            APPROVED_MATCH_FORMAT.format(target=item.target_value),
        )
        for item in track.approximations
    )
    if track.unsure_grid:
        rows.append((value_label(GRID_FIELD), track.unsure_grid, UNSURE_GRID_TEXT))
    return rows


def _omission_text(
    omission: Omission, match_texts: dict[tuple[str, str], str], destination_name: str
) -> str:
    """Return why one value stayed out."""
    if omission.reason is OmissionReason.NEEDS_APPROVAL:
        no_match = NO_EXACT_MATCH_FORMAT.format(destination=destination_name)
        return match_texts.get((omission.field_name, omission.source_value), no_match)
    return REASON_TEXTS[omission.reason].format(destination=destination_name)


def match_text(mapping: ValueMapping, track_count: int) -> str:
    """Return the row of one closest match that waits for an approval."""
    return MATCH_FORMAT.format(
        field=value_label(mapping.field_name),
        source=mapping.source_value,
        target=mapping.target_value,
        count=track_count,
        tracks="track" if track_count == 1 else "tracks",
    )
