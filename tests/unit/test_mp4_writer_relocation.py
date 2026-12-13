"""Tests that an M4A tag write keeps each chunk offset on its media bytes.

The tests also cover every refusal of a file the writer cannot move safely. The checks read
the written bytes with a test-only atom walker that shares no code with the app.
"""

from __future__ import annotations

import struct

import pytest

from infiniteprep.adapters.metadata_io.mp4_writer import Mp4WriteError, write_m4a_tags
from tests.fixtures.mp4_bytes import (
    atom,
    audio_entry,
    data_atom,
    esds,
    ftyp,
    full_atom,
    hdlr,
    item,
    large_atom,
    mvhd,
    stco,
    stsz,
    udta,
)
from tests.unit.test_m4a_written_atom_bytes import (
    LARGE_ATOM_HEADER_SIZE,
    Box,
    find_box,
    walk_boxes,
)

RATE = 44_100
CHANNELS = 2
BITRATE = 256_000
CHUNK_SIZE = 512
CHUNK_COUNT = 8
UINT32_SIZE = 4
UINT64_SIZE = 8
# Each 4-byte word holds its own index, so a chunk read at a wrong offset never matches.
MEDIA = b"".join(struct.pack(">I", index) for index in range(CHUNK_SIZE * CHUNK_COUNT // 4))
SAMPLE_TABLE_PATH = (b"moov", b"trak", b"mdia", b"minf", b"stbl")
OFFSET_TABLE_TYPES = (b"stco", b"co64")
# The stco and co64 bodies hold a version, flags, and a count before the offsets.
OFFSET_TABLE_HEADER_SIZE = 8
ARTIST_TAGS = {"artist": "Artist"}
LONG_ARTIST = b"A" * 200
SHORT_ARTIST = "B"
FREE_BYTES = 64
# The writer refuses an item list above 1 MiB.
MAX_ITEM_LIST_BYTES = 1024 * 1024
COVER_TYPE_JPEG = 13


def build_co64(offsets: list[int]) -> bytes:
    """Return a co64 atom holding 64-bit chunk offsets."""
    table = b"".join(struct.pack(">Q", offset) for offset in offsets)
    return full_atom(b"co64", struct.pack(">I", len(offsets)) + table)


def build_sound_track(offset_table: bytes, *entry_children: bytes) -> bytes:
    """Return a sound trak whose sample table ends with the given chunk offset table."""
    entry = audio_entry(b"mp4a", CHANNELS, RATE, esds(BITRATE), *entry_children)
    sample_table = full_atom(b"stsd", struct.pack(">I", 1) + entry)
    sample_table += stsz([CHUNK_SIZE] * CHUNK_COUNT) + offset_table
    minf = atom(b"minf", atom(b"stbl", sample_table))
    return atom(b"trak", atom(b"mdia", hdlr(b"soun") + minf))


def build_movie(table_type: bytes, tags: bytes, offsets: list[int]) -> bytes:
    """Return a moov atom holding a header, the tags, and one sound track."""
    table = build_co64(offsets) if table_type == b"co64" else stco(offsets)
    return atom(b"moov", mvhd(RATE, RATE * 2) + tags + build_sound_track(table))


def build_m4a(
    *,
    table_type: bytes = b"stco",
    tags: bytes = b"",
    free_bytes: int = 0,
    large_mdat: bool = False,
) -> bytes:
    """Return an M4A file whose chunk offsets point at consecutive chunks of the media data."""
    free = atom(b"free", bytes(free_bytes)) if free_bytes else b""
    mdat = large_atom(b"mdat", MEDIA) if large_mdat else atom(b"mdat", MEDIA)
    placeholder = build_movie(table_type, tags, [0] * CHUNK_COUNT)
    media_start = len(ftyp()) + len(placeholder) + len(free) + len(mdat) - len(MEDIA)
    offsets = [media_start + index * CHUNK_SIZE for index in range(CHUNK_COUNT)]
    return ftyp() + build_movie(table_type, tags, offsets) + free + mdat


def build_file_with_track(track: bytes) -> bytes:
    """Return the smallest file the writer parses: ftyp, a moov with one track, and an mdat."""
    return ftyp() + atom(b"moov", track) + atom(b"mdat", MEDIA)


def find_top_level(data: bytes, box_type: bytes) -> Box:
    """Return the single top-level atom of the given type."""
    return find_box(data, (box_type,))


def read_chunk_offsets(data: bytes) -> tuple[bytes, list[int]]:
    """Return the type of the chunk offset table and the offsets it holds."""
    sample_table = find_box(data, SAMPLE_TABLE_PATH)
    children = walk_boxes(data, sample_table.body_start, sample_table.end)
    tables = [box for box in children if box.box_type in OFFSET_TABLE_TYPES]
    assert len(tables) == 1, f"expected one chunk offset table, found {len(tables)}"
    table = tables[0]
    width = UINT64_SIZE if table.box_type == b"co64" else UINT32_SIZE
    count_start = table.body_start + UINT32_SIZE
    count = int.from_bytes(data[count_start : count_start + UINT32_SIZE], "big")
    first = table.body_start + OFFSET_TABLE_HEADER_SIZE
    assert table.end == first + count * width, "the offset table does not match its count"
    offsets = [
        int.from_bytes(data[first + index * width : first + (index + 1) * width], "big")
        for index in range(count)
    ]
    return table.box_type, offsets


def assert_chunks_follow_media(original: bytes, written: bytes) -> None:
    """Assert every chunk offset still points at the same media bytes and the mdat is intact."""
    _, old_offsets = read_chunk_offsets(original)
    _, new_offsets = read_chunk_offsets(written)
    assert len(new_offsets) == len(old_offsets) == CHUNK_COUNT
    for old, new in zip(old_offsets, new_offsets, strict=True):
        assert written[new : new + CHUNK_SIZE] == original[old : old + CHUNK_SIZE]
    old_media = find_top_level(original, b"mdat")
    new_media = find_top_level(written, b"mdat")
    assert written[new_media.body_start : new_media.end] == MEDIA
    assert original[old_media.body_start : old_media.end] == MEDIA


def assert_offsets_shifted(original: bytes, written: bytes, shift: int) -> None:
    """Assert every chunk offset moved by shift and the table type stayed the same."""
    old_type, old_offsets = read_chunk_offsets(original)
    new_type, new_offsets = read_chunk_offsets(written)
    assert new_type == old_type
    assert new_offsets == [offset + shift for offset in old_offsets]


def test_stco_offsets_follow_grown_movie() -> None:
    """A movie that grows ahead of the media moves every stco offset by the growth."""
    data = build_m4a()
    written = write_m4a_tags(data, ARTIST_TAGS)
    shift = len(written) - len(data)
    assert shift > 0
    assert_offsets_shifted(data, written, shift)
    assert_chunks_follow_media(data, written)


def test_co64_offsets_follow_grown_movie() -> None:
    """A movie that grows ahead of the media moves every co64 offset by the growth."""
    data = build_m4a(table_type=b"co64")
    written = write_m4a_tags(data, ARTIST_TAGS)
    shift = len(written) - len(data)
    assert shift > 0
    assert_offsets_shifted(data, written, shift)
    assert_chunks_follow_media(data, written)


def test_shrunk_movie_moves_media_back() -> None:
    """A movie that shrinks with no free atom moves the media and its offsets back."""
    long_artist = udta(item(b"\xa9ART", data_atom(1, LONG_ARTIST)))
    data = build_m4a(tags=long_artist)
    written = write_m4a_tags(data, {"artist": SHORT_ARTIST})
    shift = len(written) - len(data)
    assert shift == len(SHORT_ARTIST) - len(LONG_ARTIST)
    assert_offsets_shifted(data, written, shift)
    assert_chunks_follow_media(data, written)


def test_free_atom_absorbs_shrunk_movie() -> None:
    """A free atom after a shrinking movie grows by the shrink, so the media stays put."""
    long_artist = udta(item(b"\xa9ART", data_atom(1, LONG_ARTIST)))
    data = build_m4a(tags=long_artist, free_bytes=FREE_BYTES)
    written = write_m4a_tags(data, {"artist": SHORT_ARTIST})
    old_free = find_top_level(data, b"free")
    new_free = find_top_level(written, b"free")
    shrink = len(LONG_ARTIST) - len(SHORT_ARTIST)
    assert len(written) == len(data)
    assert new_free.end - new_free.start == old_free.end - old_free.start + shrink
    assert written[new_free.body_start : new_free.end] == bytes(FREE_BYTES + shrink)
    assert_offsets_shifted(data, written, 0)
    assert_chunks_follow_media(data, written)


def test_large_mdat_header_offsets_follow() -> None:
    """An mdat with a 64-bit size header keeps that header and its offsets follow the media."""
    data = build_m4a(large_mdat=True)
    written = write_m4a_tags(data, ARTIST_TAGS)
    shift = len(written) - len(data)
    media = find_top_level(written, b"mdat")
    assert shift > 0
    assert media.body_start - media.start == LARGE_ATOM_HEADER_SIZE
    assert (
        written[media.start : media.body_start]
        == large_atom(b"mdat", MEDIA)[:LARGE_ATOM_HEADER_SIZE]
    )
    assert_offsets_shifted(data, written, shift)
    assert_chunks_follow_media(data, written)


@pytest.mark.parametrize(
    "data",
    [
        ftyp() + atom(b"mdat", MEDIA),
        ftyp() + atom(b"moov") + atom(b"moov") + atom(b"mdat", MEDIA),
    ],
    ids=["no_moov", "two_moov"],
)
def test_moov_count_is_refused(data: bytes) -> None:
    """A file with no movie atom or with two movie atoms is refused."""
    with pytest.raises(Mp4WriteError, match="exactly one moov"):
        write_m4a_tags(data, ARTIST_TAGS)


def test_missing_mdat_is_refused() -> None:
    """A file with a movie and no media atom is refused."""
    data = ftyp() + atom(b"moov", build_sound_track(stco([0])))
    with pytest.raises(Mp4WriteError, match="no mdat"):
        write_m4a_tags(data, ARTIST_TAGS)


def test_offset_outside_media_is_refused() -> None:
    """A chunk offset that points into the ftyp atom is refused."""
    data = build_file_with_track(build_sound_track(stco([0])))
    with pytest.raises(Mp4WriteError, match="outside the media"):
        write_m4a_tags(data, ARTIST_TAGS)


def test_offset_table_version_is_refused() -> None:
    """A chunk offset table with a nonzero version is refused."""
    table = full_atom(b"stco", struct.pack(">I", 0), version=1)
    with pytest.raises(Mp4WriteError, match="unknown version"):
        write_m4a_tags(build_file_with_track(build_sound_track(table)), ARTIST_TAGS)


def test_offset_table_count_is_refused() -> None:
    """A chunk offset table whose count names more entries than it holds is refused."""
    table = full_atom(b"stco", struct.pack(">II", 2, 0))
    with pytest.raises(Mp4WriteError, match="does not match its count of 2"):
        write_m4a_tags(build_file_with_track(build_sound_track(table)), ARTIST_TAGS)


def test_protection_box_is_refused() -> None:
    """An mp4a sample entry holding a sinf box is refused as DRM protected."""
    protection = atom(b"sinf", atom(b"frma", b"mp4a"))
    track = build_sound_track(stco([0]), protection)
    with pytest.raises(Mp4WriteError, match="DRM protected"):
        write_m4a_tags(build_file_with_track(track), ARTIST_TAGS)


def test_movie_extends_box_is_refused() -> None:
    """A movie that holds an mvex atom is refused."""
    data = build_m4a(tags=atom(b"mvex"))
    with pytest.raises(Mp4WriteError, match="'mvex' atom"):
        write_m4a_tags(data, ARTIST_TAGS)


def test_oversized_item_list_is_refused() -> None:
    """An item list that grows past 1 MiB is refused."""
    cover = item(b"covr", data_atom(COVER_TYPE_JPEG, bytes(MAX_ITEM_LIST_BYTES)))
    data = build_m4a(tags=udta(cover))
    with pytest.raises(Mp4WriteError, match="item list is larger"):
        write_m4a_tags(data, ARTIST_TAGS)
