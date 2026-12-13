"""Byte-level tests that the M4A writer lays out iTunes items exactly as the item spec defines.

The checks walk the written bytes with an atom walker that shares no code with the app.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from infiniteprep.adapters.metadata_io.mp4_writer import write_m4a_tags
from tests.fixtures.mp4_bytes import (
    data_atom,
    freeform,
    hdlr,
    item,
    m4a_with_sound_track,
    udta,
)

ATOM_HEADER_SIZE = 8
LARGE_ATOM_HEADER_SIZE = 16
# A size field of 1 announces a 64-bit size after the type.
LARGE_SIZE_MARKER = 1
# A full atom holds a version byte and three flag bytes before its body.
FULL_ATOM_PREFIX = 4
# The iTunes well-known data types: 0 is implicit binary, 1 is UTF-8, 21 is a signed integer.
ITUNES_TYPE_BINARY = 0
ITUNES_TYPE_UTF8 = 1
ITUNES_TYPE_SIGNED_INT = 21
ITUNES_NAMESPACE = "com.apple.iTunes"
ITEM_LIST_PATH = (b"moov", b"udta", b"meta", b"ilst")
META_PATH = (b"moov", b"udta", b"meta")
TRACK_NUMBER = 3
TRACK_TOTAL = 12
DISC_NUMBER = 1
DISC_TOTAL = 2
TEMPO = 128


@dataclass(frozen=True)
class Box:
    """One atom found by the test walker: its type and the byte range of its body."""

    box_type: bytes
    start: int
    body_start: int
    end: int


def walk_boxes(data: bytes, start: int, end: int) -> list[Box]:
    """Return the atoms laid out between start and end, reading 32-bit and 64-bit sizes."""
    boxes: list[Box] = []
    offset = start
    while offset < end:
        size = int.from_bytes(data[offset : offset + 4], "big")
        header = ATOM_HEADER_SIZE
        if size == LARGE_SIZE_MARKER:
            field = data[offset + ATOM_HEADER_SIZE : offset + LARGE_ATOM_HEADER_SIZE]
            size = int.from_bytes(field, "big")
            header = LARGE_ATOM_HEADER_SIZE
        assert header <= size <= end - offset, f"bad atom size {size} at {offset}"
        boxes.append(Box(data[offset + 4 : offset + 8], offset, offset + header, offset + size))
        offset += size
    return boxes


def find_box(data: bytes, path: tuple[bytes, ...]) -> Box:
    """Return the single atom reached by path, skipping the version and flags of a meta atom."""
    start, end = 0, len(data)
    found: Box | None = None
    for box_type in path:
        matches = [box for box in walk_boxes(data, start, end) if box.box_type == box_type]
        assert len(matches) == 1, f"expected one {box_type!r} atom, found {len(matches)}"
        found = matches[0]
        skip = FULL_ATOM_PREFIX if box_type == b"meta" else 0
        start, end = found.body_start + skip, found.end
    assert found is not None, "the atom path is empty"
    return found


def write_to_fixture(fields: dict[str, str], tags: bytes = b"") -> bytes:
    """Return the bytes the writer produces for a fixture file with one sound track."""
    return write_m4a_tags(m4a_with_sound_track(tags=tags), fields)


def items_of_type(data: bytes, item_type: bytes) -> list[bytes]:
    """Return the full bytes of every item list entry of the given type."""
    item_list = find_box(data, ITEM_LIST_PATH)
    entries = walk_boxes(data, item_list.body_start, item_list.end)
    return [data[box.start : box.end] for box in entries if box.box_type == item_type]


def test_track_item_matches_spec_bytes() -> None:
    """A track number and total land in an 8-byte binary trkn payload."""
    written = write_to_fixture({"track_number": f"{TRACK_NUMBER}/{TRACK_TOTAL}"})
    payload = struct.pack(">HHHH", 0, TRACK_NUMBER, TRACK_TOTAL, 0)
    expected = item(b"trkn", data_atom(ITUNES_TYPE_BINARY, payload))
    assert items_of_type(written, b"trkn") == [expected]


def test_track_without_total_writes_zero() -> None:
    """A track number with no total stores a zero total in the trkn payload."""
    written = write_to_fixture({"track_number": str(TRACK_NUMBER)})
    payload = struct.pack(">HHHH", 0, TRACK_NUMBER, 0, 0)
    expected = item(b"trkn", data_atom(ITUNES_TYPE_BINARY, payload))
    assert items_of_type(written, b"trkn") == [expected]


def test_disc_item_matches_spec_bytes() -> None:
    """A disc number and total land in a 6-byte binary disk payload."""
    written = write_to_fixture({"disc_number": f"{DISC_NUMBER}/{DISC_TOTAL}"})
    payload = struct.pack(">HHH", 0, DISC_NUMBER, DISC_TOTAL)
    expected = item(b"disk", data_atom(ITUNES_TYPE_BINARY, payload))
    assert items_of_type(written, b"disk") == [expected]


def test_tempo_item_matches_spec_bytes() -> None:
    """A tempo lands in a 2-byte big-endian signed integer tmpo payload."""
    written = write_to_fixture({"bpm": str(TEMPO)})
    expected = item(b"tmpo", data_atom(ITUNES_TYPE_SIGNED_INT, struct.pack(">h", TEMPO)))
    assert items_of_type(written, b"tmpo") == [expected]


def test_freeform_item_matches_spec_bytes() -> None:
    """A field with no native atom lands in one iTunes freeform item with mean and name."""
    written = write_to_fixture({"label": "Label"})
    assert items_of_type(written, b"----") == [freeform(ITUNES_NAMESPACE, "LABEL", "Label")]


def test_new_meta_holds_mdir_handler() -> None:
    """A movie with no meta atom gains a full meta atom whose first child is an mdir hdlr."""
    written = write_to_fixture({"artist": "Artist"})
    meta = find_box(written, META_PATH)
    assert written[meta.body_start : meta.body_start + FULL_ATOM_PREFIX] == bytes(4)
    children = walk_boxes(written, meta.body_start + FULL_ATOM_PREFIX, meta.end)
    assert [box.box_type for box in children] == [b"hdlr", b"ilst"]
    assert written[children[0].start : children[0].end] == hdlr(b"mdir")


def test_new_udta_matches_spec_bytes() -> None:
    """A movie with no user data gains one udta whose bytes match the spec builder."""
    written = write_to_fixture({"artist": "Artist"})
    artist = item(b"\xa9ART", data_atom(ITUNES_TYPE_UTF8, b"Artist"))
    user_data = find_box(written, (b"moov", b"udta"))
    assert written[user_data.start : user_data.end] == udta(artist)


def test_existing_track_item_is_rewritten() -> None:
    """A short legacy trkn payload is replaced by the 8-byte spec payload."""
    legacy = item(b"trkn", data_atom(ITUNES_TYPE_BINARY, struct.pack(">HHH", 0, 1, 1)))
    written = write_to_fixture({"track_number": f"{TRACK_NUMBER}/{TRACK_TOTAL}"}, udta(legacy))
    payload = struct.pack(">HHHH", 0, TRACK_NUMBER, TRACK_TOTAL, 0)
    expected = item(b"trkn", data_atom(ITUNES_TYPE_BINARY, payload))
    assert items_of_type(written, b"trkn") == [expected]
    assert legacy not in written
