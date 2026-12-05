"""Tonal test signals with pitch class levels from one Krumhansl-Kessler key profile.

Each signal holds one sine per pitch class. The sine amplitudes follow the profile of the
mode rotated to the tonic. The tonic and the mode name the reference key of the signal.
"""

from __future__ import annotations

from typing import Final

import numpy as np

from infiniteprep.adapters.analyzers.local_dsp import (
    MAJOR_PROFILE,
    MINOR_PROFILE,
    PITCH_CLASSES_ORDERED,
    SEMITONES_PER_OCTAVE,
)
from infiniteprep.domain.enums import KeyMode, PitchClass
from tests.fixtures.synthetic_audio import synthesize_tone

SAMPLE_RATE_HZ: Final[int] = 22_050
SHORT_SIGNAL_SEC: Final[float] = 3.0
# MIDI note 60 is middle C. One octave from there sits inside the chroma band.
MIDDLE_C_MIDI_NOTE: Final[int] = 60
A4_MIDI_NOTE: Final[int] = 69
A4_FREQUENCY_HZ: Final[float] = 440.0
# Equal temperament doubles the frequency once per octave.
OCTAVE_FREQUENCY_RATIO: Final[float] = 2.0
# The sum of all sine amplitudes stays below full scale.
PEAK_AMPLITUDE: Final[float] = 0.9


def midi_note_frequency(midi_note: int) -> float:
    """Return the equal-temperament frequency of a MIDI note in Hz."""
    semitones_from_a4 = (midi_note - A4_MIDI_NOTE) / SEMITONES_PER_OCTAVE
    return A4_FREQUENCY_HZ * OCTAVE_FREQUENCY_RATIO**semitones_from_a4


def build_profile_signal(
    tonic: PitchClass,
    mode: KeyMode,
    duration_sec: float,
    *,
    base_midi_note: int = MIDDLE_C_MIDI_NOTE,
) -> np.ndarray:
    """Return a mono signal with pitch class levels from the mode profile at tonic.

    The twelve sines span one octave upward from base_midi_note. base_midi_note must name a
    C. Sine index n then carries pitch class n.
    """
    profile = MAJOR_PROFILE if mode == KeyMode.MAJOR else MINOR_PROFILE
    amplitudes = np.roll(np.array(profile, dtype=np.float64), PITCH_CLASSES_ORDERED.index(tonic))
    amplitudes = amplitudes * (PEAK_AMPLITUDE / float(np.sum(amplitudes)))
    signal = np.zeros(round(SAMPLE_RATE_HZ * duration_sec), dtype=np.float64)
    for pitch_class_index in range(SEMITONES_PER_OCTAVE):
        signal += synthesize_tone(
            midi_note_frequency(base_midi_note + pitch_class_index),
            duration_sec=duration_sec,
            sample_rate=SAMPLE_RATE_HZ,
            amplitude=float(amplitudes[pitch_class_index]),
        )
    return signal
