"""Error type and message checks for the shared RIFF and IFF chunk walker."""

from __future__ import annotations

import struct

import pytest

from infiniteprep.adapters.metadata_io import _riff_walk
from infiniteprep.adapters.metadata_io.audio_properties import (
    MAX_CHUNKS,
    AudioPropertiesError,
    find_aiff_payload,
    find_wav_payload,
    read_wav_stream,
)
from infiniteprep.adapters.metadata_io.id3_containers import (
    AudioContainerError,
    read_aiff_tag,
    read_wav_tag,
)
from infiniteprep.adapters.metadata_io.metadata_tag_adapter import _riff_chunk_spans
from tests.fixtures.audio_container_bytes import (
    PCM_SAMPLES,
    WAV_FMT_BODY,
    aiff_file,
    basic_aiff,
    basic_wav,
    iff_chunk,
    riff_chunk,
    wav_file,
)

OVERRUN_SIZE = 4096
OVERRUN_BODY = b"short"


def overrun_chunk(chunk_id: bytes) -> bytes:
    """Return a chunk that declares more bytes than it holds."""
    return chunk_id + struct.pack("<I", OVERRUN_SIZE) + OVERRUN_BODY


def test_walker_records_damage_and_stops() -> None:
    """The walker records the damaged chunk and stops after it."""
    good = riff_chunk(b"INAM", b"Title\x00")
    walk = _riff_walk.walk_form_chunks(good + overrun_chunk(b"JUNK"), 0, 10_000, "<I")
    assert walk.damage is not None
    assert walk.damage.chunk_id == b"JUNK"
    assert [span.chunk_id for span in walk.spans] == [b"INAM", b"JUNK"]
    assert walk.capped is False


def test_walker_reports_clean_form() -> None:
    """A clean walk reports no damage and stops at the end bound."""
    good = riff_chunk(b"INAM", b"Title\x00")
    walk = _riff_walk.walk_form_chunks(good, 0, len(good), "<I")
    assert walk.damage is None
    assert walk.stop == len(good)
    assert len(walk.spans) == 1


def test_walker_reports_the_chunk_cap() -> None:
    """The walker stops at the cap and says so."""
    data = riff_chunk(b"JUNK", b"\x00\x00") * 3
    walk = _riff_walk.walk_form_chunks(data, 0, len(data), "<I", max_chunks=2)
    assert walk.capped is True
    assert len(walk.spans) == 2


def test_walker_clamps_the_final_pad() -> None:
    """An odd final body without its pad byte stops at the end bound."""
    data = b"JUNK" + struct.pack("<I", 3) + b"abc"
    walk = _riff_walk.walk_form_chunks(data, 0, len(data), "<I")
    assert walk.damage is None
    assert walk.spans[0].stop == len(data)


def test_form_end_rejects_wrong_magic() -> None:
    """A wrong magic yields no form end."""
    data = b"RIFX" + struct.pack("<I", 4) + b"WAVE"
    end = _riff_walk.form_end(
        data, magic=b"RIFF", form_types=frozenset({b"WAVE"}), size_format="<I"
    )
    assert end is None


def test_form_end_bounds_declared_size() -> None:
    """A declared size past the data yields the data length."""
    data = b"RIFF" + struct.pack("<I", 4096) + b"WAVE" + b"\x00" * 4
    end = _riff_walk.form_end(
        data, magic=b"RIFF", form_types=frozenset({b"WAVE"}), size_format="<I"
    )
    assert end == len(data)


def test_wav_tag_read_names_chunk() -> None:
    """A chunk past the end raises AudioContainerError with the chunk and the file type."""
    source = basic_wav(overrun_chunk(b"JUNK"))
    with pytest.raises(AudioContainerError, match="'JUNK' chunk runs past the end; the WAV"):
        read_wav_tag(source)


def test_aiff_tag_read_names_chunk() -> None:
    """An AIFF chunk past the end raises AudioContainerError with the chunk and the type."""
    source = basic_aiff(overrun_chunk(b"ID3 "))
    with pytest.raises(AudioContainerError, match="'ID3 ' chunk runs past the end; the AIFF"):
        read_aiff_tag(source)


def test_payload_scan_reports_short_chunk() -> None:
    """A payload scan raises AudioPropertiesError when a chunk passes the form end."""
    source = basic_wav(overrun_chunk(b"JUNK"))
    with pytest.raises(AudioPropertiesError, match="chunk runs past the end of the form"):
        find_wav_payload(source)


def test_payload_scan_reports_chunk_cap() -> None:
    """A form with more chunks than the cap raises AudioPropertiesError."""
    filler = riff_chunk(b"JUNK", b"\x00\x00")
    source = wav_file(riff_chunk(b"fmt ", WAV_FMT_BODY), *[filler] * (MAX_CHUNKS + 1))
    with pytest.raises(AudioPropertiesError, match="too many chunks to verify"):
        find_wav_payload(source)


def test_stream_read_clamps_short_chunk() -> None:
    """A plain stream read keeps the real bytes of a chunk that declares too many."""
    source = basic_wav(overrun_chunk(b"JUNK"))
    stream = read_wav_stream(source)
    assert stream.properties.channels == 2


def test_subchunk_walk_raises_on_damage() -> None:
    """The RIFF subchunk walk raises ValueError with the WAV damage message."""
    with pytest.raises(ValueError, match="Malformed WAV file: RIFF subchunk size"):
        _riff_chunk_spans(overrun_chunk(b"JUNK"), 0)


def test_subchunk_walk_keeps_prior_chunks() -> None:
    """The subchunk walk returns the readable chunks when damage ends the walk."""
    good = riff_chunk(b"INAM", b"Title\x00")
    spans = _riff_chunk_spans(good + overrun_chunk(b"JUNK"), 0, stop_at_damage=True)
    assert [span[0] for span in spans] == [b"INAM"]


def test_subchunk_walk_reports_declared_ends() -> None:
    """The subchunk walk reports the declared payload end and the padded chunk end."""
    odd = riff_chunk(b"INAM", b"Title!\x00")
    spans = _riff_chunk_spans(odd, 0)
    chunk_id, payload_start, payload_end, chunk_end = spans[0]
    assert chunk_id == b"INAM"
    assert payload_end - payload_start == len(b"Title!\x00")
    assert chunk_end == len(odd)


def test_walker_accepts_late_start() -> None:
    """A walk from a late offset reads the subchunks of an INFO payload."""
    body = b"INFO" + riff_chunk(b"ICMT", b"Note\x00")
    spans = _riff_chunk_spans(body, 4)
    assert [span[0] for span in spans] == [b"ICMT"]


def test_aiff_scan_reads_big_endian() -> None:
    """An AIFF payload scan reads big-endian sizes that a little-endian read would overrun."""
    sound = bytes(range(256))
    source = aiff_file(iff_chunk(b"SSND", bytes(8) + sound))
    sound_start = source.index(sound)
    spans = find_aiff_payload(source)
    assert spans == ((sound_start, sound_start + len(sound)),)
    walk = _riff_walk.walk_form_chunks(source, 12, len(source), "<I")
    assert walk.damage is not None


def test_wav_walker_allows_missing_pad() -> None:
    """A final chunk without its pad byte stays inside the form."""
    odd_tail = b"JUNK" + struct.pack("<I", 3) + b"abc"
    source = wav_file(riff_chunk(b"fmt ", WAV_FMT_BODY), riff_chunk(b"data", PCM_SAMPLES))
    source += odd_tail
    source = b"RIFF" + struct.pack("<I", len(source) - 8) + source[8:]
    assert read_wav_stream(source).properties.channels == 2


def test_aiff_walker_keeps_odd_pad() -> None:
    """An odd AIFF chunk keeps its pad byte inside the form bound."""
    source = basic_aiff(iff_chunk(b"ANNO", b"note!"))
    spans = find_aiff_payload(source)
    start = source.index(PCM_SAMPLES)
    assert spans == ((start, start + len(PCM_SAMPLES)),)
