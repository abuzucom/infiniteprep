"""Read the exported fixture tracks with the independent reader and compare them (D126).

Run from the repository root with the reader program as the only argument. Expected values come
from the prepared tracks, never from the exporter.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

from infiniteprep.domain.cue_colors import HotCueColor
from infiniteprep.domain.enums import FieldName
from infiniteprep.services.export.preparation import PreparedTrack
from infiniteprep.services.export.rekordbox_xml import render_collection
from tests.fixtures.rekordbox_tracks import EXPORTED_TRACKS, FULL_TRACK

READER_TIMEOUT_SECONDS: Final[int] = 60
LAST_HOT_CUE_SLOT: Final[int] = 7
POSITION_TOLERANCE_SECONDS: Final[float] = 0.0011
CONTROL_CHARACTERS: Final[re.Pattern[str]] = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")
# The reader must notice each of these defects, or a passing check proves nothing.
DEFECTS: Final[dict[str, Callable[[str], str]]] = {
    "doubled slash": lambda text: text.replace("localhost/music", "localhost//music"),
    "missing colors": lambda text: re.sub(r' Red="\d+" Green="\d+" Blue="\d+"', "", text),
    "wrong beat number": lambda text: text.replace('Battito="1"', 'Battito="2"'),
    "moved cue": lambda text: text.replace('Start="64.250"', 'Start="64.350"'),
    "unreadable text": lambda text: text.replace("Night EP", "Night\x01EP"),
}


def read_file(reader: Path, content: bytes, folder: Path) -> dict[str, Any] | None:
    """Return what the reader found, or None for a file it refuses."""
    library = folder / "library.xml"
    library.write_bytes(content)
    paths = folder / "paths.txt"
    paths.write_text("\n".join(map(expected_path, EXPORTED_TRACKS)), encoding="utf-8")
    result = subprocess.run(
        [str(reader), str(library), str(paths)],
        capture_output=True,
        check=False,
        timeout=READER_TIMEOUT_SECONDS,
    )
    return json.loads(result.stdout) if result.returncode == 0 else None


def expected_path(track: PreparedTrack) -> str:
    """Return the path as the reader shows it, with forward slashes for Windows."""
    is_windows = track.path[1:2] == ":" or track.path.startswith("\\\\")
    return track.path.replace("\\", "/") if is_windows else track.path


def list_expected_cues(track: PreparedTrack) -> list[tuple[float, int, str, str]]:
    """Return the time, slot, name, and color of each cue that rekordbox holds."""
    cues = []
    for cue in track.cues:
        slot = -1 if cue.slot is None else cue.slot
        if slot > LAST_HOT_CUE_SLOT:
            continue
        color = f"#{cue.color.rgb:06x}" if isinstance(cue.color, HotCueColor) else ""
        name = CONTROL_CHARACTERS.sub("", cue.name or "")
        cues.append((round(cue.position_seconds, 3), slot, name, color))
    return sorted(cues)


def list_read_cues(track: dict[str, Any]) -> list[tuple[float, int, str, str]]:
    """Return the same values of each cue that the reader found."""
    return sorted(
        (cue["time"], cue.get("slot", -1), cue.get("name", ""), cue.get("color", ""))
        for cue in track.get("cues", [])
    )


def find_grid_problem(track: PreparedTrack, markers: list[dict[str, Any]]) -> str:
    """Return how the grid differs from the beats of the track, or empty text."""
    beats = track.grid.beats if track.grid else ()
    if len(beats) == 1:
        beats = beats if FieldName.BPM in track.fields else ()
    if not beats or not markers:
        return "" if bool(beats) == bool(markers) else "a grid is missing or unexpected"
    index = 0
    for marker in markers:
        beat = beats[index]
        if abs(marker["time"] - beat.position_seconds) > POSITION_TOLERANCE_SECONDS:
            return f"beat {index} sits at {marker['time']}"
        if beat.is_downbeat != (marker.get("bar_beat", 1) == 1) and not track.has_unsure_grid:
            return f"beat {index} has the wrong place in its bar"
        index += marker.get("beats_to_next") or 0
    return ""


def find_problems(found: dict[str, Any] | None) -> list[str]:
    """Return every difference between the reader's view and the prepared tracks."""
    if found is None:
        return ["the reader refused the file"]
    problems = list(found["notes"])
    tracks = found["document"]["tracks"]
    if len(tracks) != len(EXPORTED_TRACKS):
        return [*problems, f"{len(tracks)} tracks arrived"]
    for expected, track in zip(EXPORTED_TRACKS, tracks, strict=True):
        name = expected.file_id
        if track["identity"]["path_hints"] != [expected_path(expected)]:
            problems.append(f"{name}: the path differs")
        if list_read_cues(track) != list_expected_cues(expected):
            problems.append(f"{name}: the cues differ")
        grid = track.get("analysis", {}).get("grid", {})
        problem = find_grid_problem(expected, grid.get("markers", []))
        problems.extend([f"{name}: {problem}"] if problem else [])
    return [*problems, *find_field_problems(tracks[EXPORTED_TRACKS.index(FULL_TRACK)])]


def find_field_problems(track: dict[str, Any]) -> list[str]:
    """Return each field of the full track that arrived with another value."""
    fields = FULL_TRACK.fields
    expected = {
        "title": fields[FieldName.TITLE],
        "artists": [fields[FieldName.ARTIST]],
        "remixers": [fields[FieldName.REMIXER]],
        "album": fields[FieldName.RELEASE_TITLE],
        "genres": [fields[FieldName.GENRE]],
        "label": fields[FieldName.LABEL],
        "track_number": 3,
        "disc_number": 1,
        "year": 2024,
    }
    metadata = track["metadata"]
    problems = [
        f"full: {name} differs" for name in expected if metadata.get(name) != expected[name]
    ]
    if track["analysis"]["key"]["value"] != "A:minor":
        problems.append("full: the key differs")
    return problems


def main(arguments: list[str]) -> int:
    """Check the export and the planted defects. Return 0 when the reader agrees."""
    if len(arguments) != 1:
        print("Pass the path of the reader program.", file=sys.stderr)
        return 2
    reader = Path(arguments[0]).resolve()
    content = render_collection(EXPORTED_TRACKS)
    with tempfile.TemporaryDirectory() as folder_name:
        folder = Path(folder_name)
        problems = find_problems(read_file(reader, content, folder))
        for defect, damage in DEFECTS.items():
            damaged = damage(content.decode("utf-8")).encode("utf-8")
            if damaged == content or not find_problems(read_file(reader, damaged, folder)):
                problems.append(f"the reader missed a planted defect: {defect}")
    for problem in problems:
        print(problem, file=sys.stderr)
    if not problems:
        print(f"The reader agrees on {len(EXPORTED_TRACKS)} tracks.")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
