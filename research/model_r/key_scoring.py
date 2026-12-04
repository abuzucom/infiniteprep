"""Key label parsing and MIREX key scoring for the MODEL-R research run (issue 174).

The weights follow the MIREX audio key detection task. An exact match scores 1.0, a
perfect fifth 0.5, a relative key 0.3, and a parallel key 0.2. Published tables disagree
on the fifth. Some count only an estimate a fifth above the reference. Current MIREX
practice counts both directions. The summary reports both variants.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import NamedTuple

SEMITONES_PER_OCTAVE = 12
FIFTH_SEMITONES = 7
RELATIVE_MINOR_SEMITONES = 9
RELATIVE_MAJOR_SEMITONES = 3

EXACT_SCORE = 1.0
FIFTH_SCORE = 0.5
RELATIVE_SCORE = 0.3
PARALLEL_SCORE = 0.2

PERCENT = 100.0
MODES = ("major", "minor")
LABEL_WORD_COUNT = 2

TONIC_SEMITONES = {
    "c": 0,
    "c#": 1,
    "db": 1,
    "d": 2,
    "d#": 3,
    "eb": 3,
    "e": 4,
    "f": 5,
    "f#": 6,
    "gb": 6,
    "g": 7,
    "g#": 8,
    "ab": 8,
    "a": 9,
    "a#": 10,
    "bb": 10,
    "b": 11,
}


class KeyLabel(NamedTuple):
    """A key as a tonic pitch class (C is 0) and a mode from MODES."""

    tonic: int
    mode: str


def parse_key_label(text: str) -> KeyLabel:
    """Parse a label such as "Eb minor". Raise ValueError for any other shape."""
    words = text.strip().lower().split()
    if len(words) != LABEL_WORD_COUNT:
        raise ValueError(f"Key label {text.strip()!r} needs one tonic and one mode.")
    tonic_name, mode = words
    if tonic_name not in TONIC_SEMITONES or mode not in MODES:
        raise ValueError(f"Key label {text.strip()!r} has an unknown tonic or mode.")
    return KeyLabel(TONIC_SEMITONES[tonic_name], mode)


def score_key_estimate(
    reference: KeyLabel,
    estimate: KeyLabel | None,
    allow_descending_fifths: bool = False,
) -> float:
    """Return the MIREX weight of one estimate against its reference key."""
    if estimate is None:
        return 0.0
    if estimate == reference:
        return EXACT_SCORE
    interval_up = (estimate.tonic - reference.tonic) % SEMITONES_PER_OCTAVE
    if estimate.mode == reference.mode:
        return _score_same_mode(interval_up, allow_descending_fifths)
    if interval_up == 0:
        return PARALLEL_SCORE
    relative_interval = (
        RELATIVE_MINOR_SEMITONES if reference.mode == "major" else RELATIVE_MAJOR_SEMITONES
    )
    return RELATIVE_SCORE if interval_up == relative_interval else 0.0


def _score_same_mode(interval_up: int, allow_descending_fifths: bool) -> float:
    """Score a wrong tonic in the right mode. Only a fifth earns credit."""
    if interval_up == FIFTH_SEMITONES:
        return FIFTH_SCORE
    descending_fifth = SEMITONES_PER_OCTAVE - FIFTH_SEMITONES
    if allow_descending_fifths and interval_up == descending_fifth:
        return FIFTH_SCORE
    return 0.0


def summarize_key_scores(
    pairs: Iterable[tuple[KeyLabel, KeyLabel | None]],
) -> dict[str, float | int]:
    """Aggregate (reference, estimate) pairs into accuracy and both weighted scores."""
    scored = list(pairs)
    track_count = len(scored)
    if track_count == 0:
        return {
            "tracks": 0,
            "accuracy_percent": 0.0,
            "weighted_ascending_fifths": 0.0,
            "weighted_both_fifths": 0.0,
        }
    exact = sum(1 for reference, estimate in scored if estimate == reference)
    ascending = sum(score_key_estimate(reference, estimate) for reference, estimate in scored)
    both = sum(
        score_key_estimate(reference, estimate, allow_descending_fifths=True)
        for reference, estimate in scored
    )
    return {
        "tracks": track_count,
        "accuracy_percent": PERCENT * exact / track_count,
        "weighted_ascending_fifths": PERCENT * ascending / track_count,
        "weighted_both_fifths": PERCENT * both / track_count,
    }
