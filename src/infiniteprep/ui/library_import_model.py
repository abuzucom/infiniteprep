"""Texts and values for the library import dialog.

Every path, version, and format name comes from an installed library or from a
vendor page. Each one is untrusted, so every one renders as plain text.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from infiniteprep.services.library_import.locations import format_display_name
from infiniteprep.services.library_import.locator import LocatedLibrary
from infiniteprep.services.library_import.relocation import RelocationResult

WINDOW_TITLE: Final[str] = "Import DJ Library"
READING_TRACKS_TITLE: Final[str] = "Reading tracks"
STEP_FIND_TITLE: Final[str] = "Find library"
STEP_MAP_TITLE: Final[str] = "Map paths"
STEP_REVIEW_TITLE: Final[str] = "Review and commit"
FOUND_LIST_LABEL: Final[str] = "Installed DJ libraries"
MAPPINGS_LABEL: Final[str] = "Map the library paths onto this computer"
FORMAT_LABEL: Final[str] = "Format"
VERSION_LABEL: Final[str] = "Version"
MODIFIED_LABEL: Final[str] = "Last changed"
PATH_LABEL: Final[str] = "Path"
OBSERVED_SUFFIX: Final[str] = " (observed)"
VERSION_UNKNOWN_TEXT: Final[str] = "Unknown"
EMPTY_LIST_TEXT: Final[str] = "No DJ library was found."
UNREADABLE_FILE_TEXT: Final[str] = (
    "InfinitePrep can't read this file as a DJ library. Choose another file."
)
EMPTY_CONFLICT_TEXT: Final[str] = "No value conflicts with the library."
CHOOSE_FILE_BUTTON: Final[str] = "Choose file..."
NEXT_BUTTON: Final[str] = "Next"
BACK_BUTTON: Final[str] = "Back"
COMMIT_BUTTON: Final[str] = "Import"
CANCEL_BUTTON: Final[str] = "Cancel"
SOURCE_PREFIX_LABEL: Final[str] = "Library path"
TARGET_PREFIX_LABEL: Final[str] = "This computer"
ROOT_LABEL: Final[str] = "Keep inside"
ROOT_PLACEHOLDER: Final[str] = "The folder your music lives in"
SEARCH_FOLDER_LABEL: Final[str] = "Look for moved files in"
SEARCH_FOLDER_PLACEHOLDER: Final[str] = "Optional: a folder inside your music folder"
SEARCH_DEPTH_HINT: Final[str] = "Looks in this folder and three levels below it."
SEARCH_FOLDER_TOOLTIP: Final[str] = (
    f"Finds tracks that are already in your library but whose files moved. {SEARCH_DEPTH_HINT}"
)
CHOOSE_FOLDER_BUTTON: Final[str] = "Choose folder..."
# Voice control matches the spoken label, so the name starts with the words on the button.
CHOOSE_SEARCH_FOLDER_NAME: Final[str] = "Choose folder for moved files"
CHOOSE_SEARCH_FOLDER_TITLE: Final[str] = "Choose the folder for moved files"
ADD_MAPPING_BUTTON: Final[str] = "Add mapping"
REMOVE_MAPPING_BUTTON: Final[str] = "Remove"
CONFLICT_LABEL: Final[str] = "Conflicts"
PENDING_LABEL: Final[str] = "Values waiting for storage"
UNRESOLVED_LABEL: Final[str] = "Files not found"
SKIPPED_LABEL: Final[str] = "Left out of the import"
MOVED_LABEL: Final[str] = "Moved files found"
MOVED_FILE_FORMAT: Final[str] = "{old_path} is now at {new_path}"
CONFLICT_VALUE_FORMAT: Final[str] = (
    "{field_name}: library has {imported_value}, app has {stored_value}"
)
PENDING_VALUE_FORMAT: Final[str] = "{field_name}"
# The name each waiting field carries on screen. Any other field shows its own name.
PENDING_FIELD_NAMES: Final[dict[str, str]] = {
    "beat_grid": "Beat grids that don't fit the audio",
    "bpm": "BPM",
    "comments": "Comments",
    "composer": "Composer",
    "cue_color": "Cue colors with no match",
    "date_added": "Date added",
    "date_modified": "Date changed",
    "disc_number": "Disc number",
    "fade_in": "Fade-in points",
    "fade_out": "Fade-out points",
    "grouping": "Grouping",
    "key": "Key",
    "last_played": "Last played",
    "load": "Load points",
    "loop": "Loops",
    "my_tags": "My Tags",
    "play_count": "Play count",
    "rating": "Rating",
    "track_color": "Track color",
    "track_number": "Track number",
    "unreadable_beat_marker": "Beat grid markers we couldn't read",
    "unreadable_cue": "Cues we couldn't read",
    "year": "Year",
}
# The name a conflict shows for data that holds more than one value.
CONFLICT_FIELD_NAMES: Final[dict[str, str]] = {"beat_grid": "Beat grid", "cues": "Cues"}
TIMESTAMP_FORMAT: Final[str] = "%Y-%m-%d %H:%M"


@dataclass(frozen=True)
class LocatedLibraryRow:
    """One located library, ready for the list."""

    label: str
    format_text: str
    version_text: str
    modified_text: str
    path_text: str


def format_timestamp(timestamp: float | None) -> str:
    """Return the last-modified time as plain text in the local time zone."""
    if timestamp is None:
        return VERSION_UNKNOWN_TEXT
    try:
        moment = datetime.fromtimestamp(timestamp, tz=UTC).astimezone()
    except (OverflowError, OSError, ValueError):
        # Some volumes report a file time outside the calendar range. The row shows the
        # unknown text instead of stopping the dialog.
        return VERSION_UNKNOWN_TEXT
    return moment.strftime(TIMESTAMP_FORMAT)


def format_version(version: str | None) -> str:
    """Return the version as plain text, or a fixed line when it is unknown."""
    return version if version else VERSION_UNKNOWN_TEXT


def build_row(library: LocatedLibrary) -> LocatedLibraryRow:
    """Return the row of one located library."""
    version_text = format_version(library.version)
    if library.observed:
        version_text += OBSERVED_SUFFIX
    return LocatedLibraryRow(
        label=library.file_path.name,
        format_text=format_display_name(library.format_id),
        version_text=version_text,
        modified_text=format_timestamp(library.modified_at),
        path_text=str(library.file_path),
    )


def build_rows(libraries: Sequence[LocatedLibrary]) -> list[LocatedLibraryRow]:
    """Return the rows of every located library."""
    return [build_row(library) for library in libraries]


def format_conflict(field_name: str, imported_value: str, stored_value: str) -> str:
    """Return the line of one conflict."""
    return CONFLICT_VALUE_FORMAT.format(
        field_name=CONFLICT_FIELD_NAMES.get(field_name, field_name),
        imported_value=imported_value,
        stored_value=stored_value,
    )


def format_pending(field_name: str) -> str:
    """Return the line of one value that waits for its storage."""
    return PENDING_VALUE_FORMAT.format(field_name=field_name)


def list_pending_values(field_names: Sequence[str]) -> list[str]:
    """Return one line per field with the number of tracks that hold a value."""
    return [
        f"{format_pending(PENDING_FIELD_NAMES.get(name, name))}: "
        f"{format_count(count, 'track', 'tracks')}"
        for name, count in Counter(field_names).items()
    ]


def list_moved_files(relocations: Sequence[RelocationResult]) -> list[str]:
    """Return one line per found file. Two tracks of one moved file share a line."""
    lines = [
        MOVED_FILE_FORMAT.format(old_path=result.original_path, new_path=result.found_path)
        for result in relocations
    ]
    return list(dict.fromkeys(lines))


def format_moved_count(count: int) -> str:
    """Return the announcement for the number of found files."""
    return format_count(count, "moved file found", "moved files found")


def format_count(count: int, singular: str, plural: str) -> str:
    """Return a count with the noun that fits it."""
    return f"{count} {singular if count == 1 else plural}"
