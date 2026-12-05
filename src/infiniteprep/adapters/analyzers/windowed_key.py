"""Full-track windowed key estimate for the local DSP analyzer.

The pipeline follows the MIT-licensed `izag8216/key-detect` analyzer, Copyright (c) 2026
fuku: harmonic separation, a chroma vector, a Pearson correlation clamped to 0..1 against
the 24 Krumhansl-Kessler profiles, and ranked alternatives. NOTICE carries the attribution.
That project takes the separation and the chroma from librosa. This module computes both
with numpy and scipy, and it adds the windows that expose a key change.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from typing import Final

import numpy as np
from scipy.signal import resample_poly

from infiniteprep.adapters.analyzers.local_dsp import (
    A4_FREQUENCY_HZ,
    A4_MIDI_NOTE,
    MAJOR_PROFILE,
    MIN_CHROMA_SPREAD,
    MINOR_PROFILE,
    PITCH_CLASSES_ORDERED,
    SEMITONES_PER_OCTAVE,
    KeyAnalysis,
    LocalDspAnalyzer,
)
from infiniteprep.domain.enums import (
    KeyDetectionMode,
    KeyMode,
    PitchClass,
    format_canonical_key,
)
from infiniteprep.domain.models import (
    KEY_ALTERNATIVES_FIELD,
    KEY_DETECTION_MODE_FIELD,
    KEY_TENTATIVE_FIELD,
    KEY_TRACK_WINDOW_COUNT_FIELD,
    KEY_WINDOW_COUNT_FIELD,
)

# The chroma band ends near 2 kHz, so a rate near 11 kHz keeps it and cuts the FFT cost.
TARGET_SAMPLE_RATE_HZ: Final[int] = 11_025
# At the target rate one frame spans 0.74 seconds and one bin 1.35 Hz. The lowest notes
# sit 3.9 Hz apart, so each note covers several bins.
FFT_SIZE: Final[int] = 8192
HOP_SIZE: Final[int] = 2048
# The median filter of the harmonic separation needs a few frames to rank.
MIN_WINDOW_FRAMES: Final[int] = 4
MIN_WINDOW_SAMPLES: Final[int] = FFT_SIZE + (MIN_WINDOW_FRAMES - 1) * HOP_SIZE
# Each window names its own key. Windows that disagree expose a key change.
WINDOW_SEC: Final[float] = 30.0
# A tail shorter than this share of a window joins the window before it. A short tail holds
# few frames, and its own vote would still count as much as a full window.
MIN_TAIL_WINDOW_SHARE: Final[float] = 0.5
# The chroma covers C2 (65 Hz) to B6 (1976 Hz), five whole octaves.
LOWEST_MIDI_NOTE: Final[int] = 36
HIGHEST_MIDI_NOTE: Final[int] = 95
# Harmonic separation. A partial holds its level across frames. A drum hit spreads across
# bins. The median along time keeps the partials, and the median along frequency keeps the
# hits. The margin matches the key-detect call and keeps only clearly harmonic bins.
HARMONIC_TIME_FRAMES: Final[int] = 9
PERCUSSIVE_FREQUENCY_BINS: Final[int] = 31
HARMONIC_MARGIN: Final[float] = 8.0
# The median along frequency tells a tone from a hit only where neighboring semitones sit
# apart. The Hann main lobe spans four bins. Below this spacing the lobes of a dense chord
# merge into one band, and the median takes the chord for a hit. At the target rate the
# limit falls near 180 Hz and rounds up to C4. Below C4 the median along time alone
# removes the drum hits.
MIN_SEPARABLE_SEMITONE_BINS: Final[float] = 8.0
SEMITONE_FREQUENCY_RATIO: Final[float] = 2.0 ** (1.0 / SEMITONES_PER_OCTAVE)
# A best correlation below this level is weak tonal evidence. The key then needs an
# explicit acceptance. The level carries no calibration yet. The GiantSteps benchmark run
# calibrates it. It drives only the tentative flag, so it never suppresses a section vote.
MIN_FIRM_KEY_CONFIDENCE: Final[float] = 0.6
ALTERNATIVE_COUNT: Final[int] = 3
# A window far quieter than the loudest one is an intro, a break, or silence. It casts no
# vote on the key of a section.
QUIET_WINDOW_SHARE: Final[float] = 0.01
# A second key counts as a section when it leads at least this many windows and this share
# of the voting windows. One stray window raises no warning.
MIN_SECTION_WINDOWS: Final[int] = 2
MIN_SECTION_SHARE: Final[float] = 0.25
# Stored alternatives show this many decimals. Every comparison uses the raw value.
CONFIDENCE_DECIMALS: Final[int] = 3

KeyName = tuple[PitchClass, KeyMode]


@dataclass(frozen=True)
class KeyCandidate:
    """One key and its correlation with the measured chroma, from 0 to 1."""

    tonic: PitchClass
    mode: KeyMode
    confidence: float


@dataclass(frozen=True)
class WindowedKeyEstimate:
    """The key of a full track, its runners-up, and the sections that disagree.

    track_window_count counts the windows of the track. window_count counts the windows
    long enough to frame. Only those windows feed the estimate.
    """

    best: KeyCandidate | None = None
    alternatives: tuple[KeyCandidate, ...] = ()
    tentative: bool = False
    key_change: tuple[KeyName, ...] = ()
    window_count: int = 0
    track_window_count: int = 0


@dataclass(frozen=True)
class _ChromaBank:
    """Weights that fold the FFT bins from first_bin to stop_bin into 12 pitch classes.

    The first dense_columns bins of the band sit too close per semitone for the median
    along frequency.
    """

    weights: np.ndarray
    first_bin: int
    stop_bin: int
    dense_columns: int = 0


@lru_cache(maxsize=8)
def _build_chroma_bank(analysis_rate: float) -> _ChromaBank:
    """Return the log-frequency chroma weights for one analysis rate.

    Each note takes a triangle one semitone wide on each side, as a constant-Q filter bank
    does. The triangles of neighboring notes sum to 1, so a partial keeps its level
    wherever it sits between two notes. The cache serves every later track in the process.
    The cache holds read-only weights. A stray write raises an error instead of changing
    later results.
    """
    frequencies = np.fft.rfftfreq(FFT_SIZE, d=1.0 / analysis_rate)
    weights = np.zeros((SEMITONES_PER_OCTAVE, frequencies.size), dtype=np.float64)
    # Bin 0 is DC and has no pitch.
    midi_notes = A4_MIDI_NOTE + SEMITONES_PER_OCTAVE * np.log2(frequencies[1:] / A4_FREQUENCY_HZ)
    for note in range(LOWEST_MIDI_NOTE, HIGHEST_MIDI_NOTE + 1):
        triangle = np.clip(1.0 - np.abs(midi_notes - note), 0.0, None)
        weights[note % SEMITONES_PER_OCTAVE, 1:] += triangle
    used_bins = np.flatnonzero(np.sum(weights, axis=0) > 0.0)
    first_bin = int(used_bins[0]) if used_bins.size else 0
    stop_bin = int(used_bins[-1]) + 1 if used_bins.size else 0
    # A copy drops the reference to the writable full array.
    bank_weights = np.array(weights[:, first_bin:stop_bin])
    bank_weights.setflags(write=False)
    dense_columns = int(
        np.searchsorted(frequencies[first_bin:stop_bin], _find_dense_band_top_hz(analysis_rate))
    )
    return _ChromaBank(bank_weights, first_bin, stop_bin, dense_columns)


def _find_dense_band_top_hz(analysis_rate: float) -> float:
    """Return the C at or above the lowest frequency that the median along frequency resolves.

    One semitone above f spans f * (ratio - 1) Hz. The limit solves that span for the bin
    count. The band ends on a C and spans whole octaves. Broadband noise then reaches every
    pitch class from the same octaves.
    """
    bin_width_hz = analysis_rate / FFT_SIZE
    separable_hz = MIN_SEPARABLE_SEMITONE_BINS * bin_width_hz / (SEMITONE_FREQUENCY_RATIO - 1.0)
    separable_note = A4_MIDI_NOTE + SEMITONES_PER_OCTAVE * np.log2(separable_hz / A4_FREQUENCY_HZ)
    top_note = SEMITONES_PER_OCTAVE * math.ceil(separable_note / SEMITONES_PER_OCTAVE)
    return A4_FREQUENCY_HZ * 2.0 ** ((top_note - A4_MIDI_NOTE) / SEMITONES_PER_OCTAVE)


def _median_along(values: np.ndarray, axis: int, width: int) -> np.ndarray:
    """Return the running median of a 2-D array along one axis, with mirrored edges."""
    edge = width // 2
    padding = [(0, 0), (0, 0)]
    padding[axis] = (edge, edge)
    padded = np.pad(values, padding, mode="reflect")
    windows = np.lib.stride_tricks.sliding_window_view(padded, width, axis=axis)
    return np.median(windows, axis=-1)


def _separate_harmonic(magnitudes: np.ndarray, dense_columns: int = 0) -> np.ndarray:
    """Return the harmonic part of a frames-by-bins magnitude spectrogram.

    The first dense_columns bins take the median along time alone. A sustained tone keeps
    its level there, and a drum hit shorter than half the median span drops out.
    """
    harmonic = _median_along(magnitudes, 0, HARMONIC_TIME_FRAMES)
    percussive = _median_along(magnitudes, 1, PERCUSSIVE_FREQUENCY_BINS)
    harmonic_power = harmonic * harmonic
    total_power = harmonic_power + (HARMONIC_MARGIN * percussive) ** 2
    mask = np.zeros_like(magnitudes)
    # A bin with no energy in either part divides by zero. Its mask stays 0.
    np.divide(harmonic_power, total_power, out=mask, where=total_power > 0.0)
    separated = magnitudes * mask
    separated[:, :dense_columns] = harmonic[:, :dense_columns]
    return separated


def _compute_window_chroma(
    segment: np.ndarray, sample_rate: int, reduction: int
) -> np.ndarray | None:
    """Return the harmonic chroma of one window, or None for a window too short to frame."""
    centered = segment - float(np.mean(segment))
    reduced = resample_poly(centered, 1, reduction) if reduction > 1 else centered
    if reduced.size < MIN_WINDOW_SAMPLES:
        return None
    bank = _build_chroma_bank(float(sample_rate) / float(reduction))
    if bank.stop_bin <= bank.first_bin:
        return None
    frames = np.lib.stride_tricks.sliding_window_view(reduced, FFT_SIZE)[::HOP_SIZE]
    spectrum = np.abs(np.fft.rfft(frames * np.hanning(FFT_SIZE), axis=1))
    harmonic = _separate_harmonic(spectrum[:, bank.first_bin : bank.stop_bin], bank.dense_columns)
    return bank.weights @ np.sum(harmonic, axis=0)


def _clamped_pearson(measured: np.ndarray, reference: np.ndarray) -> float:
    """Return the Pearson correlation of two vectors, clamped to 0..1."""
    measured_centered = measured - float(np.mean(measured))
    reference_centered = reference - float(np.mean(reference))
    measured_energy = float(np.sum(measured_centered * measured_centered))
    reference_energy = float(np.sum(reference_centered * reference_centered))
    spread = float(np.sqrt(measured_energy * reference_energy))
    # A flat vector has no spread, and a division by it has no meaning.
    if spread <= 0.0:
        return 0.0
    correlation = float(np.sum(measured_centered * reference_centered)) / spread
    return max(0.0, min(1.0, correlation))


def rank_key_candidates(chroma: np.ndarray) -> list[KeyCandidate]:
    """Return all 24 keys in falling order of their correlation with a 12-bin chroma."""
    candidates: list[KeyCandidate] = []
    for mode, profile in ((KeyMode.MAJOR, MAJOR_PROFILE), (KeyMode.MINOR, MINOR_PROFILE)):
        reference = np.array(profile, dtype=np.float64)
        for shift, tonic in enumerate(PITCH_CLASSES_ORDERED):
            # The roll places profile index 0 on the chroma bin of the tonic.
            # The raw value feeds the tentative threshold. A rounded value could cross it.
            confidence = _clamped_pearson(chroma, np.roll(reference, shift))
            candidates.append(KeyCandidate(tonic, mode, confidence))
    candidates.sort(key=lambda candidate: candidate.confidence, reverse=True)
    return candidates


def _count_section_votes(chromas: list[np.ndarray]) -> Counter[KeyName]:
    """Return the leading key of each window that is not quiet, counted per key.

    Every such window votes, however weak its evidence. The confidence floor marks the
    track key tentative. It never silences a section.
    """
    loudest = max((float(np.sum(chroma)) for chroma in chromas), default=0.0)
    votes: Counter[KeyName] = Counter()
    for chroma in chromas:
        if float(np.sum(chroma)) < QUIET_WINDOW_SHARE * loudest:
            continue
        leader = rank_key_candidates(chroma)[0]
        votes[(leader.tonic, leader.mode)] += 1
    return votes


def _find_key_change(chromas: list[np.ndarray], track_key: KeyName) -> tuple[KeyName, ...]:
    """Return the track key and the leading other section key, else an empty tuple.

    The track key leads. The warning then first names the key the row shows.
    """
    votes = _count_section_votes(chromas)
    total = sum(votes.values())
    if total == 0:
        return ()
    challengers = [(key, count) for key, count in votes.most_common() if key != track_key]
    if not challengers:
        return ()
    challenger, challenger_count = challengers[0]
    if challenger_count < MIN_SECTION_WINDOWS or challenger_count / total < MIN_SECTION_SHARE:
        return ()
    return (track_key, challenger)


def _round_candidate(candidate: KeyCandidate) -> KeyCandidate:
    """Return a copy of a candidate with its confidence rounded for display."""
    return KeyCandidate(
        candidate.tonic, candidate.mode, round(candidate.confidence, CONFIDENCE_DECIMALS)
    )


def _summarize_windows(chromas: list[np.ndarray], track_window_count: int) -> WindowedKeyEstimate:
    """Return the track key from the summed window chroma and the section votes."""
    no_key = WindowedKeyEstimate(window_count=len(chromas), track_window_count=track_window_count)
    if not chromas:
        return no_key
    track_chroma = np.sum(chromas, axis=0)
    if float(np.std(track_chroma)) <= MIN_CHROMA_SPREAD:
        # Silence and flat noise carry no pitch. A key here would be invented.
        return no_key
    ranked = rank_key_candidates(track_chroma)
    best = ranked[0]
    if best.confidence <= 0.0:
        return no_key
    return WindowedKeyEstimate(
        best=best,
        alternatives=tuple(ranked[1 : 1 + ALTERNATIVE_COUNT]),
        tentative=best.confidence < MIN_FIRM_KEY_CONFIDENCE,
        key_change=_find_key_change(chromas, (best.tonic, best.mode)),
        window_count=len(chromas),
        track_window_count=track_window_count,
    )


def _window_bounds(sample_count: int, window_samples: int) -> list[tuple[int, int]]:
    """Return the start and stop sample of each window of a signal.

    A tail shorter than MIN_TAIL_WINDOW_SHARE of a window joins the window before it.
    """
    bounds = [
        (start, min(start + window_samples, sample_count))
        for start in range(0, sample_count, window_samples)
    ]
    if len(bounds) < 2:
        return bounds
    tail_start, tail_stop = bounds[-1]
    if tail_stop - tail_start >= MIN_TAIL_WINDOW_SHARE * window_samples:
        return bounds
    previous_start = bounds[-2][0]
    return [*bounds[:-2], (previous_start, tail_stop)]


def estimate_windowed_key(mono: np.ndarray, sample_rate: int) -> WindowedKeyEstimate:
    """Estimate the key of a whole mono signal from 30 second windows."""
    if sample_rate <= 0:
        return WindowedKeyEstimate()
    reduction = max(1, sample_rate // TARGET_SAMPLE_RATE_HZ)
    window_samples = max(1, round(WINDOW_SEC * sample_rate))
    bounds = _window_bounds(mono.size, window_samples)
    chromas: list[np.ndarray] = []
    for start, stop in bounds:
        chroma = _compute_window_chroma(mono[start:stop], sample_rate, reduction)
        if chroma is not None:
            chromas.append(chroma)
    return _summarize_windows(chromas, len(bounds))


def format_key_change_warning(key_change: tuple[KeyName, ...]) -> str:
    """Return the warning that names the section keys of a track."""
    names = " and ".join(format_canonical_key(tonic, mode) for tonic, mode in key_change)
    return f"Key Change Warning: Sections of this track disagree ({names}); check the key by ear."


class FullTrackDspAnalyzer(LocalDspAnalyzer):
    """Local DSP analyzer whose key comes from every window of the full track.

    The name and the version match the base analyzer. One track then keeps one result
    row, whichever key mode wrote it.
    """

    def estimate_key(self, mono: np.ndarray, sample_rate: int) -> KeyAnalysis:
        """Estimate the key from the full track and report weak evidence and key changes."""
        estimate = estimate_windowed_key(mono, sample_rate)
        details: dict[str, object] = {
            KEY_DETECTION_MODE_FIELD: KeyDetectionMode.FULL_TRACK.value,
            KEY_WINDOW_COUNT_FIELD: estimate.window_count,
            KEY_TRACK_WINDOW_COUNT_FIELD: estimate.track_window_count,
        }
        best = estimate.best
        if best is None:
            return KeyAnalysis(None, None, 0.0, details)
        details[KEY_TENTATIVE_FIELD] = estimate.tentative
        details[KEY_ALTERNATIVES_FIELD] = [
            {
                "key": format_canonical_key(candidate.tonic, candidate.mode),
                "confidence": candidate.confidence,
            }
            for candidate in map(_round_candidate, estimate.alternatives)
        ]
        warnings = (format_key_change_warning(estimate.key_change),) if estimate.key_change else ()
        return KeyAnalysis(best.tonic, best.mode, best.confidence, details, warnings)


def select_dsp_analyzer(key_detection_mode: str) -> type[LocalDspAnalyzer]:
    """Return the analyzer class for a key detection mode setting.

    A class pickles by name, so the analysis pool can send the choice to its workers.
    """
    if key_detection_mode == KeyDetectionMode.FULL_TRACK.value:
        return FullTrackDspAnalyzer
    return LocalDspAnalyzer
