"""Key baselines without a model, scored by the MODEL-R research run (issue 174).

The baselines use numpy only. A key profile correlates with a full-track chroma.
"""

from __future__ import annotations

from typing import NamedTuple

import numpy as np
from key_scoring import MODES, SEMITONES_PER_OCTAVE, KeyLabel

# Full-track chroma. An 8192-sample window at 44.1 kHz spaces bins 5.4 Hz apart. That
# resolves semitones down to about 90 Hz. The band matches the app's own estimator.
STFT_WINDOW_SAMPLES = 8192
STFT_HOP_SAMPLES = 4096
STFT_FRAME_BATCH = 128
CHROMA_MIN_HZ = 55.0
CHROMA_MAX_HZ = 2000.0
A4_MIDI_NOTE = 69.0
A4_FREQUENCY_HZ = 440.0
# A chroma spread below this value is silence or flat noise and carries no key.
MIN_CHROMA_SPREAD = 1e-9


class KeyProfile(NamedTuple):
    """Pitch class weights of a major and a minor key, tonic first."""

    major: tuple[float, ...]
    minor: tuple[float, ...]


# Krumhansl and Kessler (1982) probe tone ratings.
KRUMHANSL_KESSLER = KeyProfile(
    major=(6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88),
    minor=(6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17),
)
# Temperley (1999) CBMS profiles.
TEMPERLEY_CBMS = KeyProfile(
    major=(5.0, 2.0, 3.5, 2.0, 4.5, 4.0, 2.0, 4.5, 2.0, 3.5, 1.5, 4.0),
    minor=(5.0, 2.0, 3.5, 4.5, 2.0, 4.0, 2.0, 4.5, 3.5, 2.0, 1.5, 4.0),
)


def compute_stft_chroma(mono: np.ndarray, sample_rate: int) -> np.ndarray:
    """Fold the summed STFT magnitude of a whole track into 12 pitch classes."""
    chroma = np.zeros(SEMITONES_PER_OCTAVE, dtype=np.float64)
    if mono.size < STFT_WINDOW_SAMPLES or sample_rate <= 0:
        return chroma
    magnitude = _sum_frame_magnitudes(mono)
    frequencies = np.fft.rfftfreq(STFT_WINDOW_SAMPLES, d=1.0 / float(sample_rate))
    in_band = (frequencies >= CHROMA_MIN_HZ) & (frequencies <= CHROMA_MAX_HZ)
    midi_notes = np.round(
        A4_MIDI_NOTE + SEMITONES_PER_OCTAVE * np.log2(frequencies[in_band] / A4_FREQUENCY_HZ)
    ).astype(int)
    pitch_classes = np.mod(midi_notes, SEMITONES_PER_OCTAVE)
    return np.bincount(pitch_classes, weights=magnitude[in_band], minlength=SEMITONES_PER_OCTAVE)


def _sum_frame_magnitudes(mono: np.ndarray) -> np.ndarray:
    """Sum the Hann-windowed FFT magnitudes of all hopped frames of a track."""
    frames = np.lib.stride_tricks.sliding_window_view(mono, STFT_WINDOW_SAMPLES)
    hopped_frames = frames[::STFT_HOP_SAMPLES]
    window = np.hanning(STFT_WINDOW_SAMPLES)
    magnitude = np.zeros(STFT_WINDOW_SAMPLES // 2 + 1, dtype=np.float64)
    # Batches bound the memory in use. The frame view itself copies no samples.
    for start in range(0, hopped_frames.shape[0], STFT_FRAME_BATCH):
        batch = hopped_frames[start : start + STFT_FRAME_BATCH] * window
        magnitude += np.abs(np.fft.rfft(batch, axis=1)).sum(axis=0)
    return magnitude


def match_key_profile(chroma: np.ndarray, profile: KeyProfile) -> KeyLabel | None:
    """Return the key whose rotated profile correlates best with the chroma."""
    if float(np.std(chroma)) <= MIN_CHROMA_SPREAD:
        return None
    candidates = [
        (float(np.corrcoef(chroma, np.roll(weights, tonic))[0, 1]), tonic, mode)
        for mode, weights in zip(MODES, (profile.major, profile.minor), strict=True)
        for tonic in range(SEMITONES_PER_OCTAVE)
    ]
    _, best_tonic, best_mode = max(candidates)
    return KeyLabel(best_tonic, best_mode)
