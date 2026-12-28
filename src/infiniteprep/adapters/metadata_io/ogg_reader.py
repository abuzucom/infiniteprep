"""Read metadata, stream parameters, and Vorbis comments from Ogg audio files."""

from __future__ import annotations

import mmap
import os
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Final

from infiniteprep.adapters.metadata_io.flac_vorbis import (
    VorbisComment,
    parse_vorbis_comment,
)

OGG_MAGIC: Final[bytes] = b"OggS"
HEADER_SIZE: Final[int] = 27
MAX_PAGE_COUNT: Final[int] = 65536
# The page walk reads at most this many pages, so a crafted file cannot exhaust memory.
MAX_STREAM_PAGES: Final[int] = 100_000
MAX_PACKET_SIZE: Final[int] = 16 * 1024 * 1024
VORBIS_ID_MAGIC: Final[bytes] = b"\x01vorbis"
VORBIS_COMMENT_MAGIC: Final[bytes] = b"\x03vorbis"
OPUS_HEAD_MAGIC: Final[bytes] = b"OpusHead"
OPUS_TAGS_MAGIC: Final[bytes] = b"OpusTags"
OPUS_CLOCK_RATE: Final[int] = 48000


class OggFormatError(ValueError):
    """Raised when data does not conform to the Ogg specification."""


@dataclass(frozen=True)
class OggMetadata:
    """Metadata read from an Ogg Vorbis or Ogg Opus bitstream."""

    codec: str
    channels: int
    sample_rate: int
    duration: float
    bitrate: int
    comment: VorbisComment

    @property
    def vorbis_comment(self) -> VorbisComment:
        """Alias for comment attribute."""
        return self.comment


@dataclass(frozen=True)
class OggPage:
    """One Ogg page: its header fields, its lacing values, and the range of its body."""

    header_type: int
    granule: int
    serial: int
    sequence: int
    lacing: bytes
    start: int
    body_start: int
    body_end: int


def read_ogg_pages(data: bytes) -> list[OggPage]:
    """Return every page of the stream with its header fields and the range of its body."""
    pages: list[OggPage] = []
    offset = 0
    while offset < len(data):
        page = _read_page_at(data, offset)
        pages.append(page)
        offset = page.body_end
        if len(pages) > MAX_STREAM_PAGES:
            raise OggFormatError(f"The Ogg file holds more than {MAX_STREAM_PAGES} pages.")
    return pages


def _read_page_at(data: bytes, offset: int) -> OggPage:
    """Read the page at offset into its header fields and the range of its body."""
    header = _read_page_header(data, offset)
    segment_offset, segment_count = header[5], header[4]
    if segment_offset + segment_count > len(data):
        raise OggFormatError("Truncated Ogg segment table.")
    lacing = bytes(data[segment_offset : segment_offset + segment_count])
    body_end = segment_offset + segment_count + sum(lacing)
    if body_end > len(data):
        raise OggFormatError("Truncated Ogg page body.")
    return OggPage(
        header[0],
        header[1],
        header[2],
        header[3],
        lacing,
        offset,
        segment_offset + segment_count,
        body_end,
    )


def _read_page_header(data: bytes, offset: int) -> tuple[int, int, int, int, int, int]:
    """Read essential header fields and offset past the 27-byte header."""
    capture = data[offset : offset + len(OGG_MAGIC)]
    invalid_magic = len(capture) == len(OGG_MAGIC) and capture != OGG_MAGIC
    if invalid_magic:
        raise OggFormatError("Expected OggS capture pattern.")
    if offset + HEADER_SIZE > len(data):
        raise OggFormatError("Truncated Ogg page header.")
    version = data[offset + 4]
    if version != 0:
        raise OggFormatError(f"Unsupported Ogg version {version}; expected 0.")
    header_type = data[offset + 5]
    granule = struct.unpack_from("<q", data, offset + 6)[0]
    serial = struct.unpack_from("<I", data, offset + 14)[0]
    sequence = struct.unpack_from("<I", data, offset + 18)[0]
    segment_count = data[offset + 26]
    return (
        header_type,
        granule,
        serial,
        sequence,
        segment_count,
        offset + HEADER_SIZE,
    )


def _parse_page(data: bytes, offset: int) -> tuple[int, int, int, list[int], bytes, int]:
    """Parse one Ogg page at offset into header info, lacing, body, and next offset."""
    page_header = _read_page_header(data, offset)
    segment_offset, segment_count = page_header[5], page_header[4]
    if segment_offset + segment_count > len(data):
        raise OggFormatError("Truncated Ogg segment table.")
    lacing = list(data[segment_offset : segment_offset + segment_count])
    body_end = segment_offset + segment_count + sum(lacing)
    if body_end > len(data):
        raise OggFormatError("Truncated Ogg page body.")
    return (
        page_header[0],
        page_header[1],
        page_header[2],
        lacing,
        data[segment_offset + segment_count : body_end],
        body_end,
    )


def _extract_page_packets(
    lacing: list[int],
    body: bytes,
    pending: list[bytes],
    packets: list[bytes],
) -> None:
    """Consume lacing entries and body slices, appending completed packets."""
    body_position = 0
    # A running total keeps the size check linear. A packet near the cap spans tens of
    # thousands of segments, and a fresh sum per segment costs the square of that count.
    pending_size = sum(len(chunk) for chunk in pending)
    for segment_length in lacing:
        pending.append(body[body_position : body_position + segment_length])
        body_position += segment_length
        pending_size += segment_length
        if pending_size > MAX_PACKET_SIZE:
            raise OggFormatError(f"Packet size exceeds {MAX_PACKET_SIZE} bytes.")
        if segment_length < 255:
            packets.append(b"".join(pending))
            pending.clear()
            pending_size = 0


def _validate_continuation(flags: int, has_pending: bool) -> None:
    """Raise OggFormatError if the continuation flag does not match pending state."""
    is_continued = bool(flags & 0x01)
    if is_continued and not has_pending:
        raise OggFormatError("Continuation flag set without pending packet fragment.")
    if has_pending and not is_continued:
        raise OggFormatError("Continuation flag missing after a pending packet fragment.")


def _assemble_stream_headers(data: bytes) -> tuple[int, list[bytes]]:
    """Assemble the first two packets for the first logical stream."""
    offset = 0
    page_count = 0
    target_serial = -1
    packets: list[bytes] = []
    pending: list[bytes] = []
    while offset < len(data) and len(packets) < 2:
        if page_count >= MAX_PAGE_COUNT:
            raise OggFormatError(f"Page count exceeded maximum limit {MAX_PAGE_COUNT}.")
        page_info = _parse_page(data, offset)
        offset = page_info[5]
        page_count += 1
        serial = page_info[2]
        if target_serial == -1:
            target_serial = serial
        if serial != target_serial:
            continue
        _validate_continuation(page_info[0], bool(pending))
        _extract_page_packets(page_info[3], page_info[4], pending, packets)
    if len(packets) < 2:
        raise OggFormatError("Stream ended before header packets could be assembled.")
    return target_serial, packets


def _check_page_for_granule(data: bytes, position: int, target_serial: int) -> int | None:
    """Validate page header at position and return granule if it belongs to target_serial."""
    if position + HEADER_SIZE > len(data):
        return None
    if data[position + 4] != 0:
        return None
    serial = struct.unpack_from("<I", data, position + 14)[0]
    if serial != target_serial:
        return None
    segment_count = data[position + 26]
    segment_end = position + HEADER_SIZE + segment_count
    if segment_end > len(data):
        return None
    body_size = sum(data[position + HEADER_SIZE : segment_end])
    if segment_end + body_size > len(data):
        return None
    granule = struct.unpack_from("<q", data, position + 6)[0]
    return granule if granule >= 0 else None


def _find_last_granule(data: bytes, target_serial: int) -> int:
    """Scan backwards from file end to locate the last page granule of the stream."""
    search_end = len(data)
    while search_end >= HEADER_SIZE:
        position = data.rfind(OGG_MAGIC, 0, search_end)
        if position == -1:
            break
        granule = _check_page_for_granule(data, position, target_serial)
        if granule is not None:
            return granule
        search_end = position
    raise OggFormatError("Could not find the last page of the logical stream.")


def _parse_vorbis_id(packet: bytes) -> tuple[int, int, int]:
    """Parse channels, sample rate, and nominal bitrate from a Vorbis ID packet."""
    if len(packet) < 30:
        raise OggFormatError("Invalid Vorbis identification header packet.")
    version = struct.unpack_from("<I", packet, 7)[0]
    if version != 0:
        raise OggFormatError(f"Unsupported Vorbis version {version}; expected 0.")
    channels = packet[11]
    if channels == 0:
        raise OggFormatError("Vorbis channels must be greater than zero.")
    sample_rate = struct.unpack_from("<I", packet, 12)[0]
    if sample_rate == 0:
        raise OggFormatError("Vorbis sample rate must be greater than zero.")
    nominal_bitrate = struct.unpack_from("<i", packet, 20)[0]
    return channels, sample_rate, nominal_bitrate


def _parse_opus_head(packet: bytes) -> tuple[int, int, int]:
    """Parse channels, pre-skip, and input sample rate from an OpusHead packet."""
    if len(packet) < 19:
        raise OggFormatError("Invalid OpusHead identification header packet.")
    channels = packet[9]
    if channels == 0:
        raise OggFormatError("Opus channels must be greater than zero.")
    pre_skip = struct.unpack_from("<H", packet, 10)[0]
    input_rate = struct.unpack_from("<I", packet, 12)[0]
    sample_rate = input_rate if input_rate > 0 else OPUS_CLOCK_RATE
    return channels, pre_skip, sample_rate


def _parse_comment_packet(codec: str, packet: bytes) -> VorbisComment:
    """Parse the comment packet payload using parse_vorbis_comment."""
    magic = VORBIS_COMMENT_MAGIC if codec == "vorbis" else OPUS_TAGS_MAGIC
    if not packet.startswith(magic):
        name = "Vorbis comment" if codec == "vorbis" else "OpusTags"
        raise OggFormatError(f"Invalid {name} packet magic.")
    body = packet[len(magic) :]
    try:
        return parse_vorbis_comment(body)
    except ValueError as exc:
        raise OggFormatError(f"Damaged Vorbis comment data: {exc}") from exc


def _calculate_duration(codec: str, granule: int, sample_rate: int, pre_skip: int) -> float:
    """Calculate stream duration in seconds from final granule position."""
    if codec == "vorbis":
        return granule / sample_rate
    granule_diff = granule - pre_skip
    if granule_diff <= 0:
        return 0.0
    return granule_diff / OPUS_CLOCK_RATE


def _calculate_bitrate(nominal_bitrate: int, duration: float, file_size: int) -> int:
    """Determine bitrate from nominal bitrate or overall file size and duration."""
    if nominal_bitrate > 0:
        return nominal_bitrate
    if duration > 0:
        return round((file_size * 8) / duration)
    return 0


def _parse_codec_info(packet: bytes) -> tuple[str, int, int, int, int]:
    """Identify codec and extract channels, sample rate, nominal bitrate, pre-skip."""
    if packet.startswith(VORBIS_ID_MAGIC):
        channels, rate, nominal = _parse_vorbis_id(packet)
        return "vorbis", channels, rate, nominal, 0
    if packet.startswith(OPUS_HEAD_MAGIC):
        channels, pre_skip, rate = _parse_opus_head(packet)
        return "opus", channels, rate, 0, pre_skip
    raise OggFormatError("First logical stream is neither Vorbis nor Opus.")


def read_ogg(source: bytes | Path | str) -> OggMetadata:
    """Read metadata, codec parameters, and comments from Ogg Vorbis or Opus data.

    A path is memory-mapped, not read whole. The reader touches only the header pages at
    the start and the pages it scans back from the end, so a large file costs little memory.
    """
    if isinstance(source, str | Path):
        return _read_ogg_file(Path(source))
    if not isinstance(source, bytes):
        raise TypeError("Ogg source must be bytes, Path, or str.")
    return _read_ogg_data(source)


def _read_ogg_file(path: Path) -> OggMetadata:
    """Map the file read-only and parse it without loading the whole file."""
    with path.open("rb") as handle:
        if os.fstat(handle.fileno()).st_size == 0:
            # mmap refuses an empty file. An empty file holds no Ogg page.
            raise OggFormatError("Ogg file is empty.")
        with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
            return _read_ogg_data(mapped)


def _read_ogg_data(raw: bytes | mmap.mmap) -> OggMetadata:
    """Parse Ogg data held in memory or mapped from a file."""
    serial, packets = _assemble_stream_headers(raw)
    info = _parse_codec_info(packets[0])
    comment = _parse_comment_packet(info[0], packets[1])
    granule = _find_last_granule(raw, serial)
    duration = _calculate_duration(info[0], granule, info[2], info[4])
    bitrate = _calculate_bitrate(info[3], duration, len(raw))
    return OggMetadata(info[0], info[1], info[2], duration, bitrate, comment)


def read_ogg_comment(data: bytes | mmap.mmap) -> VorbisComment:
    """Return the comment of Ogg data. The read touches only the header pages."""
    _serial, packets = _assemble_stream_headers(data)
    return _parse_comment_packet(_parse_codec_info(packets[0])[0], packets[1])


def read_ogg_metadata(source: bytes | Path | str) -> OggMetadata:
    """Read metadata, codec parameters, and comments from Ogg Vorbis or Opus data."""
    return read_ogg(source)


def find_ogg_payload(data: bytes) -> tuple[tuple[int, int], ...]:
    """Return the byte range of every page body that holds an audio packet.

    The page headers and the identification, comment, and setup packets stay out of the ranges.
    A tag write renumbers the pages and recomputes their checksums, so those bytes change while
    the audio packets keep the same bytes.
    """
    pages = read_ogg_pages(data)
    header_packets = _header_packet_count(data)
    ranges: list[tuple[int, int]] = []
    finished = 0
    for page in pages:
        if finished < header_packets:
            finished += _packets_in_page(page.lacing)
            continue
        ranges.append((page.body_start, page.body_end))
    return tuple(ranges)


def _packets_in_page(lacing: bytes) -> int:
    """Return the number of packets that finish inside one page."""
    return sum(1 for length in lacing if length < 255)


def _header_packet_count(data: bytes) -> int:
    """Return the number of header packets the stream holds."""
    _serial, packets = _assemble_stream_headers(data)
    if packets[0].startswith(OPUS_HEAD_MAGIC):
        return 2
    if packets[0].startswith(VORBIS_ID_MAGIC):
        return 3
    raise OggFormatError("The Ogg stream is neither Vorbis nor Opus.")


def read_ogg_from_handle(handle: BinaryIO) -> OggMetadata:
    """Read Ogg metadata from an open file.

    The map comes from the handle, so the file cannot be replaced between the
    check and the read.
    """
    if os.fstat(handle.fileno()).st_size == 0:
        # mmap refuses an empty file. An empty file holds no Ogg page.
        raise OggFormatError("Ogg file is empty.")
    with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
        return _read_ogg_data(mapped)
