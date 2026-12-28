"""Tests that the MP3 preset writes real 320 kbps MP3 files."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from infiniteprep.adapters.metadata_io.audio_properties import read_mp3_properties
from infiniteprep.adapters.metadata_io.id3_containers import mp3_audio_offset
from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.adapters.transcoder.safe_transcoder import (
    SafeTranscoderAdapter,
    TranscodeMode,
    TranscodePreset,
)
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import AudioFormat
from infiniteprep.services.import_service import ImportService
from tests.fixtures.audio_factory import create_wav_fixture
from tests.fixtures.memory_repository import build_memory_repository

BITRATE = 320_000
# Encoder padding adds a few MPEG frames.
LENGTH_TOLERANCE_SEC = 0.15
# The MPEG-1 Layer III bitrates in kbps, by header index. Index 0 and 15 are not valid.
LAYER_III_KBPS = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
FRAME_HEADER_BYTES = 4
# An MPEG-1 Layer III frame holds 1152 samples, so its length is 144 * bitrate / rate.
FRAME_LENGTH_FACTOR = 144


def read_frame_bitrates(data: bytes, sample_rate: int) -> set[int]:
    """Return the bitrate of every MPEG-1 Layer III frame after the leading tag."""
    offset = mp3_audio_offset(data)
    bitrates: set[int] = set()
    while offset + FRAME_HEADER_BYTES <= len(data):
        assert data[offset] == 0xFF, f"no frame sync at {offset}"
        bitrate = LAYER_III_KBPS[data[offset + 2] >> 4] * 1000
        padding = data[offset + 2] >> 1 & 1
        bitrates.add(bitrate)
        offset += FRAME_LENGTH_FACTOR * bitrate // sample_rate + padding
    return bitrates


def import_file(repo: Repository, path: Path) -> str:
    """Import one file and return its identifier."""
    return ImportService(repo, MetadataTagAdapter()).import_paths([path]).imported_files[0].id


@pytest.mark.parametrize(
    ("source_rate", "target_rate"), [(44_100, 44_100), (96_000, 48_000), (22_050, 44_100)]
)
def test_preset_writes_320_kbps_mp3(tmp_path: Path, source_rate: int, target_rate: int) -> None:
    """The preset writes a constant 320 kbps MP3 that keeps the tags and the length."""
    repo = build_memory_repository()
    source = create_wav_fixture(
        tmp_path / "track.wav",
        duration_sec=2.0,
        sample_rate=source_rate,
        tags={"artist": "Sasha", "title": "Xpander"},
    )
    transcoder = SafeTranscoderAdapter(repo, backup_dir=tmp_path / "backups")
    result = transcoder.transcode_file(
        import_file(repo, source), preset=TranscodePreset.MP3_320_CBR
    )
    assert result.output_path.name == "track_XDJ.mp3"
    data = result.output_path.read_bytes()
    assert read_mp3_properties(data).sample_rate == target_rate
    assert read_frame_bitrates(data, target_rate) == {BITRATE}
    assert sf.info(str(result.output_path)).duration == pytest.approx(2.0, abs=LENGTH_TOLERANCE_SEC)
    tags = MetadataTagAdapter().read_metadata(result.output_path).standard_tags
    assert (tags["artist"], tags["title"]) == ("Sasha", "Xpander")


def test_in_place_preset_updates_format(tmp_path: Path) -> None:
    """An in-place MP3 transcode points the library row at an MP3 file."""
    repo = build_memory_repository()
    source = create_wav_fixture(tmp_path / "track.wav", duration_sec=1.0)
    file_id = import_file(repo, source)
    transcoder = SafeTranscoderAdapter(repo, backup_dir=tmp_path / "backups")
    transcoder.transcode_file(
        file_id, preset=TranscodePreset.MP3_320_CBR, mode=TranscodeMode.IN_PLACE_BACKED_UP
    )
    asset = repo.get_file_by_id(file_id)
    assert asset is not None
    assert asset.format == AudioFormat.MP3
    assert Path(asset.current_path).suffix == ".mp3"
    assert not source.exists()


def test_multichannel_mp3_is_refused(tmp_path: Path) -> None:
    """A source with more than two channels is refused before any file is written."""
    repo = build_memory_repository()
    source = tmp_path / "surround.wav"
    sf.write(str(source), np.zeros((4_410, 4)), 44_100)
    transcoder = SafeTranscoderAdapter(repo, backup_dir=tmp_path / "backups")
    with pytest.raises(ValueError, match="two channels"):
        transcoder.transcode_file(import_file(repo, source), preset=TranscodePreset.MP3_320_CBR)
    assert [path.name for path in tmp_path.iterdir()] == ["surround.wav"]


def test_empty_source_keeps_original(tmp_path: Path) -> None:
    """An in-place transcode of a stream without audio fails and keeps the source."""
    repo = build_memory_repository()
    source = tmp_path / "empty.wav"
    sf.write(str(source), np.zeros((0, 2)), 96_000)
    before = source.read_bytes()
    transcoder = SafeTranscoderAdapter(repo, backup_dir=tmp_path / "backups")
    with pytest.raises(ValueError, match="no audio"):
        transcoder.transcode_file(import_file(repo, source), mode=TranscodeMode.IN_PLACE_BACKED_UP)
    assert source.read_bytes() == before
