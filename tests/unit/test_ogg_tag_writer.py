"""Behavioral tests for writing Vorbis comment tags to Ogg Vorbis and Ogg Opus bytes.

A tag write rebuilds the header pages, renumbers every page, and recomputes every page
checksum. The audio packets keep their bytes.
"""

from __future__ import annotations

import struct
from collections.abc import Callable
from pathlib import Path

import pytest

from infiniteprep.adapters.metadata_io import ogg_writer
from infiniteprep.adapters.metadata_io.audio_payload import compute_audio_payload_digest
from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.adapters.metadata_io.ogg_reader import (
    MAX_STREAM_PAGES,
    OggFormatError,
    OggPage,
    find_ogg_payload,
    read_ogg,
    read_ogg_pages,
)
from infiniteprep.adapters.metadata_io.ogg_writer import (
    FLAG_CONTINUED,
    OggWriteError,
    write_ogg_tags,
)
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import AudioFormat, FieldName, OperationStatus
from infiniteprep.domain.models import FileAsset
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.review_service import ReviewService
from infiniteprep.services.write_service import WriteService
from tests.fixtures import synthetic_audio as sa
from tests.fixtures.ogg_bytes import make_ogg_page

STORED_FIELDS: dict[str, str] = {
    FieldName.ARTIST.value: "Artist",
    FieldName.TITLE.value: "Title",
    FieldName.MIX_NAME.value: "Mix Name",
    FieldName.REMIXER.value: "Remixer",
    FieldName.RELEASE_TITLE.value: "Album",
    FieldName.LABEL.value: "Label",
    FieldName.CATALOG_NUMBER.value: "CAT001",
    FieldName.TRACK_NUMBER.value: "3/12",
    FieldName.DISC_NUMBER.value: "1/2",
    FieldName.VINYL_POSITION.value: "A1",
    FieldName.GENRE.value: "House",
    FieldName.STYLE.value: "Deep",
    FieldName.BPM.value: "128",
    FieldName.KEY.value: "8A",
    FieldName.YEAR.value: "2020",
    FieldName.ACOUSTID_ID.value: "acoustid-1",
    FieldName.MB_RECORDING_ID.value: "mb-track-1",
    FieldName.MB_RELEASE_ID.value: "mb-album-1",
    FieldName.DISCOGS_RELEASE_ID.value: "discogs-1",
}
# The Vorbis comment names the writer stores each field under.
COMMENT_NAMES: dict[str, str] = {
    FieldName.ARTIST.value: "ARTIST",
    FieldName.TITLE.value: "TITLE",
    FieldName.MIX_NAME.value: "SUBTITLE",
    FieldName.REMIXER.value: "REMIXER",
    FieldName.RELEASE_TITLE.value: "ALBUM",
    FieldName.LABEL.value: "LABEL",
    FieldName.CATALOG_NUMBER.value: "CATALOGNUMBER",
    FieldName.TRACK_NUMBER.value: "TRACKNUMBER",
    FieldName.DISC_NUMBER.value: "DISCNUMBER",
    FieldName.VINYL_POSITION.value: "VINYLTRACK",
    FieldName.GENRE.value: "GENRE",
    FieldName.STYLE.value: "STYLE",
    FieldName.BPM.value: "BPM",
    FieldName.KEY.value: "INITIALKEY",
    FieldName.YEAR.value: "DATE",
    FieldName.ACOUSTID_ID.value: "ACOUSTID_ID",
    FieldName.MB_RECORDING_ID.value: "MUSICBRAINZ_TRACKID",
    FieldName.MB_RELEASE_ID.value: "MUSICBRAINZ_ALBUMID",
    FieldName.DISCOGS_RELEASE_ID.value: "DISCOGS_RELEASE_ID",
}


def _comment_fields() -> dict[str, str]:
    """Return the written fields under their Vorbis comment names."""
    return {COMMENT_NAMES[field]: value for field, value in STORED_FIELDS.items()}


def _page_checksums_are_valid(data: bytes) -> bool:
    """Return whether every page of the file carries the checksum of its contents."""
    for page in read_ogg_pages(data):
        body = bytearray(data[page.start : page.body_end])
        body[22:26] = bytes(4)
        stored = struct.unpack_from("<I", data, page.start + 22)[0]
        if sa._ogg_crc(bytes(body)) != stored:
            return False
    return True


def _set_serial(data: bytes, page_index: int, serial: int) -> bytes:
    """Return the file with the serial of one page changed and its checksum recomputed."""
    raw = bytearray(data)
    page = read_ogg_pages(bytes(raw))[page_index]
    raw[page.start + 14 : page.start + 18] = serial.to_bytes(4, "little")
    raw[page.start + 22 : page.start + 26] = bytes(4)
    checksum = sa._ogg_crc(bytes(raw[page.start : page.body_end]))
    raw[page.start + 22 : page.start + 26] = checksum.to_bytes(4, "little")
    return bytes(raw)


@pytest.mark.parametrize(
    ("name", "builder"),
    [("vorbis", sa.build_ogg_vorbis_bytes), ("opus", sa.build_ogg_opus_bytes)],
)
def test_stored_fields_round_trip(name: str, builder: Callable[..., bytes]) -> None:
    """Every stored field reads back from the file after a write."""
    written = write_ogg_tags(builder(), _comment_fields())
    comment = read_ogg(written).comment
    values = {field.upper(): value for field, value in comment.fields}
    for field, value in STORED_FIELDS.items():
        assert values[COMMENT_NAMES[field]] == value, field


@pytest.mark.parametrize(
    ("name", "builder"),
    [("vorbis", sa.build_ogg_vorbis_bytes), ("opus", sa.build_ogg_opus_bytes)],
)
def test_audio_packets_stay_unchanged(name: str, builder: Callable[..., bytes]) -> None:
    """The audio packets keep their bytes and the page numbers stay consecutive."""
    data = builder()
    written = write_ogg_tags(data, _comment_fields())
    before = find_ogg_payload(data)
    after = find_ogg_payload(written)
    assert len(before) == len(after)
    for (start, end), (new_start, new_end) in zip(before, after, strict=True):
        assert written[new_start:new_end] == data[start:end]
    pages = read_ogg_pages(written)
    assert [page.sequence for page in pages] == list(range(len(pages)))


@pytest.mark.parametrize(
    ("name", "builder"),
    [("vorbis", sa.build_ogg_vorbis_bytes), ("opus", sa.build_ogg_opus_bytes)],
)
def test_page_checksums_are_valid(name: str, builder: Callable[..., bytes]) -> None:
    """Every written page carries the checksum of its contents."""
    written = write_ogg_tags(builder(), _comment_fields())
    assert _page_checksums_are_valid(written)


def test_audio_digest_stays_equal(tmp_path: Path) -> None:
    """The audio digest of an Ogg file stays equal across a write."""
    data = sa.build_ogg_vorbis_bytes()
    source = tmp_path / "track.ogg"
    source.write_bytes(data)
    result = tmp_path / "written.ogg"
    result.write_bytes(write_ogg_tags(data, _comment_fields()))
    assert compute_audio_payload_digest(result, AudioFormat.OGG) == compute_audio_payload_digest(
        source, AudioFormat.OGG
    )


def test_continued_flag_marks_split_packet() -> None:
    """A packet that spans two pages sets the continued flag on the second page."""
    pages = ogg_writer._packets_into_pages([b"A" * 70_000, b"B" * 10], 1, 0, 0)
    assert len(pages) == 2
    assert pages[0][5] & FLAG_CONTINUED == 0
    assert pages[1][5] & FLAG_CONTINUED == FLAG_CONTINUED


def test_continued_flag_off_at_edge() -> None:
    """A page that starts a new packet carries no continued flag."""
    pages = ogg_writer._packets_into_pages([b"A" * (255 * 254 + 100), b"B" * 10], 1, 0, 0)
    assert len(pages) == 2
    assert pages[1][5] & FLAG_CONTINUED == 0


def test_page_count_limit_is_enforced() -> None:
    """A file with more pages than the reader allows is refused."""
    page = make_ogg_page(1, 0, 0, [b"\x00"])
    with pytest.raises(OggFormatError, match="more than"):
        read_ogg_pages(page * (MAX_STREAM_PAGES + 1))


def test_chained_stream_is_refused() -> None:
    """A file that chains a second stream after its last page is refused."""
    data = sa.build_ogg_vorbis_bytes()
    with pytest.raises(OggWriteError, match="chains another stream"):
        write_ogg_tags(data + data, _comment_fields())


def test_multiplexed_stream_is_refused() -> None:
    """A file that holds more than one stream is refused."""
    data = _set_serial(sa.build_ogg_vorbis_bytes(), 2, 7)
    with pytest.raises(OggWriteError, match="more than one stream"):
        write_ogg_tags(data, _comment_fields())


def test_bad_page_checksum_is_refused() -> None:
    """A page whose checksum does not match its contents is refused."""
    data = bytearray(sa.build_ogg_vorbis_bytes())
    data[22] ^= 0xFF
    with pytest.raises(OggWriteError, match="checksum"):
        write_ogg_tags(bytes(data), _comment_fields())


def test_failed_write_keeps_the_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A write that fails after the copy was written leaves the source file unchanged."""
    adapter = MetadataTagAdapter()
    repo = Repository(DatabaseManager(":memory:"))
    source = tmp_path / "track.ogg"
    source.write_bytes(sa.build_ogg_vorbis_bytes())
    before = source.read_bytes()
    asset = _import_track(repo, adapter, source)
    service = WriteService(repo, adapter, backup_dir=tmp_path / "backups")
    plan = service.build_batch_preview([asset.id])[0]
    write_tags = adapter._write_ogg_tags

    def fail_after_write(path: Path, tags: dict[str, str]) -> None:
        write_tags(path, tags)
        raise OSError("The write failed after the copy was written.")

    monkeypatch.setattr(adapter, "_write_ogg_tags", fail_after_write)

    with pytest.raises(OSError, match="failed after the copy"):
        service.apply_single_plan(plan)

    assert source.read_bytes() == before


def test_audio_start_on_header_refused() -> None:
    """A header page that starts an audio packet is refused."""
    pages = [
        OggPage(2, 0, 1, 0, bytes([10]), 0, 27, 37),
        OggPage(0, 0, 1, 1, bytes([10, 255]), 38, 65, 300),
    ]
    with pytest.raises(OggWriteError, match="shares a page"):
        ogg_writer._split_pages(pages, 2)


def test_changed_audio_byte_fails_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An audio packet that changes during a write fails the write and keeps the file."""
    adapter = MetadataTagAdapter()
    repo = Repository(DatabaseManager(":memory:"))
    source = tmp_path / "track.ogg"
    source.write_bytes(sa.build_ogg_vorbis_bytes())
    before = source.read_bytes()
    asset = _import_track(repo, adapter, source)
    service = WriteService(repo, adapter, backup_dir=tmp_path / "backups")
    plan = service.build_batch_preview([asset.id])[0]
    write_tags = adapter._write_ogg_tags

    def write_then_corrupt(path: Path, tags: dict[str, str]) -> None:
        write_tags(path, tags)
        data = bytearray(path.read_bytes())
        start = find_ogg_payload(bytes(data))[0][0]
        data[start] ^= 1
        path.write_bytes(bytes(data))

    monkeypatch.setattr(adapter, "_write_ogg_tags", write_then_corrupt)

    with pytest.raises(OSError, match="audio payload changed"):
        service.apply_single_plan(plan)

    assert source.read_bytes() == before
    [record] = repo.list_change_records()
    assert record.operation_status == OperationStatus.FAILED


def _import_track(repo: Repository, adapter: MetadataTagAdapter, path: Path) -> FileAsset:
    """Import the fixture and approve a title for the write."""
    asset = ImportService(repo, adapter).import_paths([path]).imported_files[0]
    ReviewService(repo).set_manual_field_value(asset.id, FieldName.TITLE, "New title")
    return asset
