"""Tracks that cover every approved field and every omission of the rekordbox export (D205)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final

from infiniteprep.domain.cue_colors import CueColor, HotCueColor
from infiniteprep.domain.enums import (
    AudioFormat,
    BeatGridSource,
    BeatGridState,
    CueKind,
    FieldName,
)
from infiniteprep.domain.models import BeatGrid, BeatMarker, CuePoint
from infiniteprep.services.export.preparation import (
    CUE_FIELD,
    GRID_FIELD,
    Omission,
    OmissionReason,
    PreparedTrack,
)

ALL_FIELDS: Final[Mapping[FieldName, str]] = {
    FieldName.ARTIST: "Bj\u00f6rk & <Friends>",
    FieldName.TITLE: "Say \"yes\" or 'no' \u65e5\u672c \U0001f600",
    FieldName.MIX_NAME: "Extended Mix",
    FieldName.REMIXER: "Bo Example",
    FieldName.RELEASE_TITLE: "Night EP",
    FieldName.LABEL: "Example Records",
    FieldName.CATALOG_NUMBER: "EX001",
    FieldName.TRACK_NUMBER: "3/12",
    FieldName.DISC_NUMBER: "1",
    FieldName.VINYL_POSITION: "A1",
    FieldName.GENRE: "House",
    FieldName.STYLE: "Deep House",
    FieldName.BPM: "128",
    FieldName.KEY: "8A",
    FieldName.YEAR: "2024-05-01",
    FieldName.ACOUSTID_ID: "acoustid",
    FieldName.MB_RECORDING_ID: "recording",
    FieldName.MB_RELEASE_ID: "release",
    FieldName.DISCOGS_RELEASE_ID: "discogs",
}


def make_track(
    name: str,
    path: str = "",
    *,
    fields: Mapping[FieldName, str] | None = None,
    audio_format: AudioFormat = AudioFormat.WAV,
    duration: float | None = 300.4,
    cues: tuple[CuePoint, ...] = (),
    grid: BeatGrid | None = None,
    held_back: tuple[Omission, ...] = (),
) -> PreparedTrack:
    """Return one prepared track. Its title is the name without other fields."""
    return PreparedTrack(
        file_id=name,
        path=path or f"/music/{name}.wav",
        audio_format=audio_format,
        duration=duration,
        fields={FieldName.TITLE: name} if fields is None else fields,
        cues=cues,
        grid=grid,
        held_back=held_back,
    )


def make_hot_cue(slot: int, seconds: float, name: str | None = None, color: int = 0) -> CuePoint:
    """Return a hot cue. Color 0 means no color."""
    shade = HotCueColor(color) if color else None
    return CuePoint(f"hot-{slot}", seconds, CueKind.HOT, slot, name, shade)


def make_grid(
    stretches: Sequence[tuple[float, float, int]],
    *,
    downbeats: Sequence[int] = (0,),
    beats_per_bar: int = 4,
    unsure: bool = False,
) -> BeatGrid:
    """Return a grid from stretches of start, tempo, and beat count.

    downbeats names the beats where a bar starts out of turn. Every bar after one follows it.
    """
    positions = [
        start + number * 60 / bpm for start, bpm, count in stretches for number in range(count)
    ]
    beats = []
    bar_start: int | None = None
    for index, position in enumerate(positions):
        bar_start = index if index in downbeats else bar_start
        is_downbeat = bar_start is not None and (index - bar_start) % beats_per_bar == 0
        beats.append(BeatMarker(position, is_downbeat))
    return BeatGrid(
        "grid",
        BeatGridState.SAVED,
        BeatGridSource.MANUAL,
        tuple(beats),
        beats_per_bar=beats_per_bar,
        unsure=unsure,
    )


FULL_TRACK: Final[PreparedTrack] = make_track(
    "full",
    "/music/Bj\u00f6rk/100% #1 & co?.mp3",
    fields=ALL_FIELDS,
    audio_format=AudioFormat.MP3,
    cues=(
        CuePoint("memory-1", 0.5, name="Intro"),
        CuePoint("memory-2", 1.5, color=CueColor.PINK),
        make_hot_cue(0, 0.5, "Start", 9),
        make_hot_cue(1, 32.0004),
        make_hot_cue(7, 64.25, "Drop", 62),
    ),
    grid=make_grid([(0.5, 128, 600)]),
)
EXPORTED_TRACKS: Final[tuple[PreparedTrack, ...]] = (
    FULL_TRACK,
    make_track("windows", "C:\\Music\\Dir (x)\\a+b=c.aiff", audio_format=AudioFormat.AIFF),
    make_track("share", "\\\\server\\music\\a b.wav"),
    make_track("far-slots", cues=(make_hot_cue(8, 1, "Ninth"), make_hot_cue(99, 2))),
    make_track("tempo-change", grid=make_grid([(0.1, 120, 64), (32.1, 90, 64)])),
    make_track("drift", grid=make_grid([(0.1, 127.9963, 768)])),
    make_track("waltz", grid=make_grid([(0.2, 90, 60)], downbeats=(2,), beats_per_bar=3)),
    make_track("early-bar", grid=make_grid([(0.2, 100, 41)], downbeats=(0, 18, 40))),
    make_track("no-downbeat", grid=make_grid([(0.2, 100, 40)], downbeats=(), unsure=True)),
    make_track("one-beat", fields={FieldName.BPM: "124.5"}, grid=make_grid([(0.2, 100, 1)])),
    make_track("one-beat-no-tempo", grid=make_grid([(0.2, 100, 1)])),
    make_track(
        "control-characters",
        fields={FieldName.TITLE: "bad\x00\x0bname", FieldName.ARTIST: "line\nbreak"},
        cues=(CuePoint("memory", 1, name="cue\x1f"),),
    ),
    make_track(
        "odd-numbers",
        fields={
            FieldName.TITLE: "odd",
            FieldName.TRACK_NUMBER: "A1",
            FieldName.DISC_NUMBER: "0",
            FieldName.YEAR: "late 90s",
            FieldName.BPM: "fast",
            FieldName.KEY: "atonal",
        },
    ),
    make_track("no-fields", fields={}),
    make_track(
        "held-back",
        held_back=(
            Omission(CUE_FIELD, OmissionReason.NOT_REVIEWED, "Memory cue at 0:01.000"),
            Omission(GRID_FIELD, OmissionReason.ESTIMATED_GRID, "3 beats, 4 per bar"),
        ),
    ),
)
SKIPPED_TRACKS: Final[tuple[PreparedTrack, ...]] = (
    make_track("no-duration", duration=None),
    make_track("surrogate", "/music/\udcff.wav"),
    make_track("line-break", "/music/a\nb.wav"),
    make_track("ogg", "/music/a.ogg", audio_format=AudioFormat.OGG),
)
