"""Behavioral tests for the MODEL-R chroma key baselines and the download checks."""

from __future__ import annotations

import hashlib
import unittest

import numpy as np
from giantsteps_audio import build_preview_urls, matches_md5_digest
from key_estimators import (
    KRUMHANSL_KESSLER,
    TEMPERLEY_CBMS,
    compute_stft_chroma,
    match_key_profile,
)
from key_scoring import KeyLabel

SAMPLE_RATE = 44_100
DURATION_SECONDS = 12
C4_HZ = 261.6256
SEMITONE_RATIO = 2.0 ** (1.0 / 12.0)
MAJOR_SCALE_STEPS = (0, 2, 4, 5, 7, 9, 11)
HARMONIC_MINOR_SCALE_STEPS = (0, 2, 3, 5, 7, 8, 11)
# Scale positions of the tonic triad and the stress each chord tone receives.
TRIAD_WEIGHTS = {0: 4.0, 2: 2.0, 4: 3.0}


def synthesize_scale(tonic: int, steps: tuple[int, ...]) -> np.ndarray:
    """Return a tone mix of one scale with a stressed tonic triad."""
    time_axis = np.arange(SAMPLE_RATE * DURATION_SECONDS) / SAMPLE_RATE
    signal = np.zeros_like(time_axis)
    for position, step in enumerate(steps):
        frequency = C4_HZ * SEMITONE_RATIO ** (tonic + step)
        weight = TRIAD_WEIGHTS.get(position, 1.0)
        signal += weight * np.sin(2.0 * np.pi * frequency * time_axis)
    return signal / np.max(np.abs(signal))


class ChromaBaselineTests(unittest.TestCase):
    def test_chroma_peaks_at_played_pitch(self) -> None:
        time_axis = np.arange(SAMPLE_RATE * DURATION_SECONDS) / SAMPLE_RATE
        a4_tone = np.sin(2.0 * np.pi * 440.0 * time_axis)
        chroma = compute_stft_chroma(a4_tone, SAMPLE_RATE)
        self.assertEqual(int(np.argmax(chroma)), 9)

    def test_baseline_finds_major_key(self) -> None:
        chroma = compute_stft_chroma(synthesize_scale(2, MAJOR_SCALE_STEPS), SAMPLE_RATE)
        self.assertEqual(match_key_profile(chroma, KRUMHANSL_KESSLER), KeyLabel(2, "major"))

    def test_baseline_finds_minor_key(self) -> None:
        chroma = compute_stft_chroma(synthesize_scale(9, HARMONIC_MINOR_SCALE_STEPS), SAMPLE_RATE)
        self.assertEqual(match_key_profile(chroma, TEMPERLEY_CBMS), KeyLabel(9, "minor"))

    def test_baseline_rejects_silence(self) -> None:
        chroma = compute_stft_chroma(np.zeros(SAMPLE_RATE * DURATION_SECONDS), SAMPLE_RATE)
        self.assertIsNone(match_key_profile(chroma, KRUMHANSL_KESSLER))

    def test_chroma_of_short_audio_is_flat(self) -> None:
        chroma = compute_stft_chroma(np.ones(16), SAMPLE_RATE)
        self.assertEqual(float(np.sum(chroma)), 0.0)


class DownloadCheckTests(unittest.TestCase):
    def test_md5_check_accepts_matching_bytes(self) -> None:
        payload = b"preview bytes"
        # MD5 here mirrors the dataset's own download checksum. It protects no secret.
        digest = hashlib.md5(payload, usedforsecurity=False).hexdigest()
        self.assertTrue(matches_md5_digest(payload, digest))

    def test_md5_check_rejects_other_bytes(self) -> None:
        self.assertFalse(matches_md5_digest(b"other bytes", "0" * 32))

    def test_preview_urls_use_track_stem(self) -> None:
        urls = build_preview_urls("5377710.LOFI")
        self.assertTrue(all(url.endswith("/5377710.LOFI.mp3") for url in urls))
        self.assertTrue(all(url.startswith("https://") for url in urls))

    def test_preview_urls_reject_path_stems(self) -> None:
        with self.assertRaises(ValueError):
            build_preview_urls("../secret.LOFI")


if __name__ == "__main__":
    unittest.main()
