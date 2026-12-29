"""Behavioral tests for the audio check between a transcode and its file swap (D476, D482)."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.adapters.transcoder import output_check, safe_transcoder
from infiniteprep.adapters.transcoder.output_check import OutputCheckError, TruePeakMeter
from infiniteprep.adapters.transcoder.safe_transcoder import (
    SafeTranscoderAdapter,
    TranscodeMode,
    TranscodePreset,
)
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import OperationStatus
from infiniteprep.services.import_service import ImportService
from tests.fixtures.memory_repository import build_memory_repository

SECONDS = 2
SOURCE_RATE = 96_000
OUTPUT_RATE = 48_000
RANDOM_SEED = 2026
Damage = Callable[[np.ndarray, int], tuple[np.ndarray, int]]


def make_signal(rate: int, peak: float) -> np.ndarray:
    """Return a stereo mix of tones and noise with different channels."""
    generator = np.random.default_rng(RANDOM_SEED)
    time = np.arange(rate * SECONDS) / rate
    left = np.sin(2 * np.pi * 110 * time) + 0.5 * np.sin(2 * np.pi * 1760 * time)
    right = np.sin(2 * np.pi * 165 * time) + 0.1 * generator.standard_normal(time.size)
    signal = np.stack([left, right], axis=1)
    return signal * peak / np.abs(signal).max()


def write_source(path: Path, signal: np.ndarray, rate: int = SOURCE_RATE) -> Path:
    """Write a float WAV with tags, so the transcode copies tags too."""
    sf.write(str(path), signal, rate, subtype="FLOAT")
    adapter = MetadataTagAdapter()
    adapter._write_tags_by_format(path, {"artist": "Sasha", "title": "Xpander"})
    return path


def import_source(repo: Repository, path: Path) -> str:
    """Import one file and return its identifier."""
    return ImportService(repo, MetadataTagAdapter()).import_paths([path]).imported_files[0].id


def digest(path: Path) -> str:
    """Return the SHA-256 of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cut_end(audio: np.ndarray, rate: int) -> tuple[np.ndarray, int]:
    """Drop the second half."""
    return audio[: len(audio) // 2], rate


def drop_channel(audio: np.ndarray, rate: int) -> tuple[np.ndarray, int]:
    """Keep the left channel only."""
    return audio[:, :1], rate


def change_rate(audio: np.ndarray, _rate: int) -> tuple[np.ndarray, int]:
    """Declare another sample rate for the same samples."""
    return audio, 44_100


def add_two_frames(audio: np.ndarray, rate: int) -> tuple[np.ndarray, int]:
    """Add one frame more than the tolerance."""
    return np.concatenate([audio, audio[-2:]]), rate


def clip_samples(audio: np.ndarray, rate: int) -> tuple[np.ndarray, int]:
    """Push one sample to full scale."""
    damaged = audio.copy()
    damaged[1000] = 1.0
    return damaged, rate


def clip_between_samples(audio: np.ndarray, rate: int) -> tuple[np.ndarray, int]:
    """Add a quarter-rate burst whose peak falls between samples below the headroom."""
    damaged = audio.copy()
    damaged[1000:1064] = 0.99 * np.tile([1.0, 1.0, -1.0, -1.0], 16)[:, None]
    return damaged, rate


def lower_level(audio: np.ndarray, rate: int) -> tuple[np.ndarray, int]:
    """Lower the whole output by one decibel."""
    return audio * 10 ** (-1 / 20), rate


def silence_channel(audio: np.ndarray, rate: int) -> tuple[np.ndarray, int]:
    """Mute the right channel."""
    damaged = audio.copy()
    damaged[:, 1] = 0.0
    return damaged, rate


def reverse_audio(audio: np.ndarray, rate: int) -> tuple[np.ndarray, int]:
    """Keep every level and lose the match with the source."""
    return audio[::-1], rate


DAMAGES = [
    (cut_end, "length"),
    (drop_channel, "channel"),
    (change_rate, "sample rate"),
    (add_two_frames, "length"),
    (clip_samples, "clipped sample"),
    (clip_between_samples, "between samples"),
    (lower_level, "RMS"),
    (silence_channel, "RMS"),
    (reverse_audio, "match"),
]


def damage_output(monkeypatch: pytest.MonkeyPatch, damage: Damage) -> None:
    """Run the real encode, then rewrite its file with the damage."""
    encode = safe_transcoder.write_resampled_audio

    def encode_and_damage(source: Path, output: Path, rate: int, subtype: str, kind: str) -> None:
        encode(source, output, rate, subtype, kind)
        audio, _ = sf.read(str(output), always_2d=True)
        damaged, new_rate = damage(audio, rate)
        sf.write(str(output), damaged, new_rate, subtype=subtype, format=kind)

    monkeypatch.setattr(safe_transcoder, "write_resampled_audio", encode_and_damage)


@pytest.mark.parametrize("mode", list(TranscodeMode))
@pytest.mark.parametrize(("damage", "cause"), DAMAGES)
def test_damaged_output_leaves_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: TranscodeMode,
    damage: Damage,
    cause: str,
) -> None:
    """Each kind of damage discards the output, keeps the source, and records the cause."""
    repo = build_memory_repository()
    folder = tmp_path / "crate"
    folder.mkdir()
    source = write_source(folder / "track.wav", make_signal(SOURCE_RATE, 0.5))
    before = digest(source)
    file_id = import_source(repo, source)
    damage_output(monkeypatch, damage)

    with pytest.raises(OutputCheckError, match=cause):
        SafeTranscoderAdapter(repo, backup_dir=tmp_path / "backups").transcode_file(
            file_id, mode=mode
        )

    assert digest(source) == before
    assert [path.name for path in folder.iterdir()] == ["track.wav"]
    [record] = repo.list_change_records(file_id)
    assert record.operation_status is OperationStatus.FAILED
    assert cause in (record.error_message or "")
    if mode is TranscodeMode.IN_PLACE_BACKED_UP:
        assert digest(Path(record.backup_reference)) == before


@pytest.mark.parametrize("mode", list(TranscodeMode))
def test_lost_tag_leaves_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: TranscodeMode
) -> None:
    """A tag that the output does not hold fails the check."""
    repo = build_memory_repository()
    source = write_source(tmp_path / "track.wav", make_signal(SOURCE_RATE, 0.5))
    before = digest(source)
    file_id = import_source(repo, source)
    adapter = MetadataTagAdapter()
    write_tags = adapter._write_tags_by_format

    def write_without_title(path: Path, tags: dict[str, str]) -> None:
        write_tags(path, {name: value for name, value in tags.items() if name != "title"})

    monkeypatch.setattr(adapter, "_write_tags_by_format", write_without_title)

    with pytest.raises(OutputCheckError, match="title"):
        SafeTranscoderAdapter(repo, adapter, backup_dir=tmp_path / "backups").transcode_file(
            file_id, mode=mode
        )

    assert digest(source) == before
    [record] = repo.list_change_records(file_id)
    assert "title" in (record.error_message or "")


@pytest.mark.parametrize("preset", list(TranscodePreset))
@pytest.mark.parametrize("peak", [0.0, 0.002, 0.5, 1.0])
@pytest.mark.parametrize("rate", [44_100, SOURCE_RATE])
def test_good_output_passes(
    tmp_path: Path, preset: TranscodePreset, peak: float, rate: int
) -> None:
    """Every preset passes for silence, a quiet track, and a full-scale track."""
    repo = build_memory_repository()
    source = write_source(tmp_path / "track.wav", make_signal(rate, peak), rate)

    result = SafeTranscoderAdapter(repo, backup_dir=tmp_path / "backups").transcode_file(
        import_source(repo, source), preset=preset
    )

    assert result.output_path.is_file()


@pytest.mark.parametrize("preset", [TranscodePreset.XDJ_LOSSLESS_AUTO, TranscodePreset.MP3_320_CBR])
def test_loud_master_passes(tmp_path: Path, preset: TranscodePreset) -> None:
    """A source with peaks between its samples passes, since the transcode adds none."""
    repo = build_memory_repository()
    loud = np.clip(make_signal(SOURCE_RATE, 3.0), -1.0, 1.0)
    source = write_source(tmp_path / "track.wav", loud)

    result = SafeTranscoderAdapter(repo, backup_dir=tmp_path / "backups").transcode_file(
        import_source(repo, source), preset=preset
    )

    assert result.output_path.is_file()


def test_true_peak_finds_hidden_peak() -> None:
    """A quarter-rate sine sampled off its crest measures its real peak, in any block size."""
    frames = 4_800
    phase = np.pi / 2 * np.arange(frames) + np.pi / 4
    signal = np.sin(phase)[:, None]
    readings = []
    for block_frames in (7, 100, frames):
        meter = TruePeakMeter()
        for start in range(0, frames, block_frames):
            meter.add(signal[start : start + block_frames])
        readings.append(float(meter.finish()[0]))

    assert np.abs(signal).max() == pytest.approx(np.sqrt(0.5))
    assert readings == pytest.approx([readings[-1]] * 3)
    assert readings[-1] == pytest.approx(1.0, abs=0.15)


def test_check_reads_in_bounded_blocks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The check never reads the whole output at once."""
    monkeypatch.setattr(output_check, "CHECK_BLOCK_FRAMES", 4_096)
    path = write_source(tmp_path / "a.wav", make_signal(OUTPUT_RATE, 0.5), OUTPUT_RATE)
    reads: list[int] = []
    read = sf.SoundFile.read

    def record_read(self: sf.SoundFile, frames: int = -1, *args: object, **kwargs: object):
        block = read(self, frames, *args, **kwargs)
        reads.append(len(block))
        return block

    monkeypatch.setattr(sf.SoundFile, "read", record_read)

    output_check.check_output_audio(path, path, target_rate=OUTPUT_RATE, lossless=True)

    assert reads
    assert max(reads) <= 4_096
