"""Tests for an M4A write that keeps the movie size and for the metadata atom it targets."""

from __future__ import annotations

from infiniteprep.adapters.metadata_io.mp4_reader import read_mp4
from infiniteprep.adapters.metadata_io.mp4_writer import write_m4a_tags
from tests.fixtures.mp4_bytes import atom, data_atom, item, udta
from tests.unit.test_mp4_writer_relocation import assert_chunks_follow_media, build_m4a

FREE_BYTES = 512
ARTIST_KEY = "\xa9ART"
UDTA_HEADER_BYTES = 8


def read_artist(data: bytes) -> tuple[str, ...]:
    """Return the artist values the app reads from the file."""
    return next(tag.values for tag in read_mp4(data).tags if tag.key == ARTIST_KEY)


def build_meta(name: bytes, text: bytes) -> bytes:
    """Return a meta atom that holds one text item."""
    return udta(item(name, data_atom(1, text)))[UDTA_HEADER_BYTES:]


def test_equal_size_write_keeps_offsets() -> None:
    """A value of the same length leaves the free atom and every chunk offset in place."""
    data = build_m4a(free_bytes=FREE_BYTES)
    first = write_m4a_tags(data, {"artist": "First"})
    second = write_m4a_tags(first, {"artist": "Other"})
    assert len(second) == len(first)
    assert read_artist(second) == ("Other",)
    assert_chunks_follow_media(data, second)


def test_repeated_write_is_identical() -> None:
    """Writing the stored value again returns the same bytes."""
    first = write_m4a_tags(build_m4a(free_bytes=FREE_BYTES), {"artist": "First"})
    assert write_m4a_tags(first, {"artist": "First"}) == first


def test_movie_level_meta_is_kept() -> None:
    """A meta atom directly in the movie keeps its bytes, and the reader finds the new value."""
    movie_meta = build_meta(b"\xa9cmt", b"Movie note")
    written = write_m4a_tags(build_m4a(tags=movie_meta), {"artist": "Artist"})
    assert read_artist(written) == ("Artist",)
    assert written.count(movie_meta) == 1


def test_later_udta_meta_is_kept() -> None:
    """The write targets the first user data atom, which is the one the reader reads."""
    later = udta(item(b"\xa9cmt", data_atom(1, b"Later note")))
    data = build_m4a(tags=atom(b"udta") + later)
    written = write_m4a_tags(data, {"artist": "Artist"})
    assert read_artist(written) == ("Artist",)
    assert written.count(later) == 1
