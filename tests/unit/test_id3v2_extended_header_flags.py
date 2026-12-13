"""Behavioral tests for ID3v2 extended headers, frame format and status flags, and v2.3 renders.

The tags come from byte builders written against the id3v2.3.0 and id3v2.4.0 layouts.
"""

from __future__ import annotations

import struct
import zlib

import pytest

from infiniteprep.adapters.metadata_io.id3v2 import (
    Id3FormatError,
    Id3Frame,
    parse_id3v2,
    render_id3v23,
)
from tests.fixtures.id3v2_bytes import (
    DEFAULT_PADDING,
    synchsafe,
    tag_bytes,
    unsynchronise,
    v23_frame,
    v24_frame,
)
from tests.fixtures.id3v2_render import (
    build_v24_utf8_frame,
    render_tag_values,
    render_v24_frames,
)

ID3V23_MAJOR = 3
ID3V24_MAJOR = 4
# id3v2.3.0 and id3v2.4.0 section 3.1: bit 6 of the header flags marks an extended header.
TAG_FLAG_EXTENDED = 0x40
# id3v2.3.0 section 3.2: bit 15 of the extended flags marks a 4-byte CRC after the padding size.
V23_EXT_FLAG_CRC = 0x8000
V23_CRC = b"\xde\xad\xbe\xef"
# id3v2.4.0 section 3.2: one flag byte. 0x40 marks an update and 0x20 a 5-byte synchsafe CRC.
V24_EXT_FLAG_BYTES = 1
V24_EXT_FLAG_UPDATE = 0x40
V24_EXT_FLAG_CRC = 0x20
V24_CRC = b"\x0d\x2d\x3e\x6f\x7f"
EXT_SIZE_FIELD_BYTES = 4
# id3v2.4.0 section 4.1.2 format flag bits of the second frame flag byte.
V24_GROUPED = 0x40
V24_COMPRESSED = 0x08
V24_ENCRYPTED = 0x04
V24_UNSYNC = 0x02
V24_LENGTH_INDICATOR = 0x01
# id3v2.3.0 section 3.3.1 format flag bit for grouping.
V23_GROUPED = 0x20
GROUP_ID = b"\x07"
ENCRYPTION_METHOD = b"\x80"
# id3v2.4.0 section 4.1.1 status bits: tag alter, file alter, read only.
V24_TAG_ALTER, V24_FILE_ALTER, V24_READ_ONLY = 0x40, 0x20, 0x10
# id3v2.3.0 section 3.3.1 status bits: tag alter, file alter, read only.
V23_TAG_ALTER, V23_FILE_ALTER, V23_READ_ONLY = 0x80, 0x40, 0x20
V24_ALL_STATUS = V24_TAG_ALTER | V24_FILE_ALTER | V24_READ_ONLY
V23_ALL_STATUS = V23_TAG_ALTER | V23_FILE_ALTER | V23_READ_ONLY
# A rendered v2.3 frame header holds a 4-byte ID and a 4-byte size before the two flag bytes.
TAG_HEADER_BYTES = 10
FIRST_FRAME_STATUS_INDEX = TAG_HEADER_BYTES + 8
FIRST_FRAME_FORMAT_INDEX = FIRST_FRAME_STATUS_INDEX + 1
# The 0xFF 0xE0 pair forms a false sync that the unsync scheme must escape.
TITLE_BODY = b"\x00Night Drive \xff\xe0"
ARTIST_BODY = b"\x00Moodymann"
EXPECTED_FRAMES = (Id3Frame("TIT2", TITLE_BODY), Id3Frame("TPE1", ARTIST_BODY))
V24_ONLY_FRAME_IDS = (
    "ASPI", "EQU2", "RVA2", "SEEK", "SIGN", "TDEN", "TDRL", "TDTG", "TIPL", "TMCL", "TMOO",
    "TPRO", "TSST",
)  # fmt: skip
SORT_ORDER_FRAME_IDS = ("TSOA", "TSOP", "TSOT")


def build_v23_extended_header(crc: bytes = b"") -> bytes:
    """Build a v2.3 extended header: size excluding itself, flags, padding size, and CRC."""
    flags = V23_EXT_FLAG_CRC if crc else 0
    data = struct.pack(">HI", flags, DEFAULT_PADDING) + crc
    return struct.pack(">I", len(data)) + data


def build_v24_extended_header(flags: int = 0, flag_data: bytes = b"") -> bytes:
    """Build a v2.4 extended header: synchsafe size including itself, flag count, and flags."""
    tail = bytes((V24_EXT_FLAG_BYTES, flags)) + flag_data
    return synchsafe(EXT_SIZE_FIELD_BYTES + len(tail)) + tail


def build_v24_flag_bytes(status: int = 0, format_flags: int = 0) -> bytes:
    """Return the two v2.4 frame flag bytes: status first, then format."""
    return bytes((status, format_flags))


def render_parsed_tag(data: bytes) -> bytes:
    """Parse a tag and render it as v2.3 without padding."""
    tag = parse_id3v2(data)
    assert tag is not None
    return render_id3v23(tag, padding=0)


@pytest.mark.parametrize(
    "extended",
    [build_v23_extended_header(), build_v23_extended_header(V23_CRC)],
    ids=["plain", "crc"],
)
def test_v23_extended_header_skipped(extended: bytes) -> None:
    """Frames after a v2.3 extended header parse in full at the offset past it."""
    frames = v23_frame("TIT2", TITLE_BODY) + v23_frame("TPE1", ARTIST_BODY)
    tag = parse_id3v2(tag_bytes(ID3V23_MAJOR, extended + frames, flags=TAG_FLAG_EXTENDED))
    # id3v2.py:187 adds the 4-byte size field to the size it reads.
    assert tag is not None
    assert tag.frames == EXPECTED_FRAMES
    assert tag.dropped_frames == ()


@pytest.mark.parametrize(
    "extended",
    [
        build_v24_extended_header(),
        build_v24_extended_header(V24_EXT_FLAG_UPDATE, b"\x00"),
        build_v24_extended_header(V24_EXT_FLAG_CRC, bytes((len(V24_CRC),)) + V24_CRC),
    ],
    ids=["plain", "update", "crc"],
)
def test_v24_extended_header_skipped(extended: bytes) -> None:
    """Frames after a v2.4 extended header parse in full at the offset past it."""
    frames = v24_frame("TIT2", TITLE_BODY) + v24_frame("TPE1", ARTIST_BODY)
    tag = parse_id3v2(tag_bytes(ID3V24_MAJOR, extended + frames, flags=TAG_FLAG_EXTENDED))
    # id3v2.py:186 reads the synchsafe size as the whole extended header length.
    assert tag is not None
    assert tag.frames == EXPECTED_FRAMES
    assert tag.dropped_frames == ()


def test_truncated_extended_header_raises() -> None:
    """An extended header flag over a body too short for the size field raises."""
    data = tag_bytes(ID3V23_MAJOR, b"", flags=TAG_FLAG_EXTENDED, padding=EXT_SIZE_FIELD_BYTES - 1)
    # id3v2.py:183 refuses a body shorter than the 4-byte size field.
    with pytest.raises(Id3FormatError, match="Extended header is truncated"):
        parse_id3v2(data)


@pytest.mark.parametrize(
    ("format_flags", "raw"),
    [
        (V24_GROUPED, GROUP_ID + TITLE_BODY),
        (V24_LENGTH_INDICATOR, synchsafe(len(TITLE_BODY)) + TITLE_BODY),
        (V24_GROUPED | V24_LENGTH_INDICATOR, GROUP_ID + synchsafe(len(TITLE_BODY)) + TITLE_BODY),
        (
            V24_UNSYNC | V24_LENGTH_INDICATOR,
            synchsafe(len(TITLE_BODY)) + unsynchronise(TITLE_BODY),
        ),
        (
            V24_COMPRESSED | V24_LENGTH_INDICATOR,
            synchsafe(len(TITLE_BODY)) + zlib.compress(TITLE_BODY),
        ),
        (
            V24_GROUPED | V24_COMPRESSED | V24_LENGTH_INDICATOR,
            GROUP_ID + synchsafe(len(TITLE_BODY)) + zlib.compress(TITLE_BODY),
        ),
    ],
    ids=[
        "grouped",
        "length",
        "grouped-length",
        "unsync-length",
        "compressed",
        "grouped-compressed",
    ],
)
def test_v24_format_flags_decode_body(format_flags: int, raw: bytes) -> None:
    """A v2.4 frame with grouping, length, unsync, or compression flags decodes to its text."""
    flagged = v24_frame("TIT2", raw, build_v24_flag_bytes(format_flags=format_flags))
    tag = parse_id3v2(tag_bytes(ID3V24_MAJOR, flagged + v24_frame("TPE1", ARTIST_BODY)))
    # id3v2.py:265-270 strips the group byte, then the length indicator, then decodes.
    assert tag is not None
    assert tag.frames == EXPECTED_FRAMES
    assert tag.dropped_frames == ()


@pytest.mark.parametrize(
    ("format_flags", "raw"),
    [
        (V24_ENCRYPTED, ENCRYPTION_METHOD + b"ciphertext"),
        (V24_COMPRESSED | V24_LENGTH_INDICATOR, synchsafe(len(TITLE_BODY)) + b"not zlib!"),
    ],
    ids=["encrypted", "damaged-compressed"],
)
def test_v24_unreadable_frame_dropped_named(format_flags: int, raw: bytes) -> None:
    """An encrypted or undecodable compressed v2.4 frame is not kept and is named as dropped."""
    unreadable = v24_frame("TALB", raw, build_v24_flag_bytes(format_flags=format_flags))
    frames = v24_frame("TIT2", TITLE_BODY) + unreadable + v24_frame("TPE1", ARTIST_BODY)
    tag = parse_id3v2(tag_bytes(ID3V24_MAJOR, frames))
    # id3v2.py:263-264 and 283-284 return None. id3v2.py:213-214 records the frame ID.
    assert tag is not None
    assert tag.frames == EXPECTED_FRAMES
    assert tag.dropped_frames == ("TALB",)


def test_v23_grouped_frame_strips_group() -> None:
    """A v2.3 frame with only the grouping flag decodes without its group byte."""
    grouped = v23_frame("TIT2", GROUP_ID + TITLE_BODY, bytes((0, V23_GROUPED)))
    tag = parse_id3v2(tag_bytes(ID3V23_MAJOR, grouped + v23_frame("TPE1", ARTIST_BODY)))
    # id3v2.py:256-257 drops the group identifier byte.
    assert tag is not None
    assert tag.frames == EXPECTED_FRAMES
    assert tag.dropped_frames == ()


@pytest.mark.parametrize(
    ("v24_status", "v23_status"),
    [
        (V24_TAG_ALTER, V23_TAG_ALTER),
        (V24_FILE_ALTER, V23_FILE_ALTER),
        (V24_READ_ONLY, V23_READ_ONLY),
        (V24_ALL_STATUS, V23_ALL_STATUS),
    ],
    ids=["tag-alter", "file-alter", "read-only", "all"],
)
def test_v24_status_bits_move_v23(v24_status: int, v23_status: int) -> None:
    """Each v2.4 status bit lands on its v2.3 position in the parsed and rendered frame."""
    frame = v24_frame("PRIV", b"owner\x00data", build_v24_flag_bytes(status=v24_status))
    data = tag_bytes(ID3V24_MAJOR, frame)
    parsed = parse_id3v2(data)
    # id3v2.py:291-293 shifts v2.4 status bits one place left. id3v2.py:500 writes the bits.
    assert parsed is not None
    assert parsed.frames[0].status_flags == v23_status
    rendered = render_parsed_tag(data)
    assert rendered[FIRST_FRAME_STATUS_INDEX] == v23_status
    assert rendered[FIRST_FRAME_FORMAT_INDEX] == 0
    reparsed = parse_id3v2(rendered)
    assert reparsed is not None
    assert reparsed.frames[0].status_flags == v23_status


@pytest.mark.parametrize(
    "source",
    [
        tag_bytes(ID3V23_MAJOR, v23_frame("TIT2", b"\x00Title", bytes((V23_ALL_STATUS, 0)))),
        tag_bytes(ID3V24_MAJOR, v24_frame("TIT2", b"\x00Title", bytes((V24_ALL_STATUS, 0)))),
        tag_bytes(ID3V24_MAJOR, v24_frame("TIT2", b"\x03Title\x00", bytes((V24_ALL_STATUS, 0)))),
        tag_bytes(
            ID3V24_MAJOR, v24_frame("TXXX", b"\x03Mood\x00Warm\x00", bytes((V24_ALL_STATUS, 0)))
        ),
    ],
    ids=["v23-latin1", "v24-latin1", "v24-utf8", "v24-txxx"],
)
def test_status_flags_survive_render(source: bytes) -> None:
    """Status flags stay set when a text frame renders as v2.3, re-encoded or not."""
    rendered = render_parsed_tag(source)
    # id3v2.py:601-602 and 608 copy status_flags onto re-encoded text frames.
    assert rendered[FIRST_FRAME_STATUS_INDEX] == V23_ALL_STATUS
    reparsed = parse_id3v2(rendered)
    assert reparsed is not None
    assert reparsed.frames[0].status_flags == V23_ALL_STATUS


def test_tdor_renders_as_tory() -> None:
    """A v2.4 TDOR timestamp renders as a v2.3 TORY year and the TDOR frame goes away."""
    values = render_v24_frames(build_v24_utf8_frame("TDOR", "1998-03-15T10:00"))
    # id3v2.py:563-564 keeps only the year for TORY.
    assert values == {"TORY": ["1998"]}


def test_existing_tory_wins_over_tdor() -> None:
    """A tag that already holds TORY keeps that value when TDOR converts."""
    frames = build_v24_utf8_frame("TORY", "1997") + build_v24_utf8_frame("TDOR", "1998")
    values = render_v24_frames(frames)
    # id3v2.py:521 skips a converted frame whose ID the tag already holds.
    assert values == {"TORY": ["1997"]}


@pytest.mark.parametrize("frame_id", V24_ONLY_FRAME_IDS)
def test_v24_only_frame_omitted_v23(frame_id: str) -> None:
    """A frame that only v2.4 defines parses but is left out of a v2.3 render."""
    data = tag_bytes(
        ID3V24_MAJOR, v24_frame(frame_id, b"\x03data\x00") + build_v24_utf8_frame("TIT2", "Kept")
    )
    parsed = parse_id3v2(data)
    assert parsed is not None
    assert [frame.frame_id for frame in parsed.frames] == [frame_id, "TIT2"]
    assert parsed.dropped_frames == ()
    # id3v2.py:510 skips V24_ONLY_FRAMES during the render without a dropped_frames entry.
    assert render_tag_values(data) == {"TIT2": ["Kept"]}


@pytest.mark.parametrize("frame_id", SORT_ORDER_FRAME_IDS)
def test_sort_order_frames_kept(frame_id: str) -> None:
    """The v2.4 sort-order frames stay in a v2.3 render for DJ and library software."""
    values = render_v24_frames(build_v24_utf8_frame(frame_id, "Moodymann"))
    # id3v2.py:81-86 leaves sort-order frames out of V24_ONLY_FRAMES.
    assert values == {frame_id: ["Moodymann"]}
