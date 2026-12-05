"""Checks of the full-track key rules that the euler quality review of PR 400 named."""

from __future__ import annotations

import numpy as np
import pytest

from infiniteprep.adapters.analyzers import windowed_key
from infiniteprep.adapters.analyzers.local_dsp import (
    MAJOR_PROFILE,
    PITCH_CLASSES_ORDERED,
    SEMITONES_PER_OCTAVE,
)
from infiniteprep.adapters.analyzers.windowed_key import (
    WINDOW_SEC,
    _build_chroma_bank,
    _clamped_pearson,
    _find_key_change,
    estimate_windowed_key,
    rank_key_candidates,
)
from infiniteprep.domain.enums import KeyMode, PitchClass
from infiniteprep.ui.detail_panel import format_analysis_row
from tests.fixtures.key_profile_audio import (
    SAMPLE_RATE_HZ,
    SHORT_SIGNAL_SEC,
    build_profile_signal,
)

# C2 starts the lowest chroma octave. C6 starts the highest. That octave ends at B6.
LOW_OCTAVE_MIDI_NOTE = 36
HIGH_OCTAVE_MIDI_NOTE = 84
EDGE_OCTAVE_KEYS: list[tuple[PitchClass, KeyMode]] = [
    (PitchClass.C, KeyMode.MAJOR),
    (PitchClass.A, KeyMode.MINOR),
    (PitchClass.F_SHARP, KeyMode.MAJOR),
]
# Five seconds past two full windows. That tail is shorter than half a window.
SHORT_TAIL_SEC = 2 * WINDOW_SEC + 5.0
# Fifteen seconds past two full windows. That tail is exactly half a window.
HALF_TAIL_SEC = 2 * WINDOW_SEC + WINDOW_SEC / 2
SECTION_SEC = 2 * WINDOW_SEC
# A floor above the largest possible correlation. No window clears it.
UNREACHABLE_CONFIDENCE = 1.01
# Any value works. The write itself must fail.
WRITE_PROBE_VALUE = 99.0


@pytest.mark.parametrize("base_midi_note", [LOW_OCTAVE_MIDI_NOTE, HIGH_OCTAVE_MIDI_NOTE])
@pytest.mark.parametrize(
    ("tonic", "mode"),
    EDGE_OCTAVE_KEYS,
    ids=[f"{tonic.name}-{mode.name}" for tonic, mode in EDGE_OCTAVE_KEYS],
)
def test_edge_octaves_name_reference(tonic: PitchClass, mode: KeyMode, base_midi_note: int) -> None:
    """A profile signal in the lowest or highest chroma octave names its own key."""
    signal = build_profile_signal(tonic, mode, SHORT_SIGNAL_SEC, base_midi_note=base_midi_note)

    estimate = estimate_windowed_key(signal, SAMPLE_RATE_HZ)

    assert estimate.best is not None
    assert (estimate.best.tonic, estimate.best.mode) == (tonic, mode)
    assert estimate.tentative is False


def test_short_tail_folds_into_window() -> None:
    """A tail shorter than half a window joins the window before it and casts no vote."""
    signal = build_profile_signal(PitchClass.C, KeyMode.MAJOR, SHORT_TAIL_SEC)

    estimate = estimate_windowed_key(signal, SAMPLE_RATE_HZ)

    assert estimate.track_window_count == 2
    assert estimate.window_count == 2


def test_half_tail_keeps_window() -> None:
    """A tail of at least half a window stays a window of its own."""
    signal = build_profile_signal(PitchClass.C, KeyMode.MAJOR, HALF_TAIL_SEC)

    estimate = estimate_windowed_key(signal, SAMPLE_RATE_HZ)

    assert estimate.track_window_count == 3
    assert estimate.window_count == 3


def test_short_input_counts_track_window() -> None:
    """Input too short to frame counts one track window and no analyzed window."""
    estimate = estimate_windowed_key(np.zeros(64, dtype=np.float64), SAMPLE_RATE_HZ)

    assert estimate.track_window_count == 1
    assert estimate.window_count == 0


def test_rank_keeps_raw_confidence() -> None:
    """Each candidate holds the unrounded correlation. The threshold then sees raw evidence."""
    chroma = np.linspace(1.0, 2.0, SEMITONES_PER_OCTAVE) + np.roll(
        np.array(MAJOR_PROFILE, dtype=np.float64), 3
    )

    candidates = rank_key_candidates(chroma)

    for candidate in candidates:
        if candidate.mode != KeyMode.MAJOR:
            continue
        shift = PITCH_CLASSES_ORDERED.index(candidate.tonic)
        reference = np.roll(np.array(MAJOR_PROFILE, dtype=np.float64), shift)
        assert candidate.confidence == _clamped_pearson(chroma, reference)


def test_chroma_bank_rejects_writes() -> None:
    """The chroma weight cache rejects writes. No caller can change later results."""
    bank = _build_chroma_bank(float(SAMPLE_RATE_HZ))

    assert bank.weights.flags.writeable is False
    with pytest.raises(ValueError):
        bank.weights[0, 0] = WRITE_PROBE_VALUE


def test_key_change_empty_input() -> None:
    """No windows means no votes and no key change."""
    assert _find_key_change([], (PitchClass.C, KeyMode.MAJOR)) == ()


def test_key_change_leads_with_track() -> None:
    """The warning names the displayed track key first, then the other section key."""
    first = build_profile_signal(PitchClass.C, KeyMode.MAJOR, SECTION_SEC)
    second = build_profile_signal(PitchClass.F_SHARP, KeyMode.MAJOR, SECTION_SEC)

    estimate = estimate_windowed_key(np.concatenate([first, second]), SAMPLE_RATE_HZ)

    assert estimate.best is not None
    assert len(estimate.key_change) == 2
    assert estimate.key_change[0] == (estimate.best.tonic, estimate.best.mode)
    assert set(estimate.key_change) == {
        (PitchClass.C, KeyMode.MAJOR),
        (PitchClass.F_SHARP, KeyMode.MAJOR),
    }


def test_weak_windows_still_vote(monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows below the firm confidence floor still vote. Weak sections still warn."""
    monkeypatch.setattr(windowed_key, "MIN_FIRM_KEY_CONFIDENCE", UNREACHABLE_CONFIDENCE)
    first = build_profile_signal(PitchClass.C, KeyMode.MAJOR, SECTION_SEC)
    second = build_profile_signal(PitchClass.F_SHARP, KeyMode.MAJOR, SECTION_SEC)

    estimate = estimate_windowed_key(np.concatenate([first, second]), SAMPLE_RATE_HZ)

    assert estimate.tentative is True
    assert set(estimate.key_change) == {
        (PitchClass.C, KeyMode.MAJOR),
        (PitchClass.F_SHARP, KeyMode.MAJOR),
    }


def test_detail_row_names_full_track() -> None:
    """The analysis row names the full-track mode next to the key."""
    assert (
        format_analysis_row("128.0", "8B", full_track=True)
        == "Detected: 128.0 BPM, key 8B (full track)"
    )
    assert (
        format_analysis_row("128.0", "8B", key_tentative=True, full_track=True)
        == "Detected: 128.0 BPM, key 8B (full track, tentative)"
    )
    assert format_analysis_row("128.0", "8B") == "Detected: 128.0 BPM, key 8B"
