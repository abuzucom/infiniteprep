"""Check a transcode output against its source before the file swap (D476, D482).

The check decodes both files in bounded blocks. It resamples the source the same way as the
transcoder, so both streams line up frame by frame.

The true peak and correlation measures follow the ideas of the Apache-2.0
`Angel2mp3/AudioAuditor` project. The code here is original.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from infiniteprep.adapters.transcoder.block_resampler import (
    count_source_frames,
    filter_context_frames,
    iter_resampled_blocks,
    output_frame_count,
    resample_ratio,
)

# The oversampled blocks take four times this many frames. The size keeps them at the
# transcoder's own block memory.
CHECK_BLOCK_FRAMES: Final[int] = 65_536
# Peaks between samples can pass the headroom without any clipped sample.
RESAMPLE_HEADROOM: Final[float] = 0.999
# One step of 16-bit PCM, the coarsest output subtype, covers the rounding of a sample.
SAMPLE_ROUNDING: Final[float] = 2.0**-15
OVERSAMPLING: Final[int] = 4
LENGTH_TOLERANCE_FRAMES: Final[int] = 1
# Limits in decibels. Measured conversions drifted at most 1.1 dB in peak and 0.1 dB in RMS.
MAX_ADDED_TRUE_PEAK_DB: Final[float] = 1.0
MAX_PEAK_DRIFT_DB: Final[float] = 2.0
MAX_RMS_DRIFT_DB: Final[float] = 0.5
# The lowest measured value of a lossless output was 0.9996.
MIN_LOSSLESS_CORRELATION: Final[float] = 0.999
# Rounding noise dominates below these levels, so a quieter channel counts as this loud.
PEAK_FLOOR: Final[float] = 1e-3
RMS_FLOOR: Final[float] = 1e-4
# Below this level 16-bit rounding alone lowers the correlation.
CORRELATION_FLOOR: Final[float] = 1e-3


class OutputCheckError(ValueError):
    """The transcode output does not match its source. The caller keeps the source."""


class TruePeakMeter:
    """Measure the 4x-oversampled peak of each channel in a stream of blocks.

    The meter keeps the frames that the filter needs on both sides of a block edge. The block
    size therefore does not change the result.
    """

    def __init__(self) -> None:
        self._context = filter_context_frames(OVERSAMPLING, 1)
        self._held: np.ndarray | None = None
        self._at_start = True
        self._peak: np.ndarray | None = None

    def add(self, block: np.ndarray) -> None:
        """Measure every frame that has its full filter context."""
        held = block if self._held is None else np.concatenate([self._held, block])
        # Frames at the start of the stream have no context on the left. Later blocks do.
        first = 0 if self._at_start else self._context
        end = held.shape[0] - self._context
        if end <= first:
            self._held = held
            return
        self._measure(held, first, end)
        self._held = held[max(0, end - self._context) :]
        # The held frames start with the left context only once a full context lies behind.
        if end >= self._context:
            self._at_start = False

    def finish(self) -> np.ndarray:
        """Measure the last frames and return the peak of each channel."""
        if self._held is not None and self._held.shape[0] > 0:
            first = 0 if self._at_start else self._context
            self._measure(self._held, first, self._held.shape[0])
            self._held = None
        return np.zeros(1) if self._peak is None else self._peak

    def _measure(self, frames: np.ndarray, first: int, end: int) -> None:
        # One contiguous row per channel halves the time of the filter and the maximum.
        rows = resample_poly(np.ascontiguousarray(frames.T), OVERSAMPLING, 1, axis=1)
        kept = rows[:, first * OVERSAMPLING : end * OVERSAMPLING]
        peak = np.maximum(kept.max(axis=1), -kept.min(axis=1))
        self._peak = peak if self._peak is None else np.maximum(self._peak, peak)


@dataclass
class _StreamLevels:
    """Collect the peak, the sums, and the true peak of each channel in one stream."""

    sample_peak: float = 0.0
    frames: int = 0
    total: np.ndarray | float = 0.0
    squares: np.ndarray | float = 0.0
    meter: TruePeakMeter = field(default_factory=TruePeakMeter)

    def add(self, block: np.ndarray) -> None:
        """Add one block of frames."""
        if block.shape[0] == 0:
            return
        self.sample_peak = max(self.sample_peak, float(np.abs(block).max()))
        self.frames += block.shape[0]
        self.total = self.total + block.sum(axis=0)
        self.squares = self.squares + np.square(block).sum(axis=0)
        self.meter.add(block)

    def rms(self) -> np.ndarray:
        """Return the RMS level of each channel."""
        return np.sqrt(np.atleast_1d(self.squares) / max(self.frames, 1))

    def variance_sum(self) -> np.ndarray:
        """Return the summed squared distance from the mean of each channel."""
        centered = np.atleast_1d(self.squares) - np.square(self.total) / max(self.frames, 1)
        return np.maximum(centered, 0.0)


def _decibels(ratio: np.ndarray) -> np.ndarray:
    return 20.0 * np.log10(ratio)


def _drift_db(measured: np.ndarray, expected: np.ndarray, floor: float) -> float:
    """Return the largest level change of any channel, with quiet channels raised to floor."""
    ratio = np.maximum(measured, floor) / np.maximum(expected, floor)
    return float(np.abs(_decibels(ratio)).max())


def check_output_audio(
    source_path: Path, output_path: Path, *, target_rate: int, lossless: bool
) -> None:
    """Raise OutputCheckError unless the output holds the resampled audio of the source."""
    try:
        with sf.SoundFile(str(source_path)) as source, sf.SoundFile(str(output_path)) as output:
            _check_shape(source, output, target_rate)
            _check_audio(source, output, target_rate, lossless=lossless)
    except sf.SoundFileRuntimeError as error:
        raise OutputCheckError(
            f"The converted file does not decode ({error}). The original file is unchanged. Try "
            "again or pick another format."
        ) from error


def _fail(problem: str) -> OutputCheckError:
    return OutputCheckError(
        f"The converted file failed its audio check: {problem}. The original file is unchanged. "
        "Try again or pick another format."
    )


def _check_shape(source: sf.SoundFile, output: sf.SoundFile, target_rate: int) -> None:
    """Compare the channel count, the sample rate, and the decoded length."""
    if output.channels != source.channels:
        raise _fail(f"it has {output.channels} channels in place of {source.channels} channels")
    if output.samplerate != target_rate:
        raise _fail(f"its sample rate is {output.samplerate} Hz in place of {target_rate} Hz")
    source_frames = int(source.frames)
    if source_frames <= 0:
        source_frames = count_source_frames(source, CHECK_BLOCK_FRAMES)
    up, down = resample_ratio(int(source.samplerate), target_rate)
    expected = output_frame_count(source_frames, up, down)
    # The count decodes the whole file. A header can declare frames that a cut file lacks.
    decoded = count_source_frames(output, CHECK_BLOCK_FRAMES)
    if abs(decoded - expected) > LENGTH_TOLERANCE_FRAMES:
        raise _fail(f"its length is {decoded} frames in place of {expected} frames")


def _check_audio(
    source: sf.SoundFile, output: sf.SoundFile, target_rate: int, *, lossless: bool
) -> None:
    """Compare the clipping, the levels, and the match of both streams in one pass."""
    expected = _StreamLevels()
    actual = _StreamLevels()
    products: np.ndarray | float = 0.0
    for reference in iter_resampled_blocks(source, target_rate, CHECK_BLOCK_FRAMES):
        block = output.read(reference.shape[0], dtype="float64", always_2d=True)
        expected.add(reference)
        actual.add(block)
        products = products + (reference[: block.shape[0]] * block).sum(axis=0)
    # The length check allows one extra frame, so its level counts too.
    actual.add(output.read(LENGTH_TOLERANCE_FRAMES, dtype="float64", always_2d=True))
    if lossless and actual.sample_peak > RESAMPLE_HEADROOM + SAMPLE_ROUNDING:
        raise _fail(f"it holds a clipped sample at {actual.sample_peak:.4f} of full scale")
    actual_peak = actual.meter.finish()
    expected_peak = expected.meter.finish()
    _check_true_peak(source, actual_peak, expected_peak, target_rate)
    rms_drift = _drift_db(actual.rms(), expected.rms(), RMS_FLOOR)
    if rms_drift > MAX_RMS_DRIFT_DB:
        raise _fail(f"its RMS level differs from the source by {rms_drift:.1f} dB")
    peak_drift = _drift_db(actual_peak, expected_peak, PEAK_FLOOR)
    if peak_drift > MAX_PEAK_DRIFT_DB:
        raise _fail(f"its peak level differs from the source by {peak_drift:.1f} dB")
    if lossless:
        _check_correlation(expected, actual, products)


def _measure_true_peak(source: sf.SoundFile) -> np.ndarray:
    """Return the true peak of each channel at the file's own sample rate."""
    source.seek(0)
    meter = TruePeakMeter()
    for block in iter_resampled_blocks(source, int(source.samplerate), CHECK_BLOCK_FRAMES):
        meter.add(block)
    return meter.finish()


def _check_true_peak(
    source: sf.SoundFile, output_peak: np.ndarray, resampled_peak: np.ndarray, target_rate: int
) -> None:
    """Refuse peaks between samples that the source does not hold.

    Loud masters pass full scale between samples already. Only an added peak marks damage.
    """
    if float(output_peak.max()) <= RESAMPLE_HEADROOM + SAMPLE_ROUNDING:
        return
    # Matching rates leave the source as it is, so the first pass measured its peak.
    same_rate = int(source.samplerate) == target_rate
    source_peak = resampled_peak if same_rate else _measure_true_peak(source)
    allowed = np.maximum(RESAMPLE_HEADROOM, source_peak * 10.0 ** (MAX_ADDED_TRUE_PEAK_DB / 20.0))
    if bool(np.any(output_peak > allowed + SAMPLE_ROUNDING)):
        peak_db = float(_decibels(output_peak.max()))
        raise _fail(f"it clips between samples, with a true peak of {peak_db:.1f} dB")


def _check_correlation(
    expected: _StreamLevels, actual: _StreamLevels, products: np.ndarray | float
) -> None:
    """Refuse a lossless output whose waveform differs from the resampled source."""
    frames = expected.frames
    audible = np.sqrt(expected.variance_sum() / max(frames, 1)) >= CORRELATION_FLOOR
    if not bool(audible.any()):
        return
    covariance = np.atleast_1d(products - expected.total * actual.total / max(frames, 1))
    spread = np.sqrt(expected.variance_sum() * actual.variance_sum())[audible]
    # A channel without any variation holds none of the source.
    correlation = np.divide(
        covariance[audible], spread, out=np.zeros_like(spread), where=spread > 0.0
    )
    lowest = float(correlation.min())
    if lowest < MIN_LOSSLESS_CORRELATION:
        raise _fail(f"its waveform does not match the source, with a correlation of {lowest:.4f}")
