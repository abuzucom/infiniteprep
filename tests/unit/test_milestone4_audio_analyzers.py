"""Unit tests for Milestone 4: LocalDspAnalyzer and Rip Diagnostics."""

from __future__ import annotations

from pathlib import Path
from typing import Final

import pytest
import soundfile as sf

from infiniteprep.adapters.analyzers.local_dsp import LocalDspAnalyzer
from infiniteprep.domain.enums import KeyMode, PitchClass
from tests.fixtures.audio_factory import synthesize_rhythmic_chord_pcm

KEY_TEST_SAMPLE_RATE_HZ: Final[int] = 44100
KEY_TEST_DURATION_SEC: Final[float] = 8.0
KEY_TEST_BPM: Final[float] = 125.0
# Equal temperament pitches in Hz. Each chord repeats its root an octave up. The repeat gives
# the tonic twice the chroma weight of the third or the fifth.
G_MAJOR_CHORD_HZ: Final[tuple[float, ...]] = (196.00, 246.94, 293.66, 392.00)  # G3 B3 D4 G4
E_MINOR_CHORD_HZ: Final[tuple[float, ...]] = (164.81, 196.00, 246.94, 329.63)  # E3 G3 B3 E4


def test_dsp_analyzer_estimates_bpm_key(tmp_path: Path) -> None:
    """Verify LocalDspAnalyzer computes accurate BPM and canonical key on synthetic audio."""
    # Synthesize 8 seconds of 125.0 BPM A minor (A3=220, C4=261.63, E4=329.63)
    pcm = synthesize_rhythmic_chord_pcm(
        duration_sec=8.0,
        sample_rate=44100,
        bpm=125.0,
        frequencies_hz=(220.0, 261.63, 329.63),
    )
    wav_path = tmp_path / "aminor_125bpm.wav"
    sf.write(str(wav_path), pcm, 44100, subtype="PCM_16", format="WAV")

    analyzer = LocalDspAnalyzer()
    assert analyzer.is_available()[0] is True
    result = analyzer.analyze(wav_path, file_id="file-dsp-1")

    assert result.bpm is not None
    assert abs(result.bpm - 125.0) <= 3.5
    assert result.key_tonic == PitchClass.A
    assert result.key_mode == KeyMode.MINOR
    assert result.analysis_strength is not None
    assert result.analysis_strength > 0.2
    assert "waveform_envelope" in result.configuration
    assert len(result.configuration["waveform_envelope"]) == 64


@pytest.mark.parametrize(
    ("chord_hz", "expected_tonic", "expected_mode"),
    [
        (G_MAJOR_CHORD_HZ, PitchClass.G, KeyMode.MAJOR),
        (E_MINOR_CHORD_HZ, PitchClass.E, KeyMode.MINOR),
    ],
)
def test_dsp_key_estimate_tracks_chord(
    tmp_path: Path,
    chord_hz: tuple[float, ...],
    expected_tonic: PitchClass,
    expected_mode: KeyMode,
) -> None:
    """A key other than the A minor starting guess of the profile match comes from the audio.

    G major and E minor form a relative pair. A mode swap between the two keys fails a case.
    """
    pcm = synthesize_rhythmic_chord_pcm(
        duration_sec=KEY_TEST_DURATION_SEC,
        sample_rate=KEY_TEST_SAMPLE_RATE_HZ,
        bpm=KEY_TEST_BPM,
        frequencies_hz=chord_hz,
    )
    wav_path = tmp_path / "chord.wav"
    sf.write(str(wav_path), pcm, KEY_TEST_SAMPLE_RATE_HZ, subtype="PCM_16", format="WAV")

    result = LocalDspAnalyzer().analyze(wav_path, file_id="file-dsp-key")

    assert result.key_tonic == expected_tonic
    assert result.key_mode == expected_mode


def test_dsp_detects_clipping_dc_silence(tmp_path: Path) -> None:
    """Verify LocalDspAnalyzer emits warnings for clipping, DC offset, and leading silence."""
    pcm = synthesize_rhythmic_chord_pcm(
        duration_sec=6.0,
        sample_rate=44100,
        bpm=128.0,
        dc_offset=0.05,
        clip_signal=True,
        leading_silence_sec=2.5,
    )
    wav_path = tmp_path / "bad_vinyl_rip.wav"
    sf.write(str(wav_path), pcm, 44100, subtype="FLOAT", format="WAV")

    analyzer = LocalDspAnalyzer()
    result = analyzer.analyze(wav_path, file_id="file-rip-1")

    joined_warnings = " | ".join(result.warnings).lower()
    assert "clipping" in joined_warnings
    assert "dc offset" in joined_warnings
    assert "silence" in joined_warnings
