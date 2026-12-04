"""Checks of the full-track windowed key estimate on generated tonal signals.

Each tonal signal holds one sine per pitch class. The sine amplitudes follow the
Krumhansl-Kessler profile rotated to the tonic, so the reference key is known.
"""

from __future__ import annotations

import numpy as np
import pytest

from infiniteprep.adapters.analyzers.local_dsp import (
    MAJOR_PROFILE,
    MINOR_PROFILE,
    PITCH_CLASSES_ORDERED,
    SEMITONES_PER_OCTAVE,
)
from infiniteprep.adapters.analyzers.windowed_key import (
    ALTERNATIVE_COUNT,
    MIN_FIRM_KEY_CONFIDENCE,
    WINDOW_SEC,
    estimate_windowed_key,
)
from infiniteprep.domain.enums import KeyMode, PitchClass
from tests.fixtures.synthetic_audio import synthesize_noise, synthesize_tone

SAMPLE_RATE_HZ = 22_050
SHORT_SIGNAL_SEC = 3.0
# MIDI note 60 is middle C. One octave from there sits inside the chroma band.
BASE_MIDI_NOTE = 60
A4_MIDI_NOTE = 69
A4_FREQUENCY_HZ = 440.0
# The sum of all sine amplitudes stays below full scale.
PEAK_AMPLITUDE = 0.9
# An exact profile match correlates near 1.
MIN_REFERENCE_CONFIDENCE = 0.9

REFERENCE_MODES: tuple[KeyMode, ...] = (KeyMode.MAJOR, KeyMode.MINOR)
REFERENCE_KEYS: list[tuple[PitchClass, KeyMode]] = [
    (tonic, mode) for mode in REFERENCE_MODES for tonic in PITCH_CLASSES_ORDERED
]


def build_profile_signal(tonic: PitchClass, mode: KeyMode, duration_sec: float) -> np.ndarray:
    """Return a mono signal whose pitch class levels follow the mode profile at tonic."""
    profile = MAJOR_PROFILE if mode == KeyMode.MAJOR else MINOR_PROFILE
    amplitudes = np.roll(np.array(profile, dtype=np.float64), PITCH_CLASSES_ORDERED.index(tonic))
    amplitudes = amplitudes * (PEAK_AMPLITUDE / float(np.sum(amplitudes)))
    signal = np.zeros(round(SAMPLE_RATE_HZ * duration_sec), dtype=np.float64)
    for pitch_class_index in range(SEMITONES_PER_OCTAVE):
        midi_note = BASE_MIDI_NOTE + pitch_class_index
        frequency = A4_FREQUENCY_HZ * 2.0 ** ((midi_note - A4_MIDI_NOTE) / SEMITONES_PER_OCTAVE)
        signal += synthesize_tone(
            frequency,
            duration_sec=duration_sec,
            sample_rate=SAMPLE_RATE_HZ,
            amplitude=float(amplitudes[pitch_class_index]),
        )
    return signal


@pytest.mark.parametrize(
    ("tonic", "mode"),
    REFERENCE_KEYS,
    ids=[f"{tonic.name}-{mode.name}" for tonic, mode in REFERENCE_KEYS],
)
def test_windowed_key_names_reference(tonic: PitchClass, mode: KeyMode) -> None:
    """A profile signal yields its tonic and mode as a firm candidate."""
    signal = build_profile_signal(tonic, mode, SHORT_SIGNAL_SEC)

    estimate = estimate_windowed_key(signal, SAMPLE_RATE_HZ)

    assert estimate.best is not None
    assert (estimate.best.tonic, estimate.best.mode) == (tonic, mode)
    assert estimate.best.confidence >= MIN_REFERENCE_CONFIDENCE
    assert estimate.tentative is False
    assert estimate.key_change == ()


def test_windowed_key_ranks_alternatives() -> None:
    """The alternatives hold the next candidates in falling confidence order."""
    signal = build_profile_signal(PitchClass.C, KeyMode.MAJOR, SHORT_SIGNAL_SEC)

    estimate = estimate_windowed_key(signal, SAMPLE_RATE_HZ)

    assert estimate.best is not None
    confidences = [candidate.confidence for candidate in estimate.alternatives]
    assert len(confidences) == ALTERNATIVE_COUNT
    assert confidences == sorted(confidences, reverse=True)
    assert confidences[0] <= estimate.best.confidence
    assert (PitchClass.C, KeyMode.MAJOR) not in [
        (candidate.tonic, candidate.mode) for candidate in estimate.alternatives
    ]


def test_windowed_key_silence_yields_none() -> None:
    """Silence carries no pitch, so the estimate names no key."""
    silence = np.zeros(round(SAMPLE_RATE_HZ * SHORT_SIGNAL_SEC), dtype=np.float64)

    estimate = estimate_windowed_key(silence, SAMPLE_RATE_HZ)

    assert estimate.best is None
    assert estimate.tentative is False


def test_windowed_key_noise_stays_tentative() -> None:
    """Noise carries weak tonal evidence, so a named key is only tentative."""
    noise = synthesize_noise(duration_sec=SHORT_SIGNAL_SEC, sample_rate=SAMPLE_RATE_HZ, seed=7)

    estimate = estimate_windowed_key(noise.astype(np.float64), SAMPLE_RATE_HZ)

    assert estimate.best is None or estimate.tentative is True
    assert estimate.best is None or estimate.best.confidence < MIN_FIRM_KEY_CONFIDENCE


def test_windowed_key_reports_section_change() -> None:
    """Two long sections in distant keys raise the key change with both keys."""
    section_sec = 2 * WINDOW_SEC
    first = build_profile_signal(PitchClass.C, KeyMode.MAJOR, section_sec)
    second = build_profile_signal(PitchClass.F_SHARP, KeyMode.MAJOR, section_sec)

    estimate = estimate_windowed_key(np.concatenate([first, second]), SAMPLE_RATE_HZ)

    assert set(estimate.key_change) == {
        (PitchClass.C, KeyMode.MAJOR),
        (PitchClass.F_SHARP, KeyMode.MAJOR),
    }
    assert estimate.window_count == 4


def test_windowed_key_ignores_short_input() -> None:
    """A signal shorter than one analysis frame names no key and raises nothing."""
    estimate = estimate_windowed_key(np.zeros(64, dtype=np.float64), SAMPLE_RATE_HZ)

    assert estimate.best is None
    assert estimate.window_count == 0
