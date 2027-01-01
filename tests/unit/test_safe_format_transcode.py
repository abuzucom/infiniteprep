"""Behavioral tests for transcodes to each safe output format, with the output audio check."""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from infiniteprep.adapters.metadata_io.metadata_tag_adapter import (
    MetadataTagAdapter,
    list_tag_mismatches,
)
from infiniteprep.adapters.transcoder import safe_transcoder
from infiniteprep.adapters.transcoder.output_check import OutputCheckError
from infiniteprep.adapters.transcoder.safe_transcoder import SafeTranscoderAdapter, TranscodeMode
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.conversion_choice import LOSSY_OUTPUTS, ConversionLoss
from infiniteprep.domain.device_profiles import DeviceCodec, SafeFormat
from infiniteprep.domain.enums import AudioFormat, OperationStatus
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.transcode_batch import (
    PRESET_OUTPUTS,
    group_files_by_loss,
    transcode_files,
)
from tests.fixtures.memory_repository import build_memory_repository

SOURCE_RATE = 96_000
SAFE_RATE = 48_000
SECONDS = 2
TAGS = {"artist": "Sasha", "title": "Xpander"}
FLAC_FORMAT = SafeFormat(DeviceCodec.FLAC, frozenset({44_100, SAFE_RATE}), frozenset({16, 24}))
# Codec, file extension, soundfile format, and subtype at 24 bits.
OUTPUTS = [
    (DeviceCodec.FLAC, ".flac", "FLAC", "PCM_24"),
    (DeviceCodec.AIFF, ".aiff", "AIFF", "PCM_24"),
    (DeviceCodec.WAV, ".wav", "WAV", "PCM_24"),
    (DeviceCodec.MP3, ".mp3", "MP3", "MPEG_LAYER_III"),
]
CODECS = [output[0] for output in OUTPUTS]


def build_format(codec: DeviceCodec, depths: frozenset[int] = frozenset({16, 24})) -> SafeFormat:
    """Return a safe format at 44.1 and 48 kHz."""
    return SafeFormat(codec, frozenset({44_100, SAFE_RATE}), depths)


def write_source(path: Path, rate: int = SOURCE_RATE, channels: int = 2) -> Path:
    """Write a tagged float WAV with a different tone in each channel."""
    time = np.arange(rate * SECONDS) / rate
    tones = [0.5 * np.sin(2 * np.pi * 110 * (index + 1) * time) for index in range(channels)]
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), np.stack(tones, axis=1), rate, subtype="FLOAT")
    MetadataTagAdapter()._write_tags_by_format(path, TAGS)
    return path


def write_mp3(path: Path) -> Path:
    """Write a short MP3 file."""
    time = np.arange(SAFE_RATE * SECONDS) / SAFE_RATE
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), 0.5 * np.sin(2 * np.pi * 220 * time), SAFE_RATE, format="MP3")
    return path


def import_files(repo: Repository, *paths: Path) -> list[str]:
    """Import files and return their identifiers in order."""
    report = ImportService(repo, MetadataTagAdapter()).import_paths(list(paths))
    by_path = {asset.current_path: asset.id for asset in report.imported_files}
    return [by_path[str(path)] for path in paths]


def digest(path: Path) -> str:
    """Return the SHA-256 of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize(("codec", "extension", "kind", "subtype"), OUTPUTS)
def test_safe_format_sets_output(
    tmp_path: Path, codec: DeviceCodec, extension: str, kind: str, subtype: str
) -> None:
    """The output takes the chosen format, a safe rate, and every tag."""
    repo = build_memory_repository()
    [file_id] = import_files(repo, write_source(tmp_path / "track.wav"))

    result = SafeTranscoderAdapter(repo, backup_dir=tmp_path / "backups").transcode_file(
        file_id, safe_format=build_format(codec)
    )

    assert result.output_path.name == f"track_XDJ{extension}"
    info = sf.info(str(result.output_path))
    assert (info.format, info.subtype, info.samplerate) == (kind, subtype, SAFE_RATE)
    written = MetadataTagAdapter().read_metadata(result.output_path)
    assert list_tag_mismatches(written, TAGS) == []


@pytest.mark.parametrize("codec", [DeviceCodec.FLAC, DeviceCodec.AIFF, DeviceCodec.WAV])
def test_safe_format_limits_depth(tmp_path: Path, codec: DeviceCodec) -> None:
    """A 16-bit limit yields a 16-bit output."""
    repo = build_memory_repository()
    [file_id] = import_files(repo, write_source(tmp_path / "track.wav"))

    result = SafeTranscoderAdapter(repo, backup_dir=tmp_path / "backups").transcode_file(
        file_id, safe_format=build_format(codec, frozenset({16}))
    )

    assert sf.info(str(result.output_path)).subtype == "PCM_16"


@pytest.mark.parametrize("codec", CODECS)
def test_replacement_keeps_verified_backup(tmp_path: Path, codec: DeviceCodec) -> None:
    """An in-place conversion keeps a byte-identical backup and a completed journal entry."""
    repo = build_memory_repository()
    source = write_source(tmp_path / "crate" / "track.wav")
    before = digest(source)
    [file_id] = import_files(repo, source)

    result = SafeTranscoderAdapter(repo, backup_dir=tmp_path / "backups").transcode_file(
        file_id, mode=TranscodeMode.IN_PLACE_BACKED_UP, safe_format=build_format(codec)
    )

    assert [path.name for path in source.parent.iterdir()] == [result.output_path.name]
    [record] = repo.list_change_records(file_id)
    assert record.operation_status is OperationStatus.COMPLETED
    assert digest(Path(record.backup_reference)) == before
    asset = repo.get_file_by_id(file_id)
    assert asset is not None
    assert asset.format is AudioFormat(codec.value)
    assert asset.content_hash == digest(result.output_path)


@pytest.mark.parametrize("mode", list(TranscodeMode))
@pytest.mark.parametrize("codec", CODECS)
def test_damaged_format_leaves_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, codec: DeviceCodec, mode: TranscodeMode
) -> None:
    """A cut output fails the audio check in every format and keeps the source."""
    repo = build_memory_repository()
    source = write_source(tmp_path / "crate" / "track.wav")
    before = digest(source)
    [file_id] = import_files(repo, source)
    encode = safe_transcoder.write_resampled_audio

    def encode_and_cut(origin: Path, output: Path, rate: int, subtype: str, kind: str) -> None:
        encode(origin, output, rate, subtype, kind)
        audio, _ = sf.read(str(output), always_2d=True)
        sf.write(str(output), audio[: len(audio) // 2], rate, subtype=subtype, format=kind)

    monkeypatch.setattr(safe_transcoder, "write_resampled_audio", encode_and_cut)

    with pytest.raises(OutputCheckError, match="length"):
        SafeTranscoderAdapter(repo, backup_dir=tmp_path / "backups").transcode_file(
            file_id, mode=mode, safe_format=build_format(codec)
        )

    assert digest(source) == before
    assert [path.name for path in source.parent.iterdir()] == ["track.wav"]


def test_surround_source_refuses_safe_mp3(tmp_path: Path) -> None:
    """A source with six channels cannot become an MP3."""
    repo = build_memory_repository()
    [file_id] = import_files(repo, write_source(tmp_path / "surround.wav", channels=6))

    with pytest.raises(ValueError, match="at most two channels"):
        SafeTranscoderAdapter(repo, backup_dir=tmp_path / "backups").transcode_file(
            file_id, safe_format=build_format(DeviceCodec.MP3)
        )


def test_safe_mp3_limits_rate(tmp_path: Path) -> None:
    """A 96 kHz limit never sends an MP3 past the rates that reach 320 kbps."""
    repo = build_memory_repository()
    [file_id] = import_files(repo, write_source(tmp_path / "track.wav"))
    wide = SafeFormat(DeviceCodec.MP3, frozenset({SAFE_RATE, SOURCE_RATE}), frozenset({16}))

    result = SafeTranscoderAdapter(repo, backup_dir=tmp_path / "backups").transcode_file(
        file_id, safe_format=wide
    )

    assert sf.info(str(result.output_path)).samplerate == SAFE_RATE


def test_unusable_mp3_rate_fails(tmp_path: Path) -> None:
    """A limit without any MP3 rate raises an error that names the cause."""
    repo = build_memory_repository()
    [file_id] = import_files(repo, write_source(tmp_path / "track.wav"))
    only_high = SafeFormat(DeviceCodec.MP3, frozenset({SOURCE_RATE}), frozenset({16}))

    with pytest.raises(ValueError, match="sample rate"):
        SafeTranscoderAdapter(repo, backup_dir=tmp_path / "backups").transcode_file(
            file_id, safe_format=only_high
        )


def test_unwritable_safe_format_is_refused(tmp_path: Path) -> None:
    """A codec without an encoder raises a clear error and writes nothing."""
    repo = build_memory_repository()
    [file_id] = import_files(repo, write_source(tmp_path / "track.wav"))

    with pytest.raises(ValueError, match="cannot write alac"):
        SafeTranscoderAdapter(repo, backup_dir=tmp_path / "backups").transcode_file(
            file_id, safe_format=build_format(DeviceCodec.ALAC)
        )
    assert [path.name for path in tmp_path.iterdir()] == ["track.wav"]


def test_batch_applies_safe_format(tmp_path: Path) -> None:
    """Every file of a batch takes the safe format."""
    repo = build_memory_repository()
    file_ids = import_files(
        repo, write_source(tmp_path / "a.wav"), write_source(tmp_path / "b.wav", 44_100)
    )

    summary = transcode_files(
        SafeTranscoderAdapter(repo, backup_dir=tmp_path / "backups"),
        file_ids,
        preset=safe_transcoder.TranscodePreset.XDJ_LOSSLESS_AUTO,
        mode=TranscodeMode.SIBLING_EXPORT,
        safe_format=FLAC_FORMAT,
    )

    assert summary.failures == {}
    assert [result.output_path.name for result in summary.results] == ["a_XDJ.flac", "b_XDJ.flac"]
    assert [result.target_sample_rate for result in summary.results] == [SAFE_RATE, 44_100]


def test_each_preset_has_output() -> None:
    """Each preset maps to the codec that the encoder writes, so none skips its warning."""
    assert set(PRESET_OUTPUTS) == set(safe_transcoder.TranscodePreset)
    lossy = {preset for preset, codec in PRESET_OUTPUTS.items() if codec in LOSSY_OUTPUTS}
    assert lossy == {safe_transcoder.TranscodePreset.MP3_320_CBR}


def test_files_group_by_loss(tmp_path: Path) -> None:
    """Each file lands under the loss of its own conversion."""
    repo = build_memory_repository()
    lossless, lossy = import_files(
        repo, write_source(tmp_path / "a.wav"), write_mp3(tmp_path / "b.mp3")
    )
    preset = safe_transcoder.TranscodePreset.XDJ_LOSSLESS_AUTO
    mp3_preset = safe_transcoder.TranscodePreset.MP3_320_CBR

    assert group_files_by_loss(repo, [lossless, lossy], preset=preset) == {
        ConversionLoss.LOSSY_TO_LOSSLESS: [lossy]
    }
    assert group_files_by_loss(repo, [lossless, lossy], preset=mp3_preset) == {
        ConversionLoss.LOSSLESS_TO_LOSSY: [lossless],
        ConversionLoss.LOSSY_TO_LOSSY: [lossy],
    }
    assert group_files_by_loss(
        repo, [lossless, lossy], preset=mp3_preset, safe_format=FLAC_FORMAT
    ) == {ConversionLoss.LOSSY_TO_LOSSLESS: [lossy]}
