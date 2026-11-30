"""Every chunk of a WAV or AIFF file survives a tag write byte for byte."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from infiniteprep.adapters.metadata_io.audio_payload import compute_audio_payload_digest
from infiniteprep.adapters.metadata_io.id3_containers import (
    read_aiff_tag,
    read_wav_tag,
)
from infiniteprep.adapters.metadata_io.id3v2 import Id3Tag, decode_text_values
from infiniteprep.adapters.metadata_io.metadata_tag_adapter import (
    DUPLICATE_TAG_CHUNK_NOTE,
    MetadataTagAdapter,
    read_dropped_tag_data,
)
from infiniteprep.domain.enums import AudioFormat, FieldName
from tests.fixtures.audio_container_bytes import (
    AIFF_COMM_BODY,
    PCM_SAMPLES,
    WAV_FMT_BODY,
    aiff_file,
    aiff_with_metadata_chunks,
    iff_chunk,
    metadata_chunk_ids,
    riff_chunk,
    wav_file,
    wav_with_metadata_chunks,
)
from tests.fixtures.id3v2_bytes import tag_bytes, v23_frame

TITLE_TAG = tag_bytes(3, v23_frame("TIT2", b"\x00Old Title"), padding=64)
FOURCC_WIDTH = 4
CHUNK_HEADER_WIDTH = 8
FORM_HEADER_WIDTH = 12
TAG_CHUNK_IDS = (b"id3 ", b"ID3 ")


def walk_chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    """Return each chunk ID with its exact bytes, header and pad byte included."""
    size_format = ">I" if data.startswith(b"FORM") else "<I"
    chunks: list[tuple[bytes, bytes]] = []
    offset = FORM_HEADER_WIDTH
    while offset + CHUNK_HEADER_WIDTH <= len(data):
        chunk_id = data[offset : offset + FOURCC_WIDTH]
        size = struct.unpack(
            size_format, data[offset + FOURCC_WIDTH : offset + CHUNK_HEADER_WIDTH]
        )[0]
        end = offset + CHUNK_HEADER_WIDTH + size + size % 2
        chunks.append((chunk_id, data[offset:end]))
        offset = end
    return chunks


def chunk_bytes(data: bytes, chunk_id: bytes) -> list[bytes]:
    """Return the exact bytes of every chunk with chunk_id."""
    return [chunk for current_id, chunk in walk_chunks(data) if current_id == chunk_id]


def chunk_ids(data: bytes) -> list[bytes]:
    """Return every chunk ID in file order."""
    return [chunk_id for chunk_id, _chunk in walk_chunks(data)]


def title_of(tag: Id3Tag | None) -> list[str]:
    """Return the TIT2 values of tag."""
    assert tag is not None
    frames = [frame for frame in tag.frames if frame.frame_id == "TIT2"]
    return [value for frame in frames for value in decode_text_values(frame)]


def info_subchunk(fourcc: bytes, text: str) -> bytes:
    """Build one null-terminated LIST-INFO subchunk."""
    return riff_chunk(fourcc, text.encode("ascii") + b"\x00")


@pytest.mark.parametrize("chunk_id", metadata_chunk_ids())
def test_wav_metadata_chunk_survives_write(tmp_path: Path, chunk_id: bytes) -> None:
    """A WAV metadata chunk keeps every byte through a tag write."""
    path = tmp_path / "track.wav"
    path.write_bytes(wav_with_metadata_chunks(TITLE_TAG))
    before = chunk_bytes(path.read_bytes(), chunk_id)
    before_digest = compute_audio_payload_digest(path, AudioFormat.WAV)

    MetadataTagAdapter()._write_tags_by_format(path, {FieldName.TITLE: "New"})

    assert before
    assert chunk_bytes(path.read_bytes(), chunk_id) == before
    assert compute_audio_payload_digest(path, AudioFormat.WAV) == before_digest
    assert title_of(read_wav_tag(path.read_bytes())) == ["New"]


@pytest.mark.parametrize("chunk_id", metadata_chunk_ids(aiff=True))
def test_aiff_metadata_chunk_survives_write(tmp_path: Path, chunk_id: bytes) -> None:
    """An AIFF metadata chunk keeps every byte through a tag write."""
    path = tmp_path / "track.aiff"
    path.write_bytes(aiff_with_metadata_chunks(TITLE_TAG))
    before = chunk_bytes(path.read_bytes(), chunk_id)
    before_digest = compute_audio_payload_digest(path, AudioFormat.AIFF)

    MetadataTagAdapter()._write_tags_by_format(path, {FieldName.TITLE: "New"})

    assert before
    assert chunk_bytes(path.read_bytes(), chunk_id) == before
    assert compute_audio_payload_digest(path, AudioFormat.AIFF) == before_digest
    assert title_of(read_aiff_tag(path.read_bytes())) == ["New"]


def test_list_info_keeps_data_position(tmp_path: Path) -> None:
    """A rewritten LIST-INFO chunk stays ahead of the data chunk where it sat."""
    path = tmp_path / "track.wav"
    list_chunk = riff_chunk(b"LIST", b"INFO" + info_subchunk(b"IART", "Moodymann"))
    path.write_bytes(
        wav_file(
            riff_chunk(b"fmt ", WAV_FMT_BODY),
            list_chunk,
            riff_chunk(b"BEXT", b"bext"),
            riff_chunk(b"data", PCM_SAMPLES),
        )
    )

    MetadataTagAdapter()._write_tags_by_format(path, {FieldName.GENRE: "House"})

    data = path.read_bytes()
    assert chunk_ids(data) == [b"fmt ", b"LIST", b"BEXT", b"data", b"id3 "]
    assert b"Moodymann\x00" in data


def test_list_info_appends_when_absent(tmp_path: Path) -> None:
    """A WAV with no LIST-INFO chunk gains one at the end."""
    path = tmp_path / "track.wav"
    path.write_bytes(wav_file(riff_chunk(b"fmt ", WAV_FMT_BODY), riff_chunk(b"data", PCM_SAMPLES)))

    MetadataTagAdapter()._write_tags_by_format(path, {FieldName.GENRE: "House"})

    assert chunk_ids(path.read_bytes()) == [b"fmt ", b"data", b"id3 ", b"LIST"]


def duplicate_tag_source(audio_format: AudioFormat) -> bytes:
    """Build bytes with two tag chunks and the audio of one container."""
    if audio_format == AudioFormat.WAV:
        return wav_file(
            riff_chunk(b"fmt ", WAV_FMT_BODY),
            riff_chunk(b"id3 ", TITLE_TAG),
            riff_chunk(b"data", PCM_SAMPLES),
            riff_chunk(b"ID3 ", TITLE_TAG),
        )
    return aiff_file(
        iff_chunk(b"COMM", AIFF_COMM_BODY),
        iff_chunk(b"ID3 ", TITLE_TAG),
        iff_chunk(b"SSND", bytes(8) + PCM_SAMPLES),
        iff_chunk(b"ID3 ", TITLE_TAG),
    )


@pytest.mark.parametrize(
    ("suffix", "audio_format", "chunk_id"),
    [
        (".wav", AudioFormat.WAV, b"id3 "),
        (".aiff", AudioFormat.AIFF, b"ID3 "),
    ],
)
def test_duplicate_tag_chunk_shows_warning(
    tmp_path: Path, suffix: str, audio_format: AudioFormat, chunk_id: bytes
) -> None:
    """A second tag chunk reaches the warning list, and the write leaves one tag chunk."""
    path = tmp_path / f"track{suffix}"
    path.write_bytes(duplicate_tag_source(audio_format))

    assert DUPLICATE_TAG_CHUNK_NOTE in read_dropped_tag_data(path, audio_format)
    errors: list[str] = []
    warnings = MetadataTagAdapter()._check_dropped_tag_data(path, errors)
    assert errors == []
    assert len(warnings) == 1
    assert DUPLICATE_TAG_CHUNK_NOTE in warnings[0]

    MetadataTagAdapter()._write_tags_by_format(path, {FieldName.TITLE: "New"})

    written_ids = chunk_ids(path.read_bytes())
    assert [written_id for written_id in written_ids if written_id in TAG_CHUNK_IDS] == [chunk_id]
