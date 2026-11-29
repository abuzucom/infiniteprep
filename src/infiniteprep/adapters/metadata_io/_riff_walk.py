"""Walk RIFF and IFF chunk layouts without copying their bodies.

The walk records the first overrun instead of raising one. Each caller keeps its
own error type and message, so the container and properties readers stay
independent.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Final

CHUNK_ID_SIZE: Final[int] = 4
CHUNK_HEADER_SIZE: Final[int] = 8
FORM_HEADER_SIZE: Final[int] = 12
CHUNK_ALIGNMENT: Final[int] = 2


@dataclass(frozen=True)
class ChunkSpan:
    """One chunk: its ID, its header offset, its payload bounds, and the next offset."""

    chunk_id: bytes
    start: int
    payload_start: int
    payload_end: int
    stop: int


@dataclass(frozen=True)
class ChunkWalk:
    """The chunks a walk reached, the offset it stopped at, and the first damaged chunk."""

    spans: tuple[ChunkSpan, ...]
    stop: int
    damage: ChunkSpan | None
    capped: bool


def form_end(
    data: bytes, *, magic: bytes, form_types: frozenset[bytes], size_format: str
) -> int | None:
    """Return where the declared form size ends within data, or None for a wrong header."""
    if len(data) < FORM_HEADER_SIZE or data[: len(magic)] != magic:
        return None
    if data[CHUNK_HEADER_SIZE:FORM_HEADER_SIZE] not in form_types:
        return None
    declared = struct.unpack(size_format, data[CHUNK_ID_SIZE:CHUNK_HEADER_SIZE])[0]
    return min(CHUNK_HEADER_SIZE + declared, len(data))


def _read_span(data: bytes, offset: int, end: int, size_format: str) -> ChunkSpan:
    """Return the span of the chunk at offset, clamped to end."""
    chunk_id = data[offset : offset + CHUNK_ID_SIZE]
    size_field = data[offset + CHUNK_ID_SIZE : offset + CHUNK_HEADER_SIZE]
    size = struct.unpack(size_format, size_field)[0]
    payload_start = offset + CHUNK_HEADER_SIZE
    payload_end = payload_start + size
    # A final chunk may omit its pad byte, so the next offset never passes end.
    return ChunkSpan(
        chunk_id, offset, payload_start, payload_end, min(payload_end + size % CHUNK_ALIGNMENT, end)
    )


def walk_form_chunks(
    data: bytes,
    start: int,
    end: int,
    size_format: str,
    *,
    max_chunks: int | None = None,
) -> ChunkWalk:
    """Walk the chunks between start and end, recording the first overrun and stopping."""
    spans: list[ChunkSpan] = []
    offset = start
    end = min(end, len(data))
    while offset + CHUNK_HEADER_SIZE <= end:
        if max_chunks is not None and len(spans) >= max_chunks:
            return ChunkWalk(tuple(spans), offset, None, True)
        span = _read_span(data, offset, end, size_format)
        spans.append(span)
        if span.stop < span.payload_end:
            return ChunkWalk(tuple(spans), span.stop, span, False)
        offset = span.stop
    return ChunkWalk(tuple(spans), min(offset, end), None, False)
