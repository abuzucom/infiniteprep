"""Write Vorbis comment tags to Ogg Vorbis and Ogg Opus bytes.

The layout follows the Ogg page format and the Vorbis comment format. The writer rebuilds the
header pages with the new comment, keeps the audio pages as they are, renumbers every page, and
recomputes every page checksum. A chained or multiplexed stream is refused because its pages
cannot be renumbered on their own.

The page walk, the checksum, and the comment layout follow the MIT-licensed writer in
`Borewit/music-metadata`. The NOTICE file credits it.
"""

from __future__ import annotations

import struct
from collections.abc import Mapping, Sequence
from typing import Final

from infiniteprep.adapters.metadata_io.flac_vorbis import (
    parse_vorbis_comment,
    render_vorbis_comment,
    replace_field,
)
from infiniteprep.adapters.metadata_io.ogg_reader import (
    OggFormatError,
    OggPage,
    read_ogg_pages,
)

OGG_MAGIC: Final[bytes] = b"OggS"
HEADER_SIZE: Final[int] = 27
CRC_OFFSET: Final[int] = 22
CRC_LENGTH: Final[int] = 4
SEQUENCE_OFFSET: Final[int] = 18
VERSION_OFFSET: Final[int] = 4
FLAGS_OFFSET: Final[int] = 5
GRANULE_OFFSET: Final[int] = 6
SERIAL_OFFSET: Final[int] = 14
LACING_OFFSET: Final[int] = 26
MAX_SEGMENTS_PER_PAGE: Final[int] = 255
MAX_PAGES: Final[int] = 100_000
MAX_HEADER_PACKET: Final[int] = 64 * 1024 * 1024
# The page header flags.
FLAG_CONTINUED: Final[int] = 0x01
FLAG_BOS: Final[int] = 0x02
FLAG_EOS: Final[int] = 0x04
FLAG_KNOWN: Final[int] = FLAG_CONTINUED | FLAG_BOS | FLAG_EOS
VORBIS_ID_MAGIC: Final[bytes] = b"\x01vorbis"
VORBIS_COMMENT_MAGIC: Final[bytes] = b"\x03vorbis"
OPUS_HEAD_MAGIC: Final[bytes] = b"OpusHead"
OPUS_TAGS_MAGIC: Final[bytes] = b"OpusTags"
# A Vorbis comment packet ends with a framing bit. An Opus comment packet has no suffix.
VORBIS_FRAMING_BIT: Final[bytes] = b"\x01"
# The Ogg checksum polynomial. The table is not reflected and the value starts at zero.
OGG_CRC_POLYNOMIAL: Final[int] = 0x04C11DB7
UINT32_MASK: Final[int] = 0xFFFFFFFF
UINT32_TOP_BIT: Final[int] = 0x80000000


class OggWriteError(ValueError):
    """Raised when an Ogg file cannot carry a safe tag write."""


def _build_crc_table() -> tuple[int, ...]:
    """Return the checksum table for the Ogg polynomial."""
    table: list[int] = []
    for index in range(256):
        value = index << 24
        for _ in range(8):
            shifted = (value << 1) & UINT32_MASK
            value = shifted ^ OGG_CRC_POLYNOMIAL if value & UINT32_TOP_BIT else shifted
        table.append(value)
    return tuple(table)


OGG_CRC_TABLE: Final[tuple[int, ...]] = _build_crc_table()


def _ogg_crc(page: bytes) -> int:
    """Return the Ogg checksum of one page whose checksum field already holds zeros."""
    value = 0
    for byte in page:
        value = ((value << 8) & 0xFFFFFFFF) ^ OGG_CRC_TABLE[((value >> 24) & 0xFF) ^ byte]
    return value


def write_ogg_tags(data: bytes, fields: Mapping[str, str]) -> bytes:
    """Return Ogg bytes whose comment packet carries fields, with the audio packets unchanged.

    The fields use the Vorbis comment names, such as ARTIST or TITLE.
    """
    pages = _read_pages(data)
    codec = _detect_codec(data, pages)
    header_pages, audio_pages = _split_pages(pages, _header_packet_count(codec))
    packets = _assemble_packets(data, header_pages, _header_packet_count(codec))
    comment = _render_comment(codec, packets[1], fields)
    headers = _build_header_pages(codec, packets, comment, pages[0].serial)
    audio = _build_audio_pages(data, audio_pages, len(headers))
    return b"".join(headers) + b"".join(audio)


def check_ogg_writable(data: bytes) -> None:
    """Raise OggWriteError when an Ogg file cannot carry a tag write.

    The check reads and validates the pages only. It never rebuilds the file, so the preview
    stays cheap.
    """
    _validate_for_write(data)


def _validate_for_write(data: bytes) -> None:
    """Refuse a stream that the writer cannot rename."""
    pages = _read_pages(data)
    codec = _detect_codec(data, pages)
    _split_pages(pages, _header_packet_count(codec))


def _read_pages(data: bytes) -> list[OggPage]:
    """Return the pages of the stream and refuse the ones the writer cannot rename."""
    try:
        pages = read_ogg_pages(data)
    except OggFormatError as exc:
        raise OggWriteError(str(exc)) from exc
    _refuse_unwritable_stream(data, pages)
    return pages


def _header_packet_count(codec: str) -> int:
    """Return the number of header packets the stream holds."""
    return 2 if codec == "opus" else 3


def _refuse_unwritable_stream(data: bytes, pages: Sequence[OggPage]) -> None:
    """Refuse a stream whose pages cannot be renumbered on their own."""
    if not pages:
        raise OggWriteError("The Ogg file holds no page.")
    if len(pages) > MAX_PAGES:
        raise OggWriteError(f"The Ogg file holds more than {MAX_PAGES} pages.")
    serial = pages[0].serial
    for index, page in enumerate(pages):
        if page.header_type & FLAG_EOS and index != len(pages) - 1:
            raise OggWriteError("The Ogg file chains another stream after its last page.")
        _validate_page(data, page, index, serial)


def _validate_page(data: bytes, page: OggPage, index: int, serial: int) -> None:
    """Check one page header, its place in the stream, and its checksum."""
    if data[page.start : page.start + 4] != OGG_MAGIC:
        raise OggWriteError("The Ogg file holds a page without the capture pattern.")
    if data[page.start + VERSION_OFFSET] != 0:
        raise OggWriteError("The Ogg file holds a page with an unsupported version.")
    if page.header_type & ~FLAG_KNOWN:
        raise OggWriteError("The Ogg file holds a page with an unknown header flag.")
    if page.serial != serial:
        raise OggWriteError("The Ogg file holds more than one stream.")
    if page.sequence != index:
        raise OggWriteError("The Ogg page numbers are not consecutive.")
    if bool(page.header_type & FLAG_BOS) != (index == 0):
        raise OggWriteError("The Ogg file holds a beginning-of-stream flag in the wrong place.")
    if _stored_crc(data, page) != _stored_checksum(data, page):
        raise OggWriteError("The Ogg page checksum does not match its contents.")


def _stored_crc(data: bytes, page: OggPage) -> int:
    """Return the checksum of one page with its checksum field set to zeros."""
    page_bytes = bytearray(data[page.start : page.body_end])
    page_bytes[CRC_OFFSET : CRC_OFFSET + CRC_LENGTH] = bytes(CRC_LENGTH)
    return _ogg_crc(bytes(page_bytes))


def _stored_checksum(data: bytes, page: OggPage) -> int:
    """Return the checksum the page header states."""
    return struct.unpack_from("<I", data, page.start + CRC_OFFSET)[0]


def _detect_codec(data: bytes, pages: Sequence[OggPage]) -> str:
    """Return the codec of the stream from its identification packet."""
    first = _assemble_packets(data, pages, 1)[0]
    if first.startswith(OPUS_HEAD_MAGIC):
        return "opus"
    if first.startswith(VORBIS_ID_MAGIC):
        return "vorbis"
    raise OggWriteError("The Ogg stream is neither Vorbis nor Opus.")


def _split_pages(
    pages: Sequence[OggPage], header_packets: int
) -> tuple[list[OggPage], list[OggPage]]:
    """Return the pages that carry the header packets and the pages that carry the audio."""
    header: list[OggPage] = []
    audio: list[OggPage] = []
    finished = 0
    for page in pages:
        if finished >= header_packets:
            audio.append(page)
            continue
        count = _packets_in_page(page.lacing)
        if finished + count > header_packets:
            raise OggWriteError(
                "The Ogg file holds a header packet that shares a page with an audio packet."
            )
        header.append(page)
        finished += count
        if finished == header_packets and _page_carries_extra_bytes(page, count):
            raise OggWriteError(
                "The Ogg file holds a header packet that shares a page with an audio packet."
            )
    return header, audio


def _page_carries_extra_bytes(page: OggPage, count: int) -> bool:
    """Return whether a page holds bytes after the last packet that ends on it.

    Those bytes belong to a packet that starts on the page and continues onto the next one.
    The writer cannot keep them when it rebuilds the header pages.
    """
    if count == 0:
        return False
    ends = [index for index, value in enumerate(page.lacing) if value < MAX_SEGMENTS_PER_PAGE]
    return ends[count - 1] < len(page.lacing) - 1


def _packets_in_page(lacing: bytes) -> int:
    """Return the number of packets that finish inside one page."""
    return sum(1 for length in lacing if length < MAX_SEGMENTS_PER_PAGE)


def _assemble_packets(data: bytes, pages: Sequence[OggPage], count: int) -> list[bytes]:
    """Return the first count packets of the stream, assembled across pages."""
    packets: list[bytes] = []
    pending = bytearray()
    for page in pages:
        pending, finished = _page_packets(data, page, pending)
        packets.extend(finished)
        if len(packets) >= count:
            return packets[:count]
    raise OggWriteError("The Ogg stream ended before its header packets were complete.")


def _page_packets(data: bytes, page: OggPage, pending: bytearray) -> tuple[bytearray, list[bytes]]:
    """Return the pending fragments and the packets that finish inside one page."""
    packets: list[bytes] = []
    position = 0
    for length in page.lacing:
        pending += data[page.body_start + position : page.body_start + position + length]
        position += length
        if len(pending) > MAX_HEADER_PACKET:
            raise OggWriteError("The Ogg header packet is larger than the writer allows.")
        if length < MAX_SEGMENTS_PER_PAGE:
            packets.append(bytes(pending))
            pending.clear()
    return pending, packets


def _render_comment(codec: str, original: bytes, fields: Mapping[str, str]) -> bytes:
    """Return the new comment packet with the written fields."""
    magic = VORBIS_COMMENT_MAGIC if codec == "vorbis" else OPUS_TAGS_MAGIC
    if not original.startswith(magic):
        raise OggWriteError("The Ogg comment packet has the wrong magic.")
    body = original[len(magic) :]
    suffix = b""
    if codec == "vorbis":
        if not body.endswith(VORBIS_FRAMING_BIT):
            raise OggWriteError("The Ogg comment packet has no Vorbis framing bit.")
        body = body[: -len(VORBIS_FRAMING_BIT)]
        suffix = VORBIS_FRAMING_BIT
    comment = parse_vorbis_comment(body)
    for name, value in fields.items():
        comment = replace_field(comment, name, [value])
    rendered = magic + render_vorbis_comment(comment) + suffix
    if len(rendered) > MAX_HEADER_PACKET:
        raise OggWriteError("The Ogg comment packet is larger than the writer allows.")
    return rendered


def _build_header_pages(
    codec: str, packets: Sequence[bytes], comment: bytes, serial: int
) -> list[bytes]:
    """Return the new header pages that carry the identification, comment, and setup packets."""
    first = _packets_into_pages([packets[0]], serial, 0, FLAG_BOS)
    rest = [comment]
    if codec == "vorbis":
        rest.append(packets[2])
    return first + _packets_into_pages(rest, serial, len(first), 0)


def _packets_into_pages(
    packets: Sequence[bytes], serial: int, sequence: int, flags: int
) -> list[bytes]:
    """Return the pages that carry the given packets."""
    lacing = _lace(packets)
    body = b"".join(packets)
    pages: list[bytes] = []
    position = 0
    segment = 0
    while segment < len(lacing):
        chunk = lacing[segment : segment + MAX_SEGMENTS_PER_PAGE]
        size = sum(chunk)
        page_flags = flags if segment == 0 else _continued_flag(lacing, segment)
        header = _page_header(serial, sequence, page_flags, len(chunk))
        page = header + chunk + body[position : position + size]
        pages.append(_with_crc(page))
        position += size
        segment += len(chunk)
        sequence += 1
    return pages


def _continued_flag(lacing: bytes, segment: int) -> int:
    """Return the continued flag for the page that starts at the given segment.

    The flag marks a page whose first packet carries on from the page before it. The previous
    page ends with a lacing value of 255 when that packet continues.
    """
    if lacing[segment - 1] == MAX_SEGMENTS_PER_PAGE:
        return FLAG_CONTINUED
    return 0


def _lace(packets: Sequence[bytes]) -> bytes:
    """Return the lacing values that mark the ends of the given packets."""
    values = bytearray()
    for packet in packets:
        values.extend([255] * (len(packet) // MAX_SEGMENTS_PER_PAGE))
        values.append(len(packet) % MAX_SEGMENTS_PER_PAGE)
    return bytes(values)


def _page_header(serial: int, sequence: int, flags: int, segment_count: int) -> bytes:
    """Return one page header with a zero checksum field and a zero granule position."""
    header = bytearray(HEADER_SIZE)
    header[0:4] = OGG_MAGIC
    header[FLAGS_OFFSET] = flags
    header[GRANULE_OFFSET : GRANULE_OFFSET + 8] = bytes(8)
    header[SERIAL_OFFSET : SERIAL_OFFSET + 4] = struct.pack("<I", serial)
    header[SEQUENCE_OFFSET : SEQUENCE_OFFSET + 4] = struct.pack("<I", sequence)
    header[LACING_OFFSET] = segment_count
    return bytes(header)


def _with_crc(page: bytes) -> bytes:
    """Return the page with its checksum field filled in."""
    checksum = _ogg_crc(page)
    return page[:CRC_OFFSET] + struct.pack("<I", checksum) + page[CRC_OFFSET + CRC_LENGTH :]


def _build_audio_pages(data: bytes, pages: Sequence[OggPage], sequence: int) -> list[bytes]:
    """Return the audio pages with a new page number and a new checksum."""
    built: list[bytes] = []
    for page in pages:
        header = bytearray(data[page.start : page.start + HEADER_SIZE])
        header[SEQUENCE_OFFSET : SEQUENCE_OFFSET + 4] = struct.pack("<I", sequence)
        header[CRC_OFFSET : CRC_OFFSET + CRC_LENGTH] = bytes(CRC_LENGTH)
        rebuilt = bytes(header) + page.lacing + data[page.body_start : page.body_end]
        built.append(_with_crc(rebuilt))
        sequence += 1
    return built
