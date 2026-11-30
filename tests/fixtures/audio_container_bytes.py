"""Byte builders for MP3, RIFF WAVE, and AIFF test files, written from the container layouts."""

from __future__ import annotations

import struct

# Two MPEG-1 Layer III frame headers with zeroed side data stand in for audio. The codec under
# test never decodes audio, so the bytes only need to survive a tag rewrite unchanged.
MP3_AUDIO = (b"\xff\xfb\x90\x00" + bytes(413)) * 2
ID3V1_TAG = b"TAG" + b"Title".ljust(30, b"\x00") + bytes(94) + b"\xff"
PCM_SAMPLES = bytes(range(256)) * 4
# fmt chunk body for 2-channel, 44.1 kHz, 16-bit PCM.
WAV_FMT_BODY = struct.pack("<HHIIHH", 1, 2, 44100, 44100 * 4, 4, 16)
# COMM chunk body for 2-channel, 1024 frames, 16-bit, with an 80-bit 44.1 kHz rate.
AIFF_COMM_BODY = struct.pack(">hIh", 2, 1024, 16) + b"\x40\x0e\xac\x44" + bytes(6)


def riff_chunk(chunk_id: bytes, body: bytes) -> bytes:
    """Build one little-endian RIFF chunk with its pad byte."""
    return chunk_id + struct.pack("<I", len(body)) + body + (b"\x00" if len(body) % 2 else b"")


def iff_chunk(chunk_id: bytes, body: bytes) -> bytes:
    """Build one big-endian IFF chunk with its pad byte."""
    return chunk_id + struct.pack(">I", len(body)) + body + (b"\x00" if len(body) % 2 else b"")


def wav_file(*chunks: bytes) -> bytes:
    """Wrap chunks in a RIFF WAVE header."""
    payload = b"WAVE" + b"".join(chunks)
    return b"RIFF" + struct.pack("<I", len(payload)) + payload


def aiff_file(*chunks: bytes, form_type: bytes = b"AIFF") -> bytes:
    """Wrap chunks in an IFF FORM header of the given form type."""
    payload = form_type + b"".join(chunks)
    return b"FORM" + struct.pack(">I", len(payload)) + payload


def basic_wav(*extra_chunks: bytes) -> bytes:
    """Build a WAV with fmt and data chunks followed by extra_chunks."""
    fmt = riff_chunk(b"fmt ", WAV_FMT_BODY)
    return wav_file(fmt, riff_chunk(b"data", PCM_SAMPLES), *extra_chunks)


def basic_aiff(*extra_chunks: bytes, form_type: bytes = b"AIFF") -> bytes:
    """Build an AIFF with COMM and SSND chunks followed by extra_chunks."""
    ssnd = iff_chunk(b"SSND", bytes(8) + PCM_SAMPLES)
    return aiff_file(iff_chunk(b"COMM", AIFF_COMM_BODY), ssnd, *extra_chunks, form_type=form_type)


# Fixed text widths from EBU Tech 3285 for the broadcast wave extension chunk.
BEXT_TEXT_WIDTH = 256
BEXT_NAME_WIDTH = 32
BEXT_DATE_WIDTH = 10
BEXT_TIME_WIDTH = 8
BEXT_VERSION_WIDTH = 2
BEXT_UMID_WIDTH = 64
BEXT_RESERVED_WIDTH = 180
# Fixed widths from the AES cart chunk layout.
CART_TEXT_WIDTH = 64
CART_DATE_WIDTH = 10
CART_TIME_WIDTH = 8
CART_TIMER_COUNT = 8
CART_RESERVED_WIDTH = 276
SAMPLER_HEADER_FIELDS = 9
SAMPLER_LOOP_FIELDS = 6
UNKNOWN_CHUNK_ID = b"ZZZZ"
IXML_BODY = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b"<BWFXML><PROJECT>Night Drive</PROJECT><SCENE>Club</SCENE>"
    b"<TAKE>1</TAKE><NOTE>Vinyl rip</NOTE></BWFXML>"
)
DISP_BODY = b"Night Drive (Original Mix)\x00"
CART_TAG_TEXT = b"Vinyl rip from the 1998 pressing"


def _fixed(text: bytes, width: int) -> bytes:
    """Return text cut to width and padded with NUL bytes."""
    return text[:width].ljust(width, b"\x00")


def bext_body() -> bytes:
    """Build an EBU Tech 3285 BEXT body with one time reference and a UMID."""
    return b"".join(
        (
            _fixed(b"Live take from the booth", BEXT_TEXT_WIDTH),
            _fixed(b"InfinitePrep", BEXT_NAME_WIDTH),
            _fixed(b"REC-001", BEXT_NAME_WIDTH),
            _fixed(b"2026-11-19", BEXT_DATE_WIDTH),
            _fixed(b"20:15:00", BEXT_TIME_WIDTH),
            struct.pack("<I", 48000),
            struct.pack("<I", 0),
            struct.pack("<H", BEXT_VERSION_WIDTH),
            bytes(range(BEXT_UMID_WIDTH)),
            struct.pack("<h", -23),
            struct.pack("<h", 8),
            struct.pack("<h", -180),
            struct.pack("<h", -210),
            struct.pack("<h", -260),
            bytes(BEXT_RESERVED_WIDTH),
        )
    )


def cart_body() -> bytes:
    """Build an AES cart body with the fixed text fields and one post timer block."""
    return b"".join(
        (
            b"0100",
            _fixed(b"Night Drive", CART_TEXT_WIDTH),
            _fixed(b"Moodymann", CART_TEXT_WIDTH),
            _fixed(b"KDJ-24", CART_TEXT_WIDTH),
            _fixed(b"KDJ", CART_TEXT_WIDTH),
            _fixed(b"Music", CART_TEXT_WIDTH),
            _fixed(b"House", CART_TEXT_WIDTH),
            _fixed(b"", CART_TEXT_WIDTH),
            _fixed(b"2026-11-19", CART_DATE_WIDTH),
            _fixed(b"20:15:00", CART_TIME_WIDTH),
            _fixed(b"", CART_DATE_WIDTH),
            _fixed(b"", CART_TIME_WIDTH),
            _fixed(b"InfinitePrep", CART_TEXT_WIDTH),
            _fixed(b"0.98.2", CART_TEXT_WIDTH),
            _fixed(b"Vinyl rip", CART_TEXT_WIDTH),
            struct.pack("<h", -23),
            *(struct.pack("<I", 0) for _ in range(CART_TIMER_COUNT)),
            bytes(CART_RESERVED_WIDTH),
            _fixed(b"", CART_TEXT_WIDTH),
            b"TAG",
            struct.pack("<I", len(CART_TAG_TEXT) + 1),
            CART_TAG_TEXT + b"\x00",
        )
    )


def smpl_body() -> bytes:
    """Build a sampler body with one forward loop over the first frames."""
    header = struct.pack(f"<{SAMPLER_HEADER_FIELDS}I", 0, 0, 22675, 60, 0, 0, 0, 1, 0)
    loop = struct.pack(f"<{SAMPLER_LOOP_FIELDS}I", 0, 0, 0, 4096, 0, 1)
    return header + loop


def wav_cue_body() -> bytes:
    """Build a WAV cue body with one cue point in the data chunk."""
    cue_point = struct.pack("<II4sIII", 1, 0, b"data", 0, 0, 2048)
    return struct.pack("<I", 1) + cue_point


def aiff_cue_body() -> bytes:
    """Build an AIFF cue body with one named cue point, padded to an even length."""
    name = _fixed(b"\x05Intro", 6)
    return struct.pack(">H", 1) + name + struct.pack(">I", 2048)


def metadata_chunk_ids(aiff: bool = False) -> tuple[bytes, ...]:
    """Return the broadcast metadata chunk IDs the fixture writes for one container."""
    cue = b"CUE " if aiff else b"cue "
    return (b"BEXT", b"CART", b"iXML", b"SMPL", cue, b"DISP", UNKNOWN_CHUNK_ID)


def wav_with_metadata_chunks(tag: bytes) -> bytes:
    """Build a WAV with the broadcast metadata chunks on both sides of the tag chunk."""
    return wav_file(
        riff_chunk(b"fmt ", WAV_FMT_BODY),
        riff_chunk(b"BEXT", bext_body()),
        riff_chunk(b"CART", cart_body()),
        riff_chunk(b"iXML", IXML_BODY),
        riff_chunk(b"id3 ", tag),
        riff_chunk(b"data", PCM_SAMPLES),
        riff_chunk(b"cue ", wav_cue_body()),
        riff_chunk(b"SMPL", smpl_body()),
        riff_chunk(b"DISP", DISP_BODY),
        riff_chunk(UNKNOWN_CHUNK_ID, bytes(range(32))),
    )


def aiff_with_metadata_chunks(tag: bytes) -> bytes:
    """Build an AIFF with the broadcast metadata chunks on both sides of the tag chunk."""
    return aiff_file(
        iff_chunk(b"COMM", AIFF_COMM_BODY),
        iff_chunk(b"BEXT", bext_body()),
        iff_chunk(b"CART", cart_body()),
        iff_chunk(b"iXML", IXML_BODY),
        iff_chunk(b"ID3 ", tag),
        iff_chunk(b"SSND", bytes(8) + PCM_SAMPLES),
        iff_chunk(b"CUE ", aiff_cue_body()),
        iff_chunk(b"SMPL", smpl_body()),
        iff_chunk(b"DISP", DISP_BODY),
        iff_chunk(UNKNOWN_CHUNK_ID, bytes(range(32))),
    )
