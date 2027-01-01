"""Write reviewed tracks to one rekordbox XML file (EXPORT-2, D125).

The file replaces the destination in one step once every byte is on the disk. An interrupted
export leaves the earlier file whole. The export writes no audio and changes no library that
rekordbox manages.
"""

from __future__ import annotations

import errno
import io
import os
import uuid
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path
from typing import Final
from xml.etree import ElementTree

from infiniteprep import __version__
from infiniteprep.domain.export_mappings import ExporterKey
from infiniteprep.services.export.adapter import (
    ApprovedTrack,
    TrackOutcome,
    TrackResult,
    TrackReview,
)
from infiniteprep.services.export.preparation import PreparedTrack
from infiniteprep.services.export.rekordbox_grid import POSITION_DECIMALS, TEMPO_DECIMALS
from infiniteprep.services.export.rekordbox_track import (
    FILE_KINDS,
    RekordboxTrack,
    build_location,
    convert_track,
    find_skip_reason,
)

REKORDBOX_NAME: Final[str] = "rekordbox"
# A change to the conversion rules needs a new version here (D170).
REKORDBOX_KEY: Final[ExporterKey] = ExporterKey("rekordbox-xml", "1", "collection")
FORMAT_VERSION: Final[str] = "1.0.0"
PRODUCT_NAME: Final[str] = "InfinitePrep"
CUE_TYPE: Final[str] = "0"
FOLDER_TYPE: Final[str] = "0"
ROOT_FOLDER_NAME: Final[str] = "ROOT"
XML_ENCODING: Final[str] = "UTF-8"
# Owner read and write only. rekordbox runs as the same user.
EXPORT_FILE_MODE: Final[int] = 0o600
# Windows lacks the first flag and needs the second one to keep line endings as written.
NO_FOLLOW_FLAG: Final[int] = getattr(os, "O_NOFOLLOW", 0)
BINARY_FLAG: Final[int] = getattr(os, "O_BINARY", 0)


class RekordboxXmlAdapter:
    """Export the reviewed tracks to a file that rekordbox imports."""

    key = REKORDBOX_KEY
    display_name = REKORDBOX_NAME

    def __init__(self, destination: Path) -> None:
        """Set the file that the export writes."""
        self._destination = destination

    def review_track(self, track: PreparedTrack) -> TrackReview:
        """Report what rekordbox has no place for, or why it cannot take the track."""
        reason = find_skip_reason(track)
        if reason:
            return TrackReview(skip_reason=reason)
        return TrackReview(omissions=convert_track(track).omissions)

    def write(self, tracks: Sequence[ApprovedTrack]) -> Iterator[TrackOutcome]:
        """Write the file, then yield the outcome of each track.

        The file holds every track at once, so no outcome comes before the file is complete.
        Without any track the destination stays as it was.
        """
        if not tracks:
            return
        _replace_file(self._destination, render_collection([item.track for item in tracks]))
        for item in tracks:
            yield TrackOutcome(item.track.file_id, TrackResult.EXPORTED, audio_exported=False)


def render_collection(tracks: Iterable[PreparedTrack]) -> bytes:
    """Return the XML of the tracks. Each track passed find_skip_reason."""
    root = ElementTree.Element("DJ_PLAYLISTS", Version=FORMAT_VERSION)
    ElementTree.SubElement(root, "PRODUCT", Name=PRODUCT_NAME, Version=__version__, Company="")
    collection = ElementTree.SubElement(root, "COLLECTION")
    for number, track in enumerate(tracks, start=1):
        _add_track(collection, number, track)
    collection.set("Entries", str(len(collection)))
    # The vendor list requires the playlist part, even without a playlist.
    playlists = ElementTree.SubElement(root, "PLAYLISTS")
    ElementTree.SubElement(playlists, "NODE", Type=FOLDER_TYPE, Name=ROOT_FOLDER_NAME, Count="0")
    ElementTree.indent(root)
    buffer = io.BytesIO()
    ElementTree.ElementTree(root).write(buffer, encoding=XML_ENCODING, xml_declaration=True)
    return buffer.getvalue()


def _add_track(collection: ElementTree.Element, number: int, track: PreparedTrack) -> None:
    """Add one track with its grid and its cues."""
    converted = convert_track(track)
    attributes = {
        "TrackID": str(number),
        **converted.attributes,
        "Kind": FILE_KINDS[track.audio_format],
        "TotalTime": str(round(track.duration or 0)),
        "Location": build_location(track.path),
    }
    element = ElementTree.SubElement(collection, "TRACK", attributes)
    _add_tempos(element, converted)
    _add_marks(element, converted)


def _add_tempos(element: ElementTree.Element, converted: RekordboxTrack) -> None:
    """Add one TEMPO element per steady stretch of the grid."""
    for tempo in converted.tempos:
        ElementTree.SubElement(
            element,
            "TEMPO",
            Inizio=f"{tempo.start_seconds:.{POSITION_DECIMALS}f}",
            Bpm=f"{tempo.bpm:.{TEMPO_DECIMALS}f}",
            Metro=f"{tempo.beats_per_bar}/4",
            Battito=str(tempo.beat_number),
        )


def _add_marks(element: ElementTree.Element, converted: RekordboxTrack) -> None:
    """Add one POSITION_MARK element per cue."""
    for mark in converted.marks:
        attributes = {
            "Name": mark.name,
            "Type": CUE_TYPE,
            "Start": f"{mark.start_seconds:.{POSITION_DECIMALS}f}",
            "Num": str(mark.number),
        }
        if mark.rgb is not None:
            levels = (str(level) for level in mark.rgb)
            attributes.update(zip(("Red", "Green", "Blue"), levels, strict=True))
        ElementTree.SubElement(element, "POSITION_MARK", attributes)


def _replace_file(destination: Path, content: bytes) -> None:
    """Write a new file beside the destination, then swap it into place.

    A link at the destination raises OSError, because its target can be another library.
    """
    if destination.is_symlink():
        raise OSError(errno.ELOOP, "The export destination is a symbolic link", str(destination))
    staged = destination.with_name(f".rekordbox-{uuid.uuid4().hex}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | NO_FOLLOW_FLAG | BINARY_FLAG
    descriptor = os.open(staged, flags, EXPORT_FILE_MODE)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(staged, destination)
    finally:
        staged.unlink(missing_ok=True)
