"""Tests that a tag write reports lost data and keeps the bytes it does not own."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from infiniteprep.adapters.metadata_io import no_clobber_move
from infiniteprep.adapters.metadata_io.audio_properties import read_flac_stream
from infiniteprep.adapters.metadata_io.id3_containers import AudioContainerError, write_wav_tag
from infiniteprep.adapters.metadata_io.id3v2 import (
    UNREADABLE_TAG_DATA_NOTE,
    Id3FormatError,
    Id3Tag,
    parse_id3v2,
    render_id3v23,
)
from infiniteprep.adapters.metadata_io.metadata_tag_adapter import (
    MetadataTagAdapter,
    read_dropped_tag_data,
)
from infiniteprep.adapters.metadata_io.ogg_reader import OggFormatError, read_ogg
from infiniteprep.adapters.metadata_io.ogg_writer import OggWriteError, check_ogg_writable
from infiniteprep.domain.enums import AudioFormat, FieldName
from tests.fixtures import synthetic_audio as sa
from tests.fixtures.audio_container_bytes import basic_wav, riff_chunk
from tests.fixtures.audio_factory import create_wav_fixture
from tests.fixtures.flac_bytes import flac_block
from tests.fixtures.id3v2_bytes import tag_bytes, v23_frame, v24_frame
from tests.fixtures.ogg_bytes import (
    make_ogg_page,
    make_vorbis_comment_header,
    make_vorbis_id_header,
)

V23, V24 = 3, 4
EXTENDED_FLAG = 0x40
RIFF_SIZE = slice(4, 8)
CHUNK_HEADER_BYTES = 8
STREAMINFO_BYTES = 34
RATE = 44_100
STEREO_FIELD = 1
BITS_FIELD = 15
MPEG_FRAME = b"\xff\xfb\x90\x00" + bytes(413)
SERIAL = 7


def write_mp3(path: Path, tag: bytes) -> Path:
    """Write an MP3 file with the given tag and a few silent frames."""
    path.write_bytes(tag + MPEG_FRAME * 4)
    return path


def test_v24_only_frames_are_reported(tmp_path: Path) -> None:
    """The preview names each frame that the v2.3 render leaves out."""
    frames = v24_frame("TMOO", b"\x03Warm\x00") + v24_frame("TIT2", b"\x03Kept\x00")
    path = write_mp3(tmp_path / "mood.mp3", tag_bytes(V24, frames))
    assert read_dropped_tag_data(path, AudioFormat.MP3) == ("TMOO",)


def test_bad_frame_id_is_reported() -> None:
    """Bytes after a damaged frame ID are named as lost instead of read as padding."""
    frames = v23_frame("TIT2", b"\x00Kept") + b"TT2\x00" + v23_frame("PRIV", b"owner\x00data")
    tag = parse_id3v2(tag_bytes(V23, frames))
    assert tag is not None
    assert [frame.frame_id for frame in tag.frames] == ["TIT2"]
    assert tag.dropped_frames == (UNREADABLE_TAG_DATA_NOTE,)


def test_oversized_extended_header_raises() -> None:
    """An extended header longer than the tag raises instead of hiding every frame."""
    body = struct.pack(">I", 0xFFFFFFFF) + v23_frame("TIT2", b"\x00Title")
    with pytest.raises(Id3FormatError, match="Extended header runs past"):
        parse_id3v2(tag_bytes(V23, body, flags=EXTENDED_FLAG))


def test_undecodable_text_frame_survives() -> None:
    """A text frame with an undefined encoding byte keeps its bytes through a render."""
    frame = v23_frame("TENC", b"\x09abc")
    tag = parse_id3v2(tag_bytes(V23, frame))
    assert tag is not None
    assert frame in render_id3v23(tag, padding=0)


def build_vorbis_with_entry(entry: str) -> bytes:
    """Return a Vorbis stream whose comment packet holds one raw entry."""
    raw = entry.encode()
    body = struct.pack("<I", 0) + struct.pack("<I", 1) + struct.pack("<I", len(raw)) + raw
    first = make_ogg_page(SERIAL, 0, 0, [make_vorbis_id_header()], header_type=2)
    comment = make_ogg_page(SERIAL, 1, 0, [b"\x03vorbis" + body + b"\x01", b"\x05vorbis"])
    return first + comment + make_ogg_page(SERIAL, 2, RATE, [b"audio"], header_type=4)


def test_broken_ogg_entry_is_reported(tmp_path: Path) -> None:
    """The preview names an Ogg comment entry without a separator."""
    path = tmp_path / "broken.ogg"
    path.write_bytes(build_vorbis_with_entry("BROKEN"))
    assert read_dropped_tag_data(path, AudioFormat.OGG) == ("BROKEN",)


def test_ogg_without_setup_is_refused() -> None:
    """The preview refuses a stream that ends before its last header packet."""
    data = sa.build_ogg_vorbis_bytes()
    second_page = data.index(b"OggS", 1)
    lone_header = data[:second_page]
    with pytest.raises(OggWriteError, match="ended before its header packets"):
        check_ogg_writable(lone_header)


def test_missing_continuation_flag_raises() -> None:
    """A fragment followed by a page without the continued flag reads as damage."""
    comment = make_vorbis_comment_header("vendor", [("TITLE", "x" * 600)])
    first = make_ogg_page(SERIAL, 0, 0, [make_vorbis_id_header()], header_type=2)
    header = b"OggS" + bytes((0, 0)) + struct.pack("<qIII", 0, SERIAL, 1, 0)
    fragment = header + bytes((1, 255)) + comment[:255]
    rest = make_ogg_page(SERIAL, 2, RATE, [comment[255:]])
    with pytest.raises(OggFormatError, match="Continuation flag missing"):
        read_ogg(first + fragment + rest)


@pytest.mark.parametrize(
    ("value", "stored"), [("03", "3"), ("03/12", "3/12"), ("3/0", "3")], ids=str
)
def test_m4a_number_forms_are_written(tmp_path: Path, value: str, stored: str) -> None:
    """A track number in another valid form writes and reads back as its plain number."""
    path = tmp_path / "track.m4a"
    path.write_bytes(sa.build_m4a_aac_bytes(chunk_offsets=True))
    adapter = MetadataTagAdapter()
    baseline = adapter.read_metadata(path)
    tags = {FieldName.TRACK_NUMBER.value: value}
    adapter._write_tags_by_format(path, tags)
    adapter._verify_written_copy(baseline, path, tags)
    assert adapter.read_metadata(path).standard_tags[FieldName.TRACK_NUMBER] == stored


@pytest.mark.parametrize(
    "tail",
    [b"TAG" + b"Title".ljust(125, b" "), b"end", riff_chunk(b"JUNK", b"outside!")],
    ids=["id3v1", "short", "chunk"],
)
def test_bytes_after_form_survive(tmp_path: Path, tail: bytes) -> None:
    """Bytes after the RIFF form stay after it, and the form size leaves them out."""
    path = create_wav_fixture(tmp_path / "tail.wav", duration_sec=0.2)
    path.write_bytes(path.read_bytes() + tail)
    MetadataTagAdapter()._write_tags_by_format(path, {FieldName.TITLE.value: "Title"})
    data = path.read_bytes()
    form_end = CHUNK_HEADER_BYTES + struct.unpack("<I", data[RIFF_SIZE])[0]
    assert data[form_end:] == tail
    assert data.count(b"INAM") == 1


def test_undersized_form_is_refused() -> None:
    """A form size too small for the form type is refused instead of duplicating bytes."""
    data = bytearray(basic_wav())
    data[RIFF_SIZE] = bytes(4)
    with pytest.raises(AudioContainerError, match="form size"):
        write_wav_tag(bytes(data), Id3Tag())


def test_unknown_flac_length_is_none() -> None:
    """A STREAMINFO sample count of zero means the length is not stated."""
    packed = (RATE << 44) | (STEREO_FIELD << 41) | (BITS_FIELD << 36)
    info = bytes(10) + struct.pack(">Q", packed)
    data = b"fLaC" + flac_block(0, info.ljust(STREAMINFO_BYTES, b"\x00"), last=True)
    assert read_flac_stream(data).properties.duration is None


def test_unreadable_discard_moves_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A file whose content check fails to read returns to its own name."""
    path = tmp_path / "written.wav"
    path.write_bytes(b"content")

    def refuse_read(_path: Path) -> str:
        raise PermissionError("denied")

    monkeypatch.setattr(no_clobber_move, "compute_sha256", refuse_read)
    identity = no_clobber_move.file_identity(path)
    assert not no_clobber_move.discard_if_same_file(path, identity, "0" * 64)
    assert [entry.name for entry in tmp_path.iterdir()] == ["written.wav"]
