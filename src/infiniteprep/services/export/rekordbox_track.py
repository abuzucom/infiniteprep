"""Turn a prepared track into the values of one rekordbox XML TRACK element (EXPORT-2).

The attribute names follow the vendor list at
https://cdn.rekordbox.com/files/20200410160904/xml_format_list.pdf, accessed 2027-01-01. The
list names no cue color. A file from rekordbox 5.6.1 carries Red, Green, and Blue on its hot
cues and no color on its memory cues, so a memory cue color stays out and gets reported.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final
from urllib.parse import quote

from infiniteprep.domain.cue_colors import HotCueColor
from infiniteprep.domain.enums import (
    AudioFormat,
    CueKind,
    FieldName,
    format_canonical_key,
    parse_key_string,
)
from infiniteprep.domain.models import CuePoint
from infiniteprep.services.export.preparation import (
    CUE_FIELD,
    GRID_FIELD,
    Omission,
    OmissionReason,
    PreparedTrack,
    describe_cue,
    describe_grid,
)
from infiniteprep.services.export.rekordbox_grid import TempoEntry, build_tempo_entries
from infiniteprep.services.library_import.path_mapping import PathStyle, detect_path_style
from infiniteprep.services.playlist_exporter import has_unsafe_path_characters

CUE_NAME_FIELD: Final[str] = "cue_name"
CUE_COLOR_FIELD: Final[str] = "cue_color"
LOCATION_PREFIX: Final[str] = "file://localhost/"
NETWORK_SHARE_PREFIX: Final[str] = "\\\\"
# The colon follows a drive letter. Any other place in a path gets encoded.
SAFE_PATH_CHARACTERS: Final[str] = "/"

TEXT_ATTRIBUTES: Final[dict[FieldName, str]] = {
    FieldName.TITLE: "Name",
    FieldName.ARTIST: "Artist",
    FieldName.RELEASE_TITLE: "Album",
    FieldName.GENRE: "Genre",
    FieldName.REMIXER: "Remixer",
    FieldName.LABEL: "Label",
    FieldName.MIX_NAME: "Mix",
}
# rekordbox reads a zero as an empty number.
NUMBER_ATTRIBUTES: Final[dict[FieldName, str]] = {
    FieldName.TRACK_NUMBER: "TrackNumber",
    FieldName.DISC_NUMBER: "DiscNumber",
    FieldName.YEAR: "Year",
}
KEY_ATTRIBUTE: Final[str] = "Tonality"
TEMPO_ATTRIBUTE: Final[str] = "AverageBpm"
FILE_KINDS: Final[dict[AudioFormat, str]] = {
    AudioFormat.MP3: "MP3 File",
    AudioFormat.FLAC: "FLAC File",
    AudioFormat.WAV: "WAV File",
    AudioFormat.AIFF: "AIFF File",
    AudioFormat.M4A: "M4A File",
}
LEADING_NUMBER: Final[re.Pattern[str]] = re.compile(r"0{0,8}([1-9][0-9]{0,8})(?![0-9])", re.ASCII)
TEMPO_TEXT: Final[re.Pattern[str]] = re.compile(r"[0-9]{1,3}(?:\.[0-9]{1,15})?", re.ASCII)
# XML 1.0 holds no other control character, no surrogate, and neither of the last two.
INVALID_XML_TEXT: Final[re.Pattern[str]] = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]"
)
# The number of a hot cue counts from zero. Players show the slots A to H.
HOT_CUE_SLOT_COUNT: Final[int] = 8
MEMORY_CUE_NUMBER: Final[int] = -1
COLOR_CHANNEL_BITS: Final[int] = 8
COLOR_CHANNEL_MAX: Final[int] = 0xFF

NO_DURATION_TEXT: Final[str] = (
    "This track has no known length, and rekordbox needs one. Import the file again, then "
    "export it."
)
UNSUPPORTED_FORMAT_TEXT: Final[str] = (
    "rekordbox can't play this file format. Transcode the track first, then export the copy."
)
UNUSABLE_PATH_TEXT: Final[str] = (
    "The file name or a folder name holds a character that rekordbox can't read. Rename it, "
    "then import the track again."
)


@dataclass(frozen=True)
class CueMark:
    """One cue as a POSITION_MARK element."""

    name: str
    start_seconds: float
    number: int
    rgb: tuple[int, int, int] | None = None


@dataclass(frozen=True)
class RekordboxTrack:
    """The values that rekordbox gets from one track, and the values that stay out."""

    attributes: Mapping[str, str]
    tempos: tuple[TempoEntry, ...]
    marks: tuple[CueMark, ...]
    omissions: tuple[Omission, ...]


def find_skip_reason(track: PreparedTrack) -> str:
    """Return why rekordbox cannot take a track, or empty text."""
    if track.audio_format not in FILE_KINDS:
        return UNSUPPORTED_FORMAT_TEXT
    if has_unsafe_path_characters(track.path) or INVALID_XML_TEXT.search(track.path):
        return UNUSABLE_PATH_TEXT
    return NO_DURATION_TEXT if track.duration is None else ""


def build_location(path: str) -> str:
    """Return the file address of an absolute path.

    A share such as \\\\server\\music keeps two slashes after the host, as rekordbox writes it.
    """
    if detect_path_style(path) is PathStyle.WINDOWS:
        drive, rest = path[:2], path[2:].replace("\\", "/")
        return f"{LOCATION_PREFIX}{drive}{quote(rest, safe=SAFE_PATH_CHARACTERS)}"
    if path.startswith(NETWORK_SHARE_PREFIX):
        path = path.replace("\\", "/")
    return LOCATION_PREFIX + quote(path.removeprefix("/"), safe=SAFE_PATH_CHARACTERS)


def convert_track(track: PreparedTrack) -> RekordboxTrack:
    """Convert the fields, the cues, and the grid of a track that find_skip_reason allows."""
    omissions: list[Omission] = []
    attributes = _convert_fields(track.fields, omissions)
    marks = tuple(mark for cue in track.cues if (mark := _convert_cue(cue, omissions)) is not None)
    tempos: tuple[TempoEntry, ...] = ()
    if track.grid is not None:
        tempos = build_tempo_entries(track.grid, _read_tempo(track.fields.get(FieldName.BPM, "")))
        if not tempos:
            omissions.append(_leave_out(GRID_FIELD, describe_grid(track.grid)))
    return RekordboxTrack(attributes, tempos, marks, tuple(omissions))


def _leave_out(field_name: str, source_value: str) -> Omission:
    """Return the report entry of a value that rekordbox has no place for."""
    return Omission(field_name, OmissionReason.UNSUPPORTED, source_value)


def _convert_fields(fields: Mapping[FieldName, str], omissions: list[Omission]) -> dict[str, str]:
    """Return the attributes of the approved fields, and report each value left out."""
    attributes: dict[str, str] = {}
    for field_name, raw in fields.items():
        name, value = _convert_field(field_name, raw.strip(), omissions)
        if value:
            attributes[name] = value
    return attributes


def _convert_field(field_name: FieldName, value: str, omissions: list[Omission]) -> tuple[str, str]:
    """Return the attribute of one field and its text. Empty text means no attribute."""
    if field_name in TEXT_ATTRIBUTES:
        return TEXT_ATTRIBUTES[field_name], _clean_text(field_name, value, omissions)
    if field_name in NUMBER_ATTRIBUTES:
        return NUMBER_ATTRIBUTES[field_name], _convert_number(field_name, value, omissions)
    if field_name is FieldName.KEY:
        key = parse_key_string(value)
        # Tonality holds any text, so an unknown key keeps its own spelling.
        text = format_canonical_key(*key) if key else _clean_text(field_name, value, omissions)
        return KEY_ATTRIBUTE, text
    if field_name is FieldName.BPM and _read_tempo(value) is not None:
        return TEMPO_ATTRIBUTE, _format_tempo(value)
    omissions.append(_leave_out(field_name, _printable(value)))
    return "", ""


def _convert_number(field_name: FieldName, value: str, omissions: list[Omission]) -> str:
    """Return the leading whole number, and report what follows it."""
    match = LEADING_NUMBER.match(value)
    if match is None:
        omissions.append(_leave_out(field_name, _printable(value)))
        return ""
    if value[match.end() :]:
        text = f"{_printable(value)} (rekordbox gets {match.group(1)})"
        omissions.append(_leave_out(field_name, text))
    return match.group(1)


def _read_tempo(value: str) -> float | None:
    """Return a tempo above zero, or None for any other text."""
    text = value.strip()
    tempo = float(text) if TEMPO_TEXT.fullmatch(text) else 0.0
    return tempo if tempo > 0 else None


def _format_tempo(value: str) -> str:
    """Return a tempo with two decimals at least. Further decimals stay as approved."""
    whole, _point, decimals = value.partition(".")
    return f"{int(whole)}.{decimals.ljust(2, '0')}"


def _clean_text(field_name: str, value: str, omissions: list[Omission]) -> str:
    """Return the text without the characters that XML cannot hold, and report their loss."""
    cleaned, count = INVALID_XML_TEXT.subn("", value)
    if count:
        noun = "unreadable character" if count == 1 else "unreadable characters"
        omissions.append(_leave_out(field_name, f"{count} {noun}"))
    return cleaned


def _printable(value: str) -> str:
    """Return the text for the report, with a mark for each character XML cannot hold."""
    return INVALID_XML_TEXT.sub("?", value)


def _convert_cue(cue: CuePoint, omissions: list[Omission]) -> CueMark | None:
    """Return the mark of a cue, or None for a slot that rekordbox lacks."""
    name = _clean_text(CUE_NAME_FIELD, cue.name or "", omissions)
    if cue.kind is CueKind.MEMORY:
        if cue.color is not None:
            text = f"{describe_cue(cue)} ({cue.color})"
            omissions.append(_leave_out(CUE_COLOR_FIELD, _printable(text)))
        return CueMark(name, cue.position_seconds, MEMORY_CUE_NUMBER)
    if cue.slot is None or cue.slot >= HOT_CUE_SLOT_COUNT:
        omissions.append(_leave_out(CUE_FIELD, _printable(describe_cue(cue))))
        return None
    rgb = _split_color(cue.color) if isinstance(cue.color, HotCueColor) else None
    return CueMark(name, cue.position_seconds, cue.slot, rgb)


def _split_color(color: HotCueColor) -> tuple[int, int, int]:
    """Return the red, green, and blue levels of a shade."""
    green_and_blue_bits = 2 * COLOR_CHANNEL_BITS
    return (
        color.rgb >> green_and_blue_bits & COLOR_CHANNEL_MAX,
        color.rgb >> COLOR_CHANNEL_BITS & COLOR_CHANNEL_MAX,
        color.rgb & COLOR_CHANNEL_MAX,
    )
