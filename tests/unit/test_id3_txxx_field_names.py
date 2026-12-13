"""Behavioral tests that pin the ID3 frame IDs and TXXX descriptions the adapter writes and reads.

The expected frame IDs and descriptions are literals, so a rename in the shared map fails here.
"""

from __future__ import annotations

import struct
from collections.abc import Callable
from pathlib import Path

import pytest

from infiniteprep.adapters.metadata_io.id3v2 import (
    Id3Tag,
    decode_text_values,
    decode_txxx,
    parse_id3v2,
)
from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.domain.enums import FieldName
from tests.fixtures.audio_factory import (
    create_aiff_fixture,
    create_mp3_fixture,
    create_wav_fixture,
)
from tests.fixtures.id3v2_bytes import tag_bytes, utf16, v23_frame, v24_frame

ID3V23_MAJOR = 3
ID3V24_MAJOR = 4
UTF16_ENCODING = b"\x01"
UTF16_TERMINATOR = b"\x00\x00"
UTF8_ENCODING = b"\x03"
UTF8_TERMINATOR = b"\x00"
# RIFF and IFF forms open with a 4-byte magic, a 4-byte size, and a 4-byte form type.
FORM_HEADER_BYTES = 12
# Each chunk opens with a 4-byte ID and a 4-byte size. Odd sizes take one pad byte.
CHUNK_ID_BYTES = 4
CHUNK_HEADER_BYTES = 8
TAG_CHUNK_IDS = frozenset({b"id3 ", b"ID3 "})
# Field, ID3v2.3 text frame ID, and written value.
TEXT_FIELD_FRAMES = (
    (FieldName.ARTIST, "TPE1", "Moodymann"),
    (FieldName.TITLE, "TIT2", "Shades of Jae"),
    (FieldName.MIX_NAME, "TIT3", "Original Mix"),
    (FieldName.REMIXER, "TPE4", "Theo Parrish"),
    (FieldName.RELEASE_TITLE, "TALB", "Silentintroduction"),
    (FieldName.LABEL, "TPUB", "Planet E"),
    (FieldName.TRACK_NUMBER, "TRCK", "3"),
    (FieldName.DISC_NUMBER, "TPOS", "1"),
    (FieldName.GENRE, "TCON", "Deep House"),
    (FieldName.BPM, "TBPM", "118"),
    (FieldName.KEY, "TKEY", "8A"),
)
# A full YEAR writes as TDRC, which the v2.3 render splits into TYER, TDAT, and TIME.
FULL_DATE = "1997-05-01T12:30"
DATE_FRAMES = {"TYER": ["1997"], "TDAT": ["0105"], "TIME": ["1230"]}
# Field, exact TXXX description, and written value.
TXXX_FIELD_DESCRIPTIONS = (
    (FieldName.CATALOG_NUMBER, "CATALOGNUMBER", "PE65229"),
    (FieldName.VINYL_POSITION, "VINYLTRACK", "B1"),
    (FieldName.STYLE, "STYLE", "Detroit"),
    (FieldName.ACOUSTID_ID, "Acoustid Id", "0b2f6c5e-8a1d-4e3f-9c7b-2d4a6e8f1a3c"),
    (
        FieldName.MB_RECORDING_ID,
        "MusicBrainz Release Track Id",
        "5d3c1a2b-7e9f-4b6d-8c0a-1f2e3d4c5b6a",
    ),
    (FieldName.MB_RELEASE_ID, "MusicBrainz Album Id", "9e8d7c6b-5a4f-4e3d-2c1b-0a9f8e7d6c5b"),
    (FieldName.DISCOGS_RELEASE_ID, "DISCOGS_RELEASE_ID", "12345"),
)


def build_written_fields() -> dict[str, str]:
    """Return every field the ID3 write path supports, mapped to its written value."""
    fields: dict[str, str] = {field: value for field, _, value in TEXT_FIELD_FRAMES}
    fields.update({field: value for field, _, value in TXXX_FIELD_DESCRIPTIONS})
    fields[FieldName.YEAR] = FULL_DATE
    return fields


def find_tag_chunk(data: bytes, size_format: str) -> bytes:
    """Return the body of the first id3 or ID3 chunk of a RIFF or IFF file."""
    offset = FORM_HEADER_BYTES
    while offset + CHUNK_HEADER_BYTES <= len(data):
        chunk_id = data[offset : offset + CHUNK_ID_BYTES]
        size = struct.unpack_from(size_format, data, offset + CHUNK_ID_BYTES)[0]
        body_start = offset + CHUNK_HEADER_BYTES
        if chunk_id in TAG_CHUNK_IDS:
            return data[body_start : body_start + size]
        offset = body_start + size + size % 2
    pytest.fail("The written file holds no ID3 tag chunk.")


def parse_written_tag(path: Path, size_format: str | None) -> Id3Tag:
    """Parse the ID3v2 tag of an MP3 file start or of a WAV or AIFF tag chunk."""
    data = path.read_bytes()
    tag = parse_id3v2(data if size_format is None else find_tag_chunk(data, size_format))
    assert tag is not None
    return tag


def collect_text_frames(tag: Id3Tag) -> dict[str, list[str]]:
    """Map each non-TXXX frame ID of a tag to its decoded text values."""
    return {
        frame.frame_id: decode_text_values(frame)
        for frame in tag.frames
        if frame.frame_id != "TXXX"
    }


def collect_txxx_frames(tag: Id3Tag) -> dict[str, list[str]]:
    """Map each TXXX description of a tag to its decoded values."""
    return dict(decode_txxx(frame) for frame in tag.frames if frame.frame_id == "TXXX")


def build_txxx_frame(major: int, description: str, value: str) -> bytes:
    """Build one TXXX frame as a v2.3 UTF-16 or a v2.4 UTF-8 writer stores it."""
    if major == ID3V23_MAJOR:
        body = UTF16_ENCODING + utf16(description) + UTF16_TERMINATOR + utf16(value)
        return v23_frame("TXXX", body)
    body = UTF8_ENCODING + description.encode() + UTF8_TERMINATOR + value.encode()
    return v24_frame("TXXX", body)


@pytest.mark.parametrize(
    ("factory", "suffix", "size_format"),
    [
        (create_mp3_fixture, ".mp3", None),
        (create_wav_fixture, ".wav", "<I"),
        (create_aiff_fixture, ".aiff", ">I"),
    ],
)
def test_id3_write_frame_ids_literal(
    tmp_path: Path, factory: Callable[..., Path], suffix: str, size_format: str | None
) -> None:
    """A write of every ID3 field stores each value under its literal frame ID and description."""
    path = factory(tmp_path / f"track{suffix}")
    MetadataTagAdapter()._write_tags_by_format(path, build_written_fields())
    tag = parse_written_tag(path, size_format)
    expected_text = {frame_id: [value] for _, frame_id, value in TEXT_FIELD_FRAMES}
    # metadata_tag_adapter.py:457-470 names the text frames and :154-162 the TXXX descriptions.
    assert collect_text_frames(tag) == {**expected_text, **DATE_FRAMES}
    assert collect_txxx_frames(tag) == {
        description: [value] for _, description, value in TXXX_FIELD_DESCRIPTIONS
    }


@pytest.mark.parametrize("major", [ID3V23_MAJOR, ID3V24_MAJOR], ids=["v23-utf16", "v24-utf8"])
def test_txxx_literal_descriptions_read_fields(tmp_path: Path, major: int) -> None:
    """TXXX frames with the literal descriptions read back as their standard fields."""
    frames = b"".join(
        build_txxx_frame(major, description, value)
        for _, description, value in TXXX_FIELD_DESCRIPTIONS
    )
    audio = create_mp3_fixture(tmp_path / "untagged.mp3").read_bytes()
    path = tmp_path / "tagged.mp3"
    path.write_bytes(tag_bytes(major, frames) + audio)
    meta = MetadataTagAdapter().read_metadata(path)
    # metadata_tag_adapter.py:823-831 maps a known description to its field, not to raw.
    assert {field: meta.standard_tags.get(field) for field, _, _ in TXXX_FIELD_DESCRIPTIONS} == {
        field: value for field, _, value in TXXX_FIELD_DESCRIPTIONS
    }
    assert [key for key in meta.raw_custom_tags if key.startswith("TXXX:")] == []
