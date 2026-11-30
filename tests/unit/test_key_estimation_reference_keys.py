"""Reference checks of estimate_key_from_chroma for all 24 major and minor keys.

Each signal holds one sine per pitch class. The sine amplitudes follow the
Krumhansl-Kessler profile rotated to the tonic. The folded chroma then matches that
profile. The estimate must name the tonic and the mode of the reference key.
"""

from __future__ import annotations

import numpy as np
import pytest

from infiniteprep.adapters.analyzers.local_dsp import (
    MAJOR_PROFILE,
    MINOR_PROFILE,
    PITCH_CLASSES_ORDERED,
    SEMITONES_PER_OCTAVE,
    estimate_key_from_chroma,
)
from infiniteprep.domain.enums import KeyMode, PitchClass

SAMPLE_RATE_HZ = 22_050
SIGNAL_SECONDS = 2.0
# MIDI note 60 is middle C. One octave from there sits inside the chroma band.
BASE_MIDI_NOTE = 60
A4_MIDI_NOTE = 69
A4_FREQUENCY_HZ = 440.0
# The sum of all sine amplitudes stays below full scale.
PEAK_AMPLITUDE = 0.9
# An exact profile match correlates near 1. That correlation maps to a strength near 1.
MIN_REFERENCE_STRENGTH = 0.9

REFERENCE_MODES: tuple[KeyMode, ...] = (KeyMode.MAJOR, KeyMode.MINOR)
REFERENCE_KEYS: list[tuple[PitchClass, KeyMode]] = [
    (tonic, mode) for mode in REFERENCE_MODES for tonic in PITCH_CLASSES_ORDERED
]


def _profile_for(mode: KeyMode) -> np.ndarray:
    """Return the Krumhansl-Kessler profile of one mode as an array."""
    profile = MAJOR_PROFILE if mode == KeyMode.MAJOR else MINOR_PROFILE
    return np.array(profile, dtype=np.float64)


def _pitch_class_frequency(pitch_class_index: int) -> float:
    """Return the equal-tempered frequency of one pitch class in the octave above middle C."""
    midi_note = BASE_MIDI_NOTE + pitch_class_index
    return A4_FREQUENCY_HZ * 2.0 ** ((midi_note - A4_MIDI_NOTE) / SEMITONES_PER_OCTAVE)


def build_reference_signal(tonic: PitchClass, mode: KeyMode) -> np.ndarray:
    """Return a mono signal with the chroma of the mode profile rotated to tonic.

    The estimator compares chroma bin (index + shift) with profile index, where the
    shift is the tonic index. Rolling the profile by the shift places profile index 0
    on the tonic bin.
    """
    shift = PITCH_CLASSES_ORDERED.index(tonic)
    amplitudes = np.roll(_profile_for(mode), shift)
    amplitudes = amplitudes * (PEAK_AMPLITUDE / float(np.sum(amplitudes)))
    sample_times = np.arange(round(SAMPLE_RATE_HZ * SIGNAL_SECONDS)) / SAMPLE_RATE_HZ
    signal = np.zeros(sample_times.size, dtype=np.float64)
    for pitch_class_index in range(SEMITONES_PER_OCTAVE):
        frequency = _pitch_class_frequency(pitch_class_index)
        signal += amplitudes[pitch_class_index] * np.sin(2.0 * np.pi * frequency * sample_times)
    return signal


@pytest.mark.parametrize(
    ("tonic", "mode"),
    REFERENCE_KEYS,
    ids=[f"{tonic.name}-{mode.name}" for tonic, mode in REFERENCE_KEYS],
)
def test_reference_key_names_tonic_mode(tonic: PitchClass, mode: KeyMode) -> None:
    """A signal built from a rotated profile yields that tonic and that mode."""
    signal = build_reference_signal(tonic, mode)

    estimated_tonic, estimated_mode, strength = estimate_key_from_chroma(signal, SAMPLE_RATE_HZ)

    assert (estimated_tonic, estimated_mode) == (tonic, mode)
    assert strength >= MIN_REFERENCE_STRENGTH


def test_reference_keys_cover_all_24() -> None:
    """The reference set holds every tonic once in each mode."""
    assert len(set(REFERENCE_KEYS)) == SEMITONES_PER_OCTAVE * len(REFERENCE_MODES)
