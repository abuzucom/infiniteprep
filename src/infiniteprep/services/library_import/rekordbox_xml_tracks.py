"""Turn the TRACK elements of a rekordbox XML file into the neutral model (IMPORT-2).

The attribute names follow the vendor list at
https://cdn.rekordbox.com/files/20200410160904/xml_format_list.pdf, accessed 2027-01-01.
The list names no Hot Cue Auto Load, no My Tag, and no cue color. Files from rekordbox 6
and 7 carry the color of a cue as Red, Green, and Blue, and can carry My Tags inside
Comments. Both forms are observed.

Every value is untrusted. A value the app cannot use travels as a pending value, so the
import reports it.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final
from urllib.parse import unquote

from infiniteprep.domain.cue_colors import (
    HOT_CUE_COLOR_COUNT,
    CueColor,
    HotCueColor,
    read_cue_color,
)
from infiniteprep.domain.enums import (
    CueKind,
    CueSource,
    FieldName,
    format_canonical_key,
    parse_key_string,
)
from infiniteprep.domain.models import CuePoint
from infiniteprep.services.library_import.m3u_reader import CONTROL_CHARACTERS
from infiniteprep.services.library_import.models import (
    ImportedPendingValue,
    ImportedTrack,
    ImportedValue,
    TempoMarker,
)
from infiniteprep.services.library_import.path_mapping import PathStyle, detect_path_style

Attributes = Mapping[str, str]

TEXT_FIELDS: Final[dict[str, FieldName]] = {
    "Name": FieldName.TITLE,
    "Artist": FieldName.ARTIST,
    "Mix": FieldName.MIX_NAME,
    "Remixer": FieldName.REMIXER,
    "Album": FieldName.RELEASE_TITLE,
    "Label": FieldName.LABEL,
    "Genre": FieldName.GENRE,
}
# rekordbox writes 0 for a number it does not hold.
NUMBER_FIELDS: Final[dict[str, FieldName]] = {
    "TrackNumber": FieldName.TRACK_NUMBER,
    "DiscNumber": FieldName.DISC_NUMBER,
    "Year": FieldName.YEAR,
}
UNSUPPORTED_FIELDS: Final[dict[str, str]] = {
    "Composer": "composer",
    "Grouping": "grouping",
    "DateModified": "date_modified",
    "DateAdded": "date_added",
    "Comments": "comments",
    "PlayCount": "play_count",
    "LastPlayed": "last_played",
    "Rating": "rating",
    "Colour": "track_color",
}
# The app reads these facts from the audio file itself. TrackID only links playlists.
FILE_FACT_ATTRIBUTES: Final[frozenset[str]] = frozenset(
    {"TrackID", "Location", "Kind", "Size", "TotalTime", "BitRate", "SampleRate"}
)
BPM_ATTRIBUTE: Final[str] = "AverageBpm"
KEY_ATTRIBUTE: Final[str] = "Tonality"
HANDLED_ATTRIBUTES: Final[frozenset[str]] = (
    FILE_FACT_ATTRIBUTES
    | TEXT_FIELDS.keys()
    | NUMBER_FIELDS.keys()
    | UNSUPPORTED_FIELDS.keys()
    | {BPM_ATTRIBUTE, KEY_ATTRIBUTE}
)
MAX_REPORTED_NAME_LENGTH: Final[int] = 64

CUE_MARK_TYPE: Final[str] = "0"
# The app stores no loop, fade, or load point.
UNSUPPORTED_MARK_TYPES: Final[dict[str, str]] = {
    "1": "fade_in",
    "2": "fade_out",
    "3": "load",
    "4": "loop",
}
MEMORY_CUE_NUMBER: Final[int] = -1
# The app letters the pads from A to Z. Pad A has the number 0.
LAST_HOT_CUE_NUMBER: Final[int] = 25
# No track reaches this tempo. A higher value would fill the library with false beats.
MAX_BPM: Final[float] = 1_000.0
MAX_COLOR_CHANNEL: Final[int] = 255
MEMORY_COLOR_IDS: Final[dict[int, int]] = {color.rgb: color.rekordbox_id for color in CueColor}
HOT_COLOR_IDS: Final[dict[int, int]] = {
    HotCueColor(code).rgb: code for code in range(1, HOT_CUE_COLOR_COUNT + 1)
}

NUMBER_PATTERN: Final[re.Pattern[str]] = re.compile(r"[0-9]{1,15}(?:\.[0-9]{1,15})?", re.ASCII)
INTEGER_PATTERN: Final[re.Pattern[str]] = re.compile(r"-?[0-9]{1,9}", re.ASCII)
METER_PATTERN: Final[re.Pattern[str]] = re.compile(r"([0-9]{1,2})/[0-9]{1,2}", re.ASCII)
# rekordbox can add the My Tags of a track to its comment as /* Tag / Tag */.
MY_TAG_OPENING: Final[str] = "/*"
MY_TAG_CLOSING: Final[str] = "*/"
MY_TAG_SEPARATOR: Final[str] = " / "

FILE_URL_PREFIX: Final[str] = "file://localhost/"
EMPTY_HOST_PREFIX: Final[str] = "file:///"


class LocationError(ValueError):
    """Raised when a Location names no local file the import can look up."""


@dataclass
class OpenTrack:
    """Hold one TRACK element and its children until the element ends."""

    attributes: Attributes
    tempos: list[Attributes] = field(default_factory=list)
    marks: list[Attributes] = field(default_factory=list)


def read_location(location: str) -> str:
    """Return the local path that a Location names.

    A network share is refused. Resolving one on Windows connects to the named host and can
    send the credentials of the user there.
    """
    lowered = location.casefold()
    prefix = next(
        (item for item in (FILE_URL_PREFIX, EMPTY_HOST_PREFIX) if lowered.startswith(item)), None
    )
    if prefix is None:
        raise LocationError(
            "the location is a network share, a stream, or not a file on this computer"
            if location.strip()
            else "the library names no file location"
        )
    try:
        path = unquote(location[len(prefix) - 1 :], errors="strict")
    except UnicodeDecodeError as exc:
        raise LocationError("the file location is not UTF-8 text") from exc
    if not path.strip("/"):
        raise LocationError("the library names no file location")
    if not CONTROL_CHARACTERS.isdisjoint(path):
        raise LocationError("the file location holds a control character")
    if path[1] in "/\\":
        raise LocationError("the file sits on a network share")
    # /C:/Music names the drive path C:/Music.
    return path[1:] if detect_path_style(path[1:]) is PathStyle.WINDOWS else path


def build_track(source_path: str, track: OpenTrack) -> ImportedTrack:
    """Return the neutral track of one TRACK element."""
    values, pending = _read_fields(track.attributes)
    cues, left_out_marks = _read_cues(track.marks)
    markers, left_out_tempos = _read_grid(track.tempos)
    return ImportedTrack(
        source_path=source_path,
        values=tuple(values),
        pending=tuple(
            ImportedPendingValue(name, {**payload, "source_path": source_path})
            for name, payload in (*pending, *left_out_marks, *left_out_tempos)
        ),
        cues=cues,
        tempo_markers=markers,
    )


Pending = list[tuple[str, dict[str, Any]]]


def _read_fields(attributes: Attributes) -> tuple[list[ImportedValue], Pending]:
    """Return the stored values and the pending values of the track attributes."""
    values: list[ImportedValue] = []
    pending: Pending = []
    for name, raw in attributes.items():
        text = raw.strip()
        if not text or name in FILE_FACT_ATTRIBUTES:
            continue
        if name in TEXT_FIELDS:
            values.append(ImportedValue(TEXT_FIELDS[name].value, text))
        elif name in HANDLED_ATTRIBUTES:
            _read_special_field(name, text, values, pending)
        else:
            pending.append((name[:MAX_REPORTED_NAME_LENGTH], {"value": text}))
    return values, pending


def _read_special_field(
    name: str, text: str, values: list[ImportedValue], pending: Pending
) -> None:
    """Add one number, tempo, key, or unsupported value to the list it belongs to."""
    if name in UNSUPPORTED_FIELDS:
        if name in {"PlayCount", "Rating"} and text == "0":
            return
        pending.append((UNSUPPORTED_FIELDS[name], {"value": text}))
        tags = _read_my_tags(text) if name == "Comments" else []
        if tags:
            pending.append(("my_tags", {"tags": tags}))
        return
    if name == KEY_ATTRIBUTE:
        field_name = FieldName.KEY.value
        key = parse_key_string(text)
        stored = format_canonical_key(*key) if key is not None else None
    elif name == BPM_ATTRIBUTE:
        field_name = FieldName.BPM.value
        bpm = _read_number(text)
        # The analyzer writes one decimal at least, so equal tempos compare as equal text.
        stored = str(bpm) if bpm is not None else None
    else:
        field_name = NUMBER_FIELDS[name].value
        number = _read_integer(text)
        stored = str(number) if number is not None and number >= 0 else None
    if stored is None:
        pending.append((field_name, {"value": text}))
    elif stored not in {"0", "0.0"}:
        values.append(ImportedValue(field_name, stored))


def _read_my_tags(comment: str) -> list[str]:
    """Return the My Tags that rekordbox added to a comment."""
    _before, opening, rest = comment.partition(MY_TAG_OPENING)
    inside, closing, _after = rest.partition(MY_TAG_CLOSING)
    if not opening or not closing:
        return []
    return [tag.strip() for tag in inside.split(MY_TAG_SEPARATOR) if tag.strip()]


def _read_cues(marks: list[Attributes]) -> tuple[tuple[CuePoint, ...], Pending]:
    """Return the cues of a track, and each kind of mark the app cannot hold."""
    cues: list[CuePoint] = []
    slots: set[int] = set()
    left_out: dict[str, list[dict[str, str]]] = {}
    for number, mark in enumerate(marks, start=1):
        mark_type = mark.get("Type", "")
        if mark_type in UNSUPPORTED_MARK_TYPES:
            left_out.setdefault(UNSUPPORTED_MARK_TYPES[mark_type], []).append(dict(mark))
            continue
        cue = _read_cue(f"rekordbox-{number}", mark) if mark_type == CUE_MARK_TYPE else None
        if cue is None or cue.slot in slots:
            left_out.setdefault("unreadable_cue", []).append(dict(mark))
            continue
        if cue.slot is not None:
            slots.add(cue.slot)
        if cue.color is None and "Red" in mark:
            left_out.setdefault("cue_color", []).append(dict(mark))
        cues.append(cue)
    return tuple(cues), [(name, {"marks": items}) for name, items in left_out.items()]


def _read_cue(cue_id: str, mark: Attributes) -> CuePoint | None:
    """Return one cue, or None when no player can hold it."""
    position = _read_number(mark.get("Start", ""))
    number = _read_integer(mark.get("Num", ""))
    if position is None or number is None or number > LAST_HOT_CUE_NUMBER:
        return None
    kind = CueKind.MEMORY if number == MEMORY_CUE_NUMBER else CueKind.HOT
    try:
        return CuePoint(
            id=cue_id,
            position_seconds=position,
            kind=kind,
            slot=None if kind is CueKind.MEMORY else number,
            name=mark.get("Name", "").strip() or None,
            color=read_cue_color(kind, _read_color_id(kind, mark)),
            source=CueSource.IMPORTED,
        )
    except ValueError:
        return None


def _read_color_id(kind: CueKind, mark: Attributes) -> int | None:
    """Return the ID of the palette color with the exact RGB value, or None."""
    rgb = 0
    for channel in ("Red", "Green", "Blue"):
        level = _read_integer(mark.get(channel, ""))
        if level is None or not 0 <= level <= MAX_COLOR_CHANNEL:
            return None
        rgb = rgb * (MAX_COLOR_CHANNEL + 1) + level
    palette = MEMORY_COLOR_IDS if kind is CueKind.MEMORY else HOT_COLOR_IDS
    return palette.get(rgb)


def _read_grid(tempos: list[Attributes]) -> tuple[tuple[TempoMarker, ...], Pending]:
    """Return the tempo markers of a track, and the markers no grid can use."""
    markers: list[TempoMarker] = []
    unreadable: list[dict[str, str]] = []
    for tempo in tempos:
        marker = _read_marker(tempo)
        if marker is None:
            unreadable.append(dict(tempo))
        else:
            markers.append(marker)
    left_out: Pending = [("unreadable_beat_marker", {"markers": unreadable})] if unreadable else []
    return tuple(markers), left_out


def _read_marker(tempo: Attributes) -> TempoMarker | None:
    """Return one tempo marker, or None when it is damaged."""
    start = _read_number(tempo.get("Inizio", ""))
    bpm = _read_number(tempo.get("Bpm", ""))
    meter = METER_PATTERN.fullmatch(tempo.get("Metro", ""))
    beat = _read_integer(tempo.get("Battito", ""))
    if start is None or not bpm or bpm > MAX_BPM or meter is None or beat is None:
        return None
    beats_per_bar = int(meter.group(1))
    if not 1 <= beat <= beats_per_bar:
        return None
    return TempoMarker(start, bpm, beats_per_bar, beat)


def _read_number(text: str) -> float | None:
    """Return a plain decimal number from zero up, or None for any other text."""
    cleaned = text.strip()
    if not NUMBER_PATTERN.fullmatch(cleaned):
        return None
    number = float(cleaned)
    return number if math.isfinite(number) else None


def _read_integer(text: str) -> int | None:
    """Return a whole number, or None for any other text."""
    cleaned = text.strip()
    return int(cleaned) if INTEGER_PATTERN.fullmatch(cleaned) else None
