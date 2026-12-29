"""Metadata reader and writer for MP3, FLAC, WAV, AIFF, M4A, and OGG.

Reads and writes use the in-house codecs in this package.
"""

from __future__ import annotations

import hashlib
import logging
import mmap
import os
import re
import shutil
import struct
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Final

from infiniteprep import __version__
from infiniteprep.adapters.metadata_io import _riff_walk
from infiniteprep.adapters.metadata_io.audio_payload import (
    AudioPayloadVerificationError,
    compute_audio_payload_digest,
)
from infiniteprep.adapters.metadata_io.audio_properties import (
    AudioProperties,
    read_aiff_stream,
    read_flac_stream,
    read_mp3_properties,
    read_wav_stream,
)
from infiniteprep.adapters.metadata_io.flac_vorbis import (
    VorbisComment,
    parse_vorbis_comment,
    read_flac_comment,
    replace_field,
    write_flac_comment,
)
from infiniteprep.adapters.metadata_io.id3_containers import (
    count_aiff_tag_chunks,
    count_wav_tag_chunks,
    read_aiff_tag,
    read_mp3_tag,
    read_wav_tag,
    write_aiff_tag,
    write_mp3_tag,
    write_wav_tag,
)
from infiniteprep.adapters.metadata_io.id3v2 import (
    COMPRESSED_V22_TAG_NOTE,
    LANGUAGE_FRAMES,
    V24_ONLY_FRAMES,
    Id3FormatError,
    Id3Frame,
    Id3Tag,
    decode_description,
    decode_language_text,
    decode_text_values,
    decode_txxx,
    frame_key,
    parse_id3v2,
    remove_frames,
    replace_text_frame,
    replace_txxx,
    v23_date_text,
)
from infiniteprep.adapters.metadata_io.mp4_reader import read_mp4
from infiniteprep.adapters.metadata_io.mp4_writer import (
    Mp4WriteError,
    check_m4a_writable,
    normalize_number_pair,
    write_m4a_tags,
)
from infiniteprep.adapters.metadata_io.no_clobber_move import move_to_new_path
from infiniteprep.adapters.metadata_io.ogg_reader import (
    OggMetadata,
    read_ogg,
    read_ogg_comment,
    read_ogg_from_handle,
)
from infiniteprep.adapters.metadata_io.ogg_writer import (
    OggWriteError,
    check_ogg_writable,
    write_ogg_tags,
)
from infiniteprep.domain.enums import (
    WRITE_SUPPORTED_FORMATS,
    AudioFormat,
    FieldName,
    OperationStatus,
    parse_key_string,
)
from infiniteprep.domain.models import ApprovedField, ChangeRecord, FileAsset, utc_now_iso
from infiniteprep.domain.ports import FileWritePlan, TechnicalAndTagMetadata
from infiniteprep.domain.tag_output import TagOutputFormat, round_bpm_to_integer
from infiniteprep.hashing import compute_sha256

XDJ_RX3_MAX_SAMPLE_RATE_HZ: Final[int] = 48000
XDJ_RX3_MAX_BIT_DEPTH: Final[int] = 24
# A RIFF form opens with "RIFF", a 4-byte size, and the 4-byte form type.
# A raw custom tag value above this length shows as a summary in the database row and the
# Other Tags table. A base64 Vorbis picture or a crafted text frame can reach megabytes.
MAX_RAW_TAG_TEXT_CHARS: Final[int] = 4096
RAW_TAG_SUMMARY_PREFIX_CHARS: Final[int] = 200
TRUNCATED_RAW_TAG_MARK: Final[str] = "... "
RIFF_FORM_HEADER_SIZE: Final[int] = 12
# A RIFF chunk opens with a 4-byte ID and a 4-byte payload size.
RIFF_CHUNK_HEADER_SIZE: Final[int] = 8
RIFF_FOURCC_SIZE: Final[int] = 4
# RIFF chunks start on even offsets. A payload of odd length takes one pad byte.
RIFF_CHUNK_ALIGNMENT: Final[int] = 2
FLAC_VENDOR: Final[str] = f"InfinitePrep {__version__}"

ILLEGAL_FILENAME_CHARS_RE: Final[re.Pattern[str]] = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
WHITESPACE_COLLAPSE_RE: Final[re.Pattern[str]] = re.compile(r"\s+")
EMPTY_PARENS_RE: Final[re.Pattern[str]] = re.compile(r"\(\s*\)")
EMPTY_BRACKETS_RE: Final[re.Pattern[str]] = re.compile(r"\[\s*\]")
# Rename templates accept bare {token} names and the {{ and }} literal brace
# escapes of str.format. str.format would also evaluate attribute, index, and
# conversion syntax from user settings. Any other brace selects the default.
TEMPLATE_PART_RE: Final[re.Pattern[str]] = re.compile(r"\{\{|\}\}|\{([a-z_]*)\}|[{}]")
LITERAL_BRACE_ESCAPES: Final[dict[str, str]] = {"{{": "{", "}}": "}"}

logger = logging.getLogger(__name__)

EXTENSION_TO_FORMAT: Final[dict[str, AudioFormat]] = {
    ".mp3": AudioFormat.MP3,
    ".flac": AudioFormat.FLAC,
    ".wav": AudioFormat.WAV,
    ".wave": AudioFormat.WAV,
    ".aif": AudioFormat.AIFF,
    ".aiff": AudioFormat.AIFF,
    ".m4a": AudioFormat.M4A,
    ".mp4": AudioFormat.M4A,
    ".ogg": AudioFormat.OGG,
}

VORBIS_FIELD_MAP: Final[dict[str, str]] = {
    FieldName.ARTIST: "ARTIST",
    FieldName.TITLE: "TITLE",
    FieldName.MIX_NAME: "SUBTITLE",
    FieldName.REMIXER: "REMIXER",
    FieldName.RELEASE_TITLE: "ALBUM",
    FieldName.LABEL: "LABEL",
    FieldName.CATALOG_NUMBER: "CATALOGNUMBER",
    FieldName.TRACK_NUMBER: "TRACKNUMBER",
    FieldName.DISC_NUMBER: "DISCNUMBER",
    FieldName.VINYL_POSITION: "VINYLTRACK",
    FieldName.GENRE: "GENRE",
    FieldName.STYLE: "STYLE",
    FieldName.BPM: "BPM",
    FieldName.KEY: "INITIALKEY",
    FieldName.YEAR: "DATE",
    FieldName.ACOUSTID_ID: "ACOUSTID_ID",
    FieldName.MB_RECORDING_ID: "MUSICBRAINZ_TRACKID",
    FieldName.MB_RELEASE_ID: "MUSICBRAINZ_ALBUMID",
    FieldName.DISCOGS_RELEASE_ID: "DISCOGS_RELEASE_ID",
}

ID3_TXXX_MAP: Final[dict[str, str]] = {
    FieldName.CATALOG_NUMBER: "CATALOGNUMBER",
    FieldName.VINYL_POSITION: "VINYLTRACK",
    FieldName.STYLE: "STYLE",
    FieldName.ACOUSTID_ID: "Acoustid Id",
    FieldName.MB_RECORDING_ID: "MusicBrainz Release Track Id",
    FieldName.MB_RELEASE_ID: "MusicBrainz Album Id",
    FieldName.DISCOGS_RELEASE_ID: "DISCOGS_RELEASE_ID",
}

ID3_FRAME_TO_FIELD: Final[dict[str, str]] = {
    "TPE1": FieldName.ARTIST.value,
    "TIT2": FieldName.TITLE.value,
    "TIT3": FieldName.MIX_NAME.value,
    "TPE4": FieldName.REMIXER.value,
    "TALB": FieldName.RELEASE_TITLE.value,
    "TPUB": FieldName.LABEL.value,
    "TRCK": FieldName.TRACK_NUMBER.value,
    "TPOS": FieldName.DISC_NUMBER.value,
    "TCON": FieldName.GENRE.value,
    "TBPM": FieldName.BPM.value,
    "TKEY": FieldName.KEY.value,
    "TDRC": FieldName.YEAR.value,
    "TYER": FieldName.YEAR.value,
}

RIFF_INFO_TAG_MAP: Final[dict[str, bytes]] = {
    FieldName.TITLE.value: b"INAM",
    FieldName.ARTIST.value: b"IART",
    FieldName.RELEASE_TITLE.value: b"IPRD",
    FieldName.GENRE.value: b"IGNR",
    FieldName.YEAR.value: b"ICRD",
}


ID3_STORED_FIELDS: Final[frozenset[str]] = frozenset({*ID3_FRAME_TO_FIELD.values(), *ID3_TXXX_MAP})
VORBIS_STORED_FIELDS: Final[frozenset[str]] = frozenset(VORBIS_FIELD_MAP)
BACKUP_NAME_FORBIDDEN_CHARS: Final[frozenset[str]] = frozenset({"/", "\\", ":"})
FIRST_PRINTABLE_ASCII: Final[int] = 0x20
BACKUP_NAME_REPLACEMENT: Final[str] = "_"


def _file_is_writable(path: Path) -> bool:
    """Return whether the app can rewrite the file.

    The access check follows the effective permissions. The mode check covers a run with
    elevated privileges, where the access check reports a read-only file as writable. Any write
    bit counts, so a file that the group or the others may write stays writable.
    """
    return os.access(path, os.W_OK) and bool(path.stat().st_mode & 0o222)


class SourceChangedDuringWriteError(OSError):
    """Raised when another program changes the source before the written copy replaces it.

    No tags reach the source, so a rollback must not restore the backup over the new edit.
    """


class TagCheckChangedError(ValueError):
    """Raised when the copy to write gives a different dropped tag data result than the preview.

    The check runs before any tag reaches the copy. The source keeps its bytes. A rollback
    then has nothing to restore.
    """


def _require_plain_name(component: str) -> str:
    """Return component, or raise ValueError when it could name a different directory.

    Backslash and colon are refused on every platform, because a library can move between
    POSIX and Windows. Windows reads them as a separator and a drive or stream marker.
    """
    if (
        not component.strip()
        or component in {".", ".."}
        or Path(component).name != component
        or any(
            char in BACKUP_NAME_FORBIDDEN_CHARS or ord(char) < FIRST_PRINTABLE_ASCII
            for char in component
        )
    ):
        raise ValueError(
            f"Backup name part {component!r} is not a plain file name; refusing to build the "
            "backup path."
        )
    return component


def portable_backup_name(file_name: str) -> str:
    """Return file_name with every backup-forbidden character replaced by an underscore.

    macOS stores a slash typed in Finder as a colon, so "AC/DC - x.mp3" reaches the app as
    "AC:DC - x.mp3". operation_backup_path refuses that name. The backup keeps the source
    name only as a label, so a replaced character loses nothing.
    """
    return "".join(
        BACKUP_NAME_REPLACEMENT
        if char in BACKUP_NAME_FORBIDDEN_CHARS or ord(char) < FIRST_PRINTABLE_ASCII
        else char
        for char in file_name
    )


def operation_backup_path(
    backup_dir: Path, file_id: str, operation_id: str, file_name: str, kind: str = ""
) -> Path:
    """Return the backup path for one operation, so a later backup never replaces this one."""
    parts = [file_id, operation_id, *([kind] if kind else []), file_name]
    return backup_dir / "_".join(_require_plain_name(part) for part in parts)


def copy_to_new_verified_file(source: Path, destination: Path, expected_hash: str) -> None:
    """Copy source to a destination that must not exist yet, then verify its SHA-256.

    Exclusive creation closes the gap between an existence check and the copy. A copy that
    fails or does not verify is removed, so no unverified backup stays behind.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    created = False
    verified = False
    try:
        with destination.open("xb") as destination_handle:
            created = True
            with source.open("rb") as source_handle:
                shutil.copyfileobj(source_handle, destination_handle)
        shutil.copystat(source, destination)
        verified = compute_sha256(destination) == expected_hash
    except FileExistsError as exc:
        # Only the exclusive open raises this, so the existing file is not ours to remove.
        raise FileExistsError(
            f"Backup {destination} already exists; refusing to replace it. Retry the write."
        ) from exc
    finally:
        # Any exit before a matching hash, an interrupt included, removes the partial copy.
        if created and not verified:
            destination.unlink(missing_ok=True)
    if not verified:
        raise OSError(
            f"Backup verification failed for {destination}; check disk space and permissions."
        )


def sanitize_filename_component(value: str) -> str:
    """Remove characters illegal on Windows, macOS, or Linux filesystems."""
    cleaned = ILLEGAL_FILENAME_CHARS_RE.sub("_", value)
    cleaned = WHITESPACE_COLLAPSE_RE.sub(" ", cleaned).strip().rstrip(".")
    return cleaned


def evaluate_xdj_rx3_warnings(
    audio_format: AudioFormat, sample_rate: int | None, bits_per_sample: int | None
) -> list[str]:
    """Return non-blocking Pioneer XDJ-RX3 hardware compatibility warnings."""
    warnings: list[str] = []
    if audio_format == AudioFormat.OGG:
        warnings.append(
            "XDJ-RX3 Warning: OGG Vorbis is not supported by Pioneer XDJ-RX3 hardware; "
            "convert to WAV or FLAC before USB export."
        )
    if sample_rate is not None and sample_rate > XDJ_RX3_MAX_SAMPLE_RATE_HZ:
        warnings.append(
            f"XDJ-RX3 Warning: Sample rate {sample_rate} Hz exceeds Pioneer XDJ-RX3 maximum "
            f"({XDJ_RX3_MAX_SAMPLE_RATE_HZ} Hz); convert to 48 kHz or 44.1 kHz."
        )
    if bits_per_sample is not None and bits_per_sample > XDJ_RX3_MAX_BIT_DEPTH:
        warnings.append(
            f"XDJ-RX3 Warning: {bits_per_sample}-bit depth exceeds Pioneer XDJ-RX3 maximum "
            f"({XDJ_RX3_MAX_BIT_DEPTH}-bit); convert 32-bit float to 24-bit PCM."
        )
    return warnings


def approved_values_to_write(approved_fields: Mapping[str, ApprovedField]) -> dict[str, str]:
    """Return the stripped approved values, without the fields whose value is blank.

    A blank approved value states no tag. Writing it would erase the tag the file holds.
    """
    values: dict[str, str] = {}
    for field_name, approved in approved_fields.items():
        if approved.approved_value is None:
            continue
        cleaned = str(approved.approved_value).strip()
        if cleaned:
            values[field_name] = cleaned
    return values


def _riff_chunk_bytes(chunk_id: bytes, payload: bytes) -> bytes:
    """Return one RIFF chunk with its size field and the pad byte of an odd payload."""
    pad = b"\x00" * (len(payload) % RIFF_CHUNK_ALIGNMENT)
    return chunk_id + struct.pack("<I", len(payload)) + payload + pad


def build_riff_list_info_chunk(
    tags_to_write: dict[str, str], existing_subchunks: Mapping[bytes, bytes] | None = None
) -> bytes:
    """Build a valid RIFF LIST-INFO chunk for WAV files so standalone hardware reads basic tags.

    existing_subchunks holds the payloads the file already stores, keyed by subchunk ID. A
    written field replaces its own subchunk. Every other stored subchunk stays.
    """
    payloads: dict[bytes, bytes] = dict(existing_subchunks or {})
    for field_name, fourcc in RIFF_INFO_TAG_MAP.items():
        raw_value = tags_to_write.get(field_name, "").strip()
        if raw_value:
            payloads[fourcc] = raw_value.encode("utf-8", errors="replace") + b"\x00"
    if not payloads:
        return b""
    subchunks = [_riff_chunk_bytes(fourcc, payload) for fourcc, payload in payloads.items()]
    return _riff_chunk_bytes(b"LIST", b"INFO" + b"".join(subchunks))


def _riff_chunk_spans(
    data: bytes, start: int, *, end: int | None = None, stop_at_damage: bool = False
) -> list[tuple[bytes, int, int, int]]:
    """Return (ID, payload start, payload end, chunk end) for each RIFF chunk from start.

    The walk stops at end, or at the end of data without one. A chunk whose size passes that
    point raises ValueError. With stop_at_damage the walk ends there and returns the chunks
    before the damage.
    """
    walk = _riff_walk.walk_form_chunks(data, start, len(data) if end is None else end, "<I")
    spans = walk.spans
    if walk.damage is not None:
        if stop_at_damage:
            spans = spans[:-1]
        else:
            raise ValueError("Malformed WAV file: RIFF subchunk size exceeds file bounds.")
    return [(span.chunk_id, span.payload_start, span.payload_end, span.stop) for span in spans]


def _is_list_info(data: bytes, chunk_id: bytes, payload_start: int) -> bool:
    """Return whether the chunk is a LIST chunk of the INFO type."""
    return chunk_id == b"LIST" and data[payload_start : payload_start + RIFF_FOURCC_SIZE] == b"INFO"


def _replace_first_riff_list_info_chunk(
    raw_bytes: bytes, form_end: int, tags_to_write: dict[str, str]
) -> bytes:
    """Return the WAV bytes with one merged LIST-INFO chunk at the first one's position.

    A file without a LIST-INFO chunk gets the merged chunk at the end of the form. A later
    LIST-INFO chunk merges into the first and leaves, so every other chunk keeps its order.
    The bytes from form_end on belong to no chunk. They stay after the form.
    """
    existing = _existing_riff_info_subchunks(raw_bytes, form_end)
    merged = build_riff_list_info_chunk(tags_to_write, existing)
    kept_chunks: list[bytes] = []
    replaced = False
    for chunk_id, payload_start, _payload_end, chunk_end in _riff_chunk_spans(
        raw_bytes, RIFF_FORM_HEADER_SIZE, end=form_end
    ):
        if not _is_list_info(raw_bytes, chunk_id, payload_start):
            kept_chunks.append(raw_bytes[payload_start - RIFF_CHUNK_HEADER_SIZE : chunk_end])
        elif not replaced:
            kept_chunks.append(merged)
            replaced = True
    if not replaced:
        kept_chunks.append(merged)
    wave_payload = b"WAVE" + b"".join(kept_chunks)
    form_size = struct.pack("<I", len(wave_payload))
    return b"RIFF" + form_size + wave_payload + raw_bytes[form_end:]


def _existing_riff_info_subchunks(raw_bytes: bytes, form_end: int) -> dict[bytes, bytes]:
    """Return the payload of each LIST-INFO subchunk of the form, keyed by subchunk ID."""
    payloads: dict[bytes, bytes] = {}
    for chunk_id, payload_start, payload_end, _chunk_end in _riff_chunk_spans(
        raw_bytes, RIFF_FORM_HEADER_SIZE, end=form_end
    ):
        if not _is_list_info(raw_bytes, chunk_id, payload_start):
            continue
        info_body = raw_bytes[payload_start + RIFF_FOURCC_SIZE : payload_end]
        # A damaged INFO list must not block the tag write. The readable subchunks stay.
        for sub_id, sub_start, sub_end, _sub_chunk_end in _riff_chunk_spans(
            info_body, 0, stop_at_damage=True
        ):
            payloads[sub_id] = info_body[sub_start:sub_end]
    return payloads


MAX_WAV_REWRITE_BYTES: Final[int] = 1_073_741_824  # 1 GiB


def synchronize_wav_list_info_chunk(file_path: Path, tags_to_write: dict[str, str]) -> None:
    """Rewrite the RIFF LIST-INFO chunk in place without modifying the PCM data chunk."""
    if not build_riff_list_info_chunk(tags_to_write):
        return
    if file_path.stat().st_size > MAX_WAV_REWRITE_BYTES:
        raise ValueError(
            f"WAV file '{file_path.name}' exceeds maximum LIST-INFO rewrite size limit."
        )
    raw_bytes = file_path.read_bytes()
    if len(raw_bytes) < 12 or raw_bytes[:4] != b"RIFF" or raw_bytes[8:12] != b"WAVE":
        return
    form_end = RIFF_CHUNK_HEADER_SIZE + struct.unpack("<I", raw_bytes[4:8])[0]
    if form_end > len(raw_bytes):
        raise ValueError("Malformed WAV file: RIFF header size exceeds file bounds.")
    file_path.write_bytes(_replace_first_riff_list_info_chunk(raw_bytes, form_end, tags_to_write))


# Each codec raises a ValueError subclass on damage. Slicing a short buffer can raise
# struct.error or IndexError, and opening or mapping the file can raise OSError.
READ_ERRORS: Final[tuple[type[Exception], ...]] = (ValueError, struct.error, IndexError, OSError)
PICTURE_FRAME: Final[str] = "APIC"
FLAC_ORGANIZATION_FIELD: Final[str] = "ORGANIZATION"
# Field order and frame IDs for the mapped ID3 text fields. YEAR writes as v2.4 TDRC, which the
# v2.3 renderer splits into TYER, TDAT, and TIME.
ID3_WRITE_FRAMES: Final[tuple[tuple[str, str], ...]] = (
    (FieldName.ARTIST, "TPE1"),
    (FieldName.TITLE, "TIT2"),
    (FieldName.MIX_NAME, "TIT3"),
    (FieldName.REMIXER, "TPE4"),
    (FieldName.RELEASE_TITLE, "TALB"),
    (FieldName.LABEL, "TPUB"),
    (FieldName.TRACK_NUMBER, "TRCK"),
    (FieldName.DISC_NUMBER, "TPOS"),
    (FieldName.GENRE, "TCON"),
    (FieldName.BPM, "TBPM"),
    (FieldName.KEY, "TKEY"),
    (FieldName.YEAR, "TDRC"),
)
V23_DATE_FRAMES: Final[tuple[str, ...]] = ("TYER", "TDAT", "TIME")
DATE_FRAME_IDS: Final[frozenset[str]] = frozenset({*V23_DATE_FRAMES, "TDRC"})
# TYER holds YYYY, TDAT holds DDMM, and TIME holds HHMM. Each two-digit field ends at
# PAIR_SPLIT, so the length checks and the slices share one width.
PAIR_SPLIT: Final[int] = 2
YEAR_DIGITS: Final[int] = 4
TDAT_DIGITS: Final[int] = PAIR_SPLIT * 2
TIME_DIGITS: Final[int] = PAIR_SPLIT * 2
MIME_TERMINATOR: Final[bytes] = b"\x00"


@dataclass(frozen=True)
class _ParsedAudio:
    """Stream properties and tags read from one file."""

    properties: AudioProperties
    standard_tags: dict[str, str]
    raw_custom_tags: dict[str, Any]


def _parse_audio_file(file_path: Path, audio_format: AudioFormat) -> _ParsedAudio:
    """Read properties and tags with the in-house codecs, mapping the file read-only.

    The map keeps large WAV and AIFF files on disk. Only headers and tag bytes are read.
    """
    if audio_format == AudioFormat.OGG:
        return _parse_ogg(file_path)
    parser = MAPPED_PARSERS[audio_format]
    with (
        file_path.open("rb") as handle,
        mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as mapped,
    ):
        # mmap slices, indexes, and searches like bytes, which is all the codecs do.
        return parser(mapped)


def _parse_audio_handle(handle: BinaryIO, audio_format: AudioFormat) -> _ParsedAudio:
    """Read properties and tags from an open file, mapping it read-only.

    The map comes from the handle, so the file cannot be replaced between the
    check and the read.
    """
    if audio_format == AudioFormat.OGG:
        return _parse_ogg_handle(handle)
    parser = MAPPED_PARSERS.get(audio_format)
    if parser is None:
        raise ValueError(f"No codec reads the {audio_format} format.")
    with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
        return parser(mapped)


def _parse_mp3(data: bytes) -> _ParsedAudio:
    """Read MP3 timing from its frames and tags from the leading ID3v2 tag."""
    standard, raw = _classify_id3_tag(read_mp3_tag(data))
    return _ParsedAudio(read_mp3_properties(data), standard, raw)


def _parse_wav(data: bytes) -> _ParsedAudio:
    """Read WAV properties and the ID3v2 tag in its id3 chunk."""
    stream = read_wav_stream(data)
    tag = parse_id3v2(stream.tag_body) if stream.tag_body else None
    standard, raw = _classify_id3_tag(tag)
    return _ParsedAudio(stream.properties, standard, raw)


def _parse_aiff(data: bytes) -> _ParsedAudio:
    """Read AIFF properties and the ID3v2 tag in its ID3 chunk."""
    stream = read_aiff_stream(data)
    tag = parse_id3v2(stream.tag_body) if stream.tag_body else None
    standard, raw = _classify_id3_tag(tag)
    return _ParsedAudio(stream.properties, standard, raw)


def _parse_flac(data: bytes) -> _ParsedAudio:
    """Read FLAC properties from STREAMINFO and tags from its Vorbis comment."""
    stream = read_flac_stream(data)
    comment = parse_vorbis_comment(stream.tag_body) if stream.tag_body else None
    standard, raw = _classify_vorbis_comment(comment)
    return _ParsedAudio(stream.properties, standard, raw)


# The M4A item keys the writer stores, mapped to the app field each one carries. The reader
# lowercases every key, so the freeform names are written in lowercase here.
MP4_TAG_FIELDS: Final[dict[str, str]] = {
    "\xa9art": FieldName.ARTIST.value,
    "\xa9nam": FieldName.TITLE.value,
    "\xa9alb": FieldName.RELEASE_TITLE.value,
    "\xa9gen": FieldName.GENRE.value,
    "\xa9day": FieldName.YEAR.value,
    "trkn": FieldName.TRACK_NUMBER.value,
    "disk": FieldName.DISC_NUMBER.value,
    "tmpo": FieldName.BPM.value,
    "----:com.apple.itunes:initialkey": FieldName.KEY.value,
    "----:com.apple.itunes:subtitle": FieldName.MIX_NAME.value,
    "----:com.apple.itunes:remixer": FieldName.REMIXER.value,
    "----:com.apple.itunes:label": FieldName.LABEL.value,
    "----:com.apple.itunes:catalognumber": FieldName.CATALOG_NUMBER.value,
    "----:com.apple.itunes:vinyltrack": FieldName.VINYL_POSITION.value,
    "----:com.apple.itunes:style": FieldName.STYLE.value,
    "----:com.apple.itunes:discogs_release_id": FieldName.DISCOGS_RELEASE_ID.value,
    "----:com.apple.itunes:acoustid id": FieldName.ACOUSTID_ID.value,
    "----:com.apple.itunes:musicbrainz release track id": FieldName.MB_RECORDING_ID.value,
    "----:com.apple.itunes:musicbrainz album id": FieldName.MB_RELEASE_ID.value,
}
# The fields the M4A writer stores and the reader maps back.
MP4_STORED_FIELDS: Final[frozenset[str]] = frozenset(MP4_TAG_FIELDS.values())
# The Vorbis comment names the reader maps back to app fields. The reader lowercases every
# comment name, so the map does the same.
VORBIS_TAG_FIELDS: Final[dict[str, str]] = {
    name.lower(): field.value for field, name in VORBIS_FIELD_MAP.items()
}


def _read_stored_fields(
    values: Mapping[str, Sequence[str]], fields: Mapping[str, str]
) -> dict[str, str]:
    """Expose the first nonempty value of each supported tag in the review fields."""
    standard: dict[str, str] = {}
    for tag_name, field in fields.items():
        value = next((text.strip() for text in values.get(tag_name, ()) if text.strip()), "")
        if value:
            standard[field] = value
    return standard


def _parse_m4a(data: bytes) -> _ParsedAudio:
    """Read M4A properties and map every stored item back to its app field."""
    info = read_mp4(data)
    properties = AudioProperties(
        info.duration, info.sample_rate, info.channels, info.bitrate, info.bit_depth
    )
    raw: dict[str, Any] = {tag.key: str(list(tag.values)) for tag in info.tags}
    values = {tag.key.lower(): tag.values for tag in info.tags}
    return _ParsedAudio(properties, _read_stored_fields(values, MP4_TAG_FIELDS), raw)


def _parse_ogg(file_path: Path) -> _ParsedAudio:
    """Read Ogg key and tempo while preserving the original comment fields.

    read_ogg maps the file from the path and touches only the pages it parses.
    """
    info = read_ogg(file_path)
    return _ogg_metadata(info)


def _parse_ogg_handle(handle: BinaryIO) -> _ParsedAudio:
    """Read Ogg key and tempo from an open file.

    The map comes from the handle, so the file cannot be replaced between the
    check and the read.
    """
    return _ogg_metadata(read_ogg_from_handle(handle))


def _ogg_metadata(info: OggMetadata) -> _ParsedAudio:
    """Return the parsed Ogg properties and tags."""
    properties = AudioProperties(
        info.duration, info.sample_rate, info.channels, info.bitrate or None, None
    )
    grouped = _group_vorbis_fields(info.comment)
    standard = _read_stored_fields(grouped, VORBIS_TAG_FIELDS)
    return _ParsedAudio(properties, standard, {key: str(values) for key, values in grouped.items()})


MAPPED_PARSERS: Final[dict[AudioFormat, Callable[[bytes], _ParsedAudio]]] = {
    AudioFormat.MP3: _parse_mp3,
    AudioFormat.WAV: _parse_wav,
    AudioFormat.AIFF: _parse_aiff,
    AudioFormat.FLAC: _parse_flac,
    AudioFormat.M4A: _parse_m4a,
}
DROPPED_TAG_DATA_WARNING: Final[str] = (
    "A write removes tag data the app cannot read: {names}. "
    "Cancel and edit the file with another tag editor to keep that data."
)
COMPRESSED_V22_TAG_ERROR: Final[str] = (
    "The file has a compressed ID3v2.2 tag the app cannot read; a write would remove the "
    "whole tag. Convert the tag with another tag editor before writing."
)
UNREADABLE_TAG_ERROR: Final[str] = (
    "The tag cannot be read ({reason}). A write could lose tag data. "
    "Repair the tag with another tag editor before writing."
)
UNREADABLE_FILE_ERROR: Final[str] = (
    "The file cannot be read for the tag check ({reason}). "
    "Check the file permissions and refresh the preview."
)
DUPLICATE_TAG_CHUNK_NOTE: Final[str] = "a second ID3 chunk"


def _id3_dropped(tag: Id3Tag | None) -> tuple[str, ...]:
    """Return the frames an ID3 rewrite cannot carry over.

    The parser drops some frames. The v2.3 render leaves out the frames only v2.4 defines.
    """
    if tag is None:
        return ()
    v24_only = (frame.frame_id for frame in tag.frames if frame.frame_id in V24_ONLY_FRAMES)
    return (*tag.dropped_frames, *dict.fromkeys(v24_only))


def _flac_dropped(data: bytes) -> tuple[str, ...]:
    """Return the Vorbis comment entries a FLAC rewrite cannot carry over."""
    comment = read_flac_comment(data)
    return comment.dropped_entries if comment is not None else ()


def _chunk_tag_dropped(
    data: bytes,
    read_tag: Callable[[bytes], Id3Tag | None],
    count_chunks: Callable[[bytes], int],
) -> tuple[str, ...]:
    """Return the frames a rewrite drops and a note when a second tag chunk disappears."""
    dropped = list(_id3_dropped(read_tag(data)))
    if count_chunks(data) > 1:
        dropped.append(DUPLICATE_TAG_CHUNK_NOTE)
    return tuple(dropped)


def _wav_dropped(data: bytes) -> tuple[str, ...]:
    """Return the tag data a WAV rewrite cannot carry over."""
    return _chunk_tag_dropped(data, read_wav_tag, count_wav_tag_chunks)


def _aiff_dropped(data: bytes) -> tuple[str, ...]:
    """Return the tag data an AIFF rewrite cannot carry over."""
    return _chunk_tag_dropped(data, read_aiff_tag, count_aiff_tag_chunks)


# Each writer rebuilds the tag from the parsed fields, so an entry the parser drops is lost.
# The M4A writer keeps every item it does not write, so it has no reader here.
# A second WAV or AIFF tag chunk is dropped whole, so its report names the chunk.
DROPPED_TAG_READERS: Final[dict[AudioFormat, Callable[[bytes], tuple[str, ...]]]] = {
    AudioFormat.MP3: lambda data: _id3_dropped(read_mp3_tag(data)),
    AudioFormat.WAV: _wav_dropped,
    AudioFormat.AIFF: _aiff_dropped,
    AudioFormat.FLAC: _flac_dropped,
    AudioFormat.OGG: lambda data: read_ogg_comment(data).dropped_entries,
}


def read_dropped_tag_data(file_path: Path, audio_format: AudioFormat) -> tuple[str, ...]:
    """Return the tag data a rewrite of file_path would lose. Other formats return ()."""
    reader = DROPPED_TAG_READERS.get(audio_format)
    if reader is None:
        return ()
    with (
        file_path.open("rb") as handle,
        mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as mapped,
    ):
        return reader(mapped)


def _apply_id3_fields(tag: Id3Tag | None, tags_to_write: dict[str, str]) -> Id3Tag:
    """Replace the mapped text and TXXX frames. Every other frame, PRIV:TRAKTOR4 included, stays.

    A YEAR write also drops TYER, TDAT, and TIME. The v2.3 renderer keeps those frames when
    present, so an old date would otherwise win over the new TDRC.
    """
    updated = tag or Id3Tag()
    if FieldName.YEAR in tags_to_write:
        for frame_id in V23_DATE_FRAMES:
            updated = remove_frames(updated, frame_id)
    for field_key, frame_id in ID3_WRITE_FRAMES:
        if field_key in tags_to_write:
            updated = replace_text_frame(updated, frame_id, tags_to_write[field_key])
    for field_key, description in ID3_TXXX_MAP.items():
        if field_key in tags_to_write:
            updated = replace_txxx(updated, description, tags_to_write[field_key])
    return updated


def _expected_read_back(field_name: str, value: str, audio_format: AudioFormat) -> str:
    """Return the value a written field reads back as.

    The ID3v2.3 date frames hold a year, a calendar date, and a time of day. A YEAR such as
    2020-05 then reads back as 2020. FLAC and Ogg store the text as written. An M4A tempo atom
    holds an integer, so a decimal tempo reads back as the rounded number.
    """
    if audio_format in (AudioFormat.FLAC, AudioFormat.OGG):
        return value
    if audio_format == AudioFormat.M4A:
        return _expected_m4a_read_back(field_name, value)
    if field_name != FieldName.YEAR:
        return value
    return v23_date_text(value)


def _expected_m4a_read_back(field_name: str, value: str) -> str:
    """Return the value an M4A field reads back as.

    The tempo, track, and disc atoms hold integers. A track number such as 03 then reads back
    as 3.
    """
    try:
        if field_name == FieldName.BPM:
            return str(round_bpm_to_integer(value))
        if field_name in (FieldName.TRACK_NUMBER, FieldName.DISC_NUMBER):
            return normalize_number_pair(value)
    except ValueError:
        return value
    return value


def _stored_fields(audio_format: AudioFormat) -> frozenset[str]:
    """Return the fields each format stores and reads back."""
    if audio_format in (AudioFormat.FLAC, AudioFormat.OGG):
        return VORBIS_STORED_FIELDS
    if audio_format == AudioFormat.M4A:
        return MP4_STORED_FIELDS
    return ID3_STORED_FIELDS


def list_tag_mismatches(
    after: TechnicalAndTagMetadata, tags_to_write: Mapping[str, str]
) -> list[str]:
    """Describe each written tag that the file does not read back as written.

    A field that the format does not store counts as no mismatch.
    """
    stored = _stored_fields(after.format)
    return [
        f"{field_name} reads back as {after.standard_tags.get(field_name)!r}"
        for field_name, value in tags_to_write.items()
        if field_name in stored
        and after.standard_tags.get(field_name)
        != _expected_read_back(field_name, value, after.format)
    ]


def _classify_id3_tag(tag: Id3Tag | None) -> tuple[dict[str, str], dict[str, Any]]:
    """Sort ID3 frames into mapped standard fields and raw custom tags."""
    standard: dict[str, str] = {}
    raw: dict[str, Any] = {}
    if tag is None:
        return standard, raw
    txxx_reverse = {description.upper(): field.value for field, description in ID3_TXXX_MAP.items()}
    for frame in tag.frames:
        try:
            _classify_id3_frame(frame, txxx_reverse, standard, raw)
        except Id3FormatError:
            # A frame whose text cannot decode still appears, as a byte summary.
            key, summary = _binary_frame_entry(frame)
            raw[key] = summary
    _join_v23_date(tag, standard, raw)
    return standard, raw


def _join_v23_date(tag: Id3Tag, standard: dict[str, str], raw: dict[str, Any]) -> None:
    """Rebuild YEAR as YYYY-MM-DD and THH:MM from TYER, TDAT, and TIME.

    The v2.3 writer splits a full date across these frames. Rejoining them lets a written
    date read back whole. A TDRC frame, as in v2.4 tags, already holds the full date.
    """
    date_frames = [frame for frame in tag.frames if frame.frame_id in DATE_FRAME_IDS]
    try:
        texts = {frame.frame_id: decode_text_values(frame) for frame in date_frames}
    except Id3FormatError:
        # A date frame that cannot decode leaves YEAR as the per-frame pass set it.
        return
    year = (texts.get("TYER") or [""])[0].strip()
    if "TDRC" in texts or len(year) != YEAR_DIGITS or not year.isdigit():
        return
    day_month = (texts.get("TDAT") or [""])[0].strip()
    if len(day_month) != TDAT_DIGITS or not day_month.isdigit():
        return
    joined = f"{year}-{day_month[PAIR_SPLIT:]}-{day_month[:PAIR_SPLIT]}"
    raw.pop("TDAT", None)
    clock = (texts.get("TIME") or [""])[0].strip()
    if len(clock) == TIME_DIGITS and clock.isdigit():
        joined += f"T{clock[:PAIR_SPLIT]}:{clock[PAIR_SPLIT:]}"
        raw.pop("TIME", None)
    standard[FieldName.YEAR.value] = joined


def _classify_id3_frame(
    frame: Id3Frame,
    txxx_reverse: dict[str, str],
    standard: dict[str, str],
    raw: dict[str, Any],
) -> None:
    """Place one ID3 frame in standard or raw. Empty mapped text frames are skipped."""
    frame_id = frame.frame_id
    if frame_id == "TXXX":
        description, values = decode_txxx(frame)
        first = values[0].strip() if values else ""
        mapped = txxx_reverse.get(description.upper())
        if mapped and first:
            standard[mapped] = first
        else:
            raw[f"TXXX:{description}"] = first
        return
    if frame_id.startswith("T"):
        values = decode_text_values(frame)
        if frame_id not in ID3_FRAME_TO_FIELD:
            raw[frame_id] = values
        elif values and values[0].strip():
            standard[ID3_FRAME_TO_FIELD[frame_id]] = values[0].strip()
        return
    if frame_id in LANGUAGE_FRAMES:
        raw[frame_key(frame)] = decode_language_text(frame)
        return
    key, summary = _binary_frame_entry(frame)
    raw[key] = summary


def _binary_frame_entry(frame: Id3Frame) -> tuple[str, str]:
    """Return a key and a summary with the length and SHA-256 of a frame body.

    The digest lets a later read tell whether the frame changed without storing its bytes.
    """
    key = frame_key(frame)
    label = key.replace(":", " ", 1)
    if frame.frame_id == PICTURE_FRAME:
        mime, description = _picture_fields(frame.body)
        key, label = f"{PICTURE_FRAME}:{description}", f"{PICTURE_FRAME} {mime}"
    digest = hashlib.sha256(frame.body).hexdigest()
    return key, f"<{label}, {len(frame.body)} bytes, sha256 {digest}>"


def bound_raw_tag_value(value: object) -> object:
    """Return value with every string above MAX_RAW_TAG_TEXT_CHARS replaced by a summary.

    The summary keeps the leading characters, the full length, and a SHA-256 digest, so a
    later read still tells whether the value changed. Lists keep their order.
    """
    if isinstance(value, list):
        return [bound_raw_tag_value(item) for item in value]
    if not isinstance(value, str) or len(value) <= MAX_RAW_TAG_TEXT_CHARS:
        return value
    digest = hashlib.sha256(value.encode("utf-8", errors="surrogatepass")).hexdigest()
    head = value[:RAW_TAG_SUMMARY_PREFIX_CHARS]
    return f"{head}{TRUNCATED_RAW_TAG_MARK}<{len(value)} chars, sha256 {digest}>"


def bound_raw_tag_values(raw_tags: dict[str, Any]) -> dict[str, Any]:
    """Return raw_tags with every oversized string value summarized.

    Raw custom tags feed the database row and the Other Tags table only. A tag write reads
    the file itself, so a summary here never reaches a written file.
    """
    return {key: bound_raw_tag_value(value) for key, value in raw_tags.items()}


def _picture_fields(body: bytes) -> tuple[str, str]:
    """Return the MIME type and description of an APIC body, or empty strings when damaged.

    APIC holds an encoding byte, a Latin-1 MIME type with a terminator, and a picture type
    byte, then a description in the frame encoding. The picture bytes follow the description.
    decode_description stops at the description, so the picture bytes never split as text.
    """
    mime_end = body.find(MIME_TERMINATOR, 1)
    if mime_end < 0:
        return "", ""
    mime = body[1:mime_end].decode("latin-1")
    described = body[:1] + body[mime_end + 2 :]
    try:
        return mime, decode_description(described)
    except Id3FormatError:
        return mime, ""


def _group_vorbis_fields(comment: VorbisComment | None) -> dict[str, list[str]]:
    """Group comment values by lowercased field name, keeping their order."""
    grouped: dict[str, list[str]] = {}
    if comment is None:
        return grouped
    for name, value in comment.fields:
        grouped.setdefault(name.lower(), []).append(value)
    return grouped


def _classify_vorbis_comment(
    comment: VorbisComment | None,
) -> tuple[dict[str, str], dict[str, Any]]:
    """Sort Vorbis comment fields into mapped standard fields and raw custom tags."""
    standard: dict[str, str] = {}
    raw: dict[str, Any] = {}
    vorbis_reverse = {name.upper(): field.value for field, name in VORBIS_FIELD_MAP.items()}
    for key, values in _group_vorbis_fields(comment).items():
        mapped = vorbis_reverse.get(key.upper())
        first = values[0].strip()
        if mapped and first:
            standard[mapped] = first
        else:
            raw[key] = values
    return standard, raw


class MetadataTagAdapter:
    """Reads and writes audio metadata without re-encoding audio streams."""

    supported_write_formats: frozenset[AudioFormat] = WRITE_SUPPORTED_FORMATS

    def __init__(
        self,
        load_tag_output: Callable[[], TagOutputFormat] = TagOutputFormat,
        *,
        now_iso: Callable[[], str] = utc_now_iso,
    ) -> None:
        """Initialize the adapter with the preferences to use for newly prepared writes.

        now_iso supplies the timestamp of each completed write. A test passes a fixed clock.
        """
        self._load_tag_output = load_tag_output
        self._now_iso = now_iso

    def format_output_tags(self, tags: dict[str, str]) -> dict[str, str]:
        """Prepare key and BPM text for the destination file."""
        if FieldName.KEY not in tags and FieldName.BPM not in tags:
            return tags.copy()
        return self._load_tag_output().format_tags(tags)

    def detect_format(self, file_path: Path) -> AudioFormat:
        """Detect AudioFormat from file extension."""
        return EXTENSION_TO_FORMAT.get(file_path.suffix.lower(), AudioFormat.UNSUPPORTED)

    def read_metadata(self, file_path: Path) -> TechnicalAndTagMetadata:
        """Read technical audio properties and existing tags without modifying the file."""
        audio_format = self.detect_format(file_path)
        if audio_format == AudioFormat.UNSUPPORTED:
            message = f"Unsupported file extension: {file_path.suffix}; use a supported format."
            return TechnicalAndTagMetadata(
                format=AudioFormat.UNSUPPORTED,
                duration=None,
                sample_rate=None,
                channels=None,
                bitrate=None,
                warnings=[message],
            )

        try:
            parsed = _parse_audio_file(file_path, audio_format)
        except READ_ERRORS as exc:
            return self._damaged_metadata(audio_format, exc)

        return self._metadata_from_parsed(parsed, audio_format)

    def read_metadata_from_handle(
        self, handle: BinaryIO, file_path: Path
    ) -> TechnicalAndTagMetadata:
        """Read the metadata of an open file without modifying the file.

        The read comes from the handle, so a file that is replaced while it
        is read cannot substitute another file for it.
        """
        audio_format = self.detect_format(file_path)
        if audio_format == AudioFormat.UNSUPPORTED:
            message = f"Unsupported file extension: {file_path.suffix}; use a supported format."
            return TechnicalAndTagMetadata(
                format=AudioFormat.UNSUPPORTED,
                duration=None,
                sample_rate=None,
                channels=None,
                bitrate=None,
                warnings=[message],
            )

        try:
            parsed = _parse_audio_handle(handle, audio_format)
        except READ_ERRORS as exc:
            return self._damaged_metadata(audio_format, exc)

        return self._metadata_from_parsed(parsed, audio_format)

    def _damaged_metadata(
        self, audio_format: AudioFormat, exc: Exception
    ) -> TechnicalAndTagMetadata:
        """Return the metadata of a file the parser could not read."""
        return TechnicalAndTagMetadata(
            format=audio_format,
            duration=None,
            sample_rate=None,
            channels=None,
            bitrate=None,
            warnings=[
                f"Damaged or unreadable audio container ({exc.__class__.__name__}: {exc}); "
                "check source file."
            ],
        )

    def _metadata_from_parsed(
        self, parsed: _ParsedAudio, audio_format: AudioFormat
    ) -> TechnicalAndTagMetadata:
        """Return the metadata of a file the parser read."""
        properties = parsed.properties
        raw_custom_tags = bound_raw_tag_values(parsed.raw_custom_tags)
        if properties.bits_per_sample is not None:
            raw_custom_tags["_bits_per_sample"] = properties.bits_per_sample
        warnings = evaluate_xdj_rx3_warnings(
            audio_format, properties.sample_rate, properties.bits_per_sample
        )
        key = parsed.standard_tags.get(FieldName.KEY)
        if key and parse_key_string(key) is None:
            warnings.append("Key tag could not be parsed. The original text remains available.")
        return TechnicalAndTagMetadata(
            format=audio_format,
            duration=properties.duration,
            sample_rate=properties.sample_rate,
            channels=properties.channels,
            bitrate=properties.bitrate,
            standard_tags=parsed.standard_tags,
            raw_custom_tags=raw_custom_tags,
            warnings=warnings,
        )

    def render_filename(
        self,
        source_path: Path,
        effective_fields: dict[str, str],
        template: str = "{artist} - {title}",
    ) -> str:
        """Render a safe filename from template and effective fields, preserving extension."""
        extension = source_path.suffix
        tokens = self._build_filename_tokens(source_path, effective_fields)
        rendered = self._substitute_template_tokens(template, tokens)

        rendered = EMPTY_PARENS_RE.sub("", rendered)
        rendered = EMPTY_BRACKETS_RE.sub("", rendered)
        rendered = sanitize_filename_component(rendered)
        return f"{rendered or source_path.stem}{extension}"

    @staticmethod
    def _substitute_template_tokens(template: str, tokens: dict[str, str]) -> str:
        """Replace known {token} names and brace escapes. Other brace syntax uses the default."""
        pieces: list[str] = []
        position = 0
        for match in TEMPLATE_PART_RE.finditer(template):
            replacement = LITERAL_BRACE_ESCAPES.get(match.group(0))
            if replacement is None:
                replacement = tokens.get(match.group(1) or "")
            if replacement is None:
                # repr() escapes line breaks in the template text.
                logger.warning(
                    "Rename template %r has unsupported brace syntax %r. "
                    "Using the default 'artist - title' layout.",
                    template,
                    match.group(0),
                )
                return f"{tokens['artist']} - {tokens['title']}"
            pieces.append(template[position : match.start()])
            pieces.append(replacement)
            position = match.end()
        pieces.append(template[position:])
        return "".join(pieces)

    def _build_filename_tokens(
        self, source_path: Path, effective_fields: dict[str, str]
    ) -> dict[str, str]:
        """Build sanitized template replacement tokens from effective tag fields."""
        artist_raw = effective_fields.get(FieldName.ARTIST, "") or "Unknown Artist"
        title_raw = effective_fields.get(FieldName.TITLE, "") or source_path.stem
        return {
            "artist": sanitize_filename_component(artist_raw),
            "title": sanitize_filename_component(title_raw),
            "mix_name": sanitize_filename_component(effective_fields.get(FieldName.MIX_NAME, "")),
            "remixer": sanitize_filename_component(effective_fields.get(FieldName.REMIXER, "")),
            "label": sanitize_filename_component(effective_fields.get(FieldName.LABEL, "")),
            "catalog_number": sanitize_filename_component(
                effective_fields.get(FieldName.CATALOG_NUMBER, "")
            ),
            "bpm": sanitize_filename_component(effective_fields.get(FieldName.BPM, "")),
            "key": sanitize_filename_component(effective_fields.get(FieldName.KEY, "")),
            "track_number": sanitize_filename_component(
                effective_fields.get(FieldName.TRACK_NUMBER, "")
            ),
            "vinyl_position": sanitize_filename_component(
                effective_fields.get(FieldName.VINYL_POSITION, "")
            ),
        }

    def preview(
        self,
        file_asset: FileAsset,
        approved_fields: dict[str, ApprovedField],
        backup_dir: Path,
        rename_template: str | None = None,
        enable_rename: bool = False,
    ) -> FileWritePlan:
        """Build a preflighted FileWritePlan without modifying any file on disk."""
        source_path = Path(file_asset.current_path)
        validation_errors = self._validate_source_for_write(file_asset, source_path)
        existing_standard_tags = dict(file_asset.original_tags.get("standard_tags", {}))
        preserved_custom = dict(file_asset.original_tags.get("raw_custom_tags", {}))

        proposed_to_write = approved_values_to_write(approved_fields)
        effective_tags = {**existing_standard_tags, **proposed_to_write}
        destination_path, collision_warnings = self._resolve_destination_path(
            source_path, effective_tags, rename_template, enable_rename
        )
        try:
            proposed_to_write = self.format_output_tags(proposed_to_write)
        except ValueError as exc:
            validation_errors.append(str(exc))
        tag_data_warnings = self._check_dropped_tag_data(source_path, validation_errors)
        self._check_container_write_support(source_path, validation_errors)

        return FileWritePlan(
            file_id=file_asset.id,
            source_path=source_path,
            destination_path=destination_path,
            rename_enabled=enable_rename and (destination_path != source_path),
            expected_content_hash=file_asset.content_hash,
            existing_tags=existing_standard_tags,
            proposed_tags_to_write=proposed_to_write,
            preserved_custom_tags=preserved_custom,
            backup_destination_path=backup_dir / f"{file_asset.id}_{source_path.name}",
            collision_warnings=collision_warnings,
            validation_errors=validation_errors,
            tag_data_warnings=tag_data_warnings,
        )

    def _check_dropped_tag_data(self, source_path: Path, validation_errors: list[str]) -> list[str]:
        """Return warnings for tag data a rewrite would lose.

        A compressed ID3v2.2 tag loses every frame. A tag or file the check cannot read gives
        no answer. Each case adds an error to validation_errors and blocks the write instead.
        """
        if not source_path.is_file():
            return []
        try:
            dropped = read_dropped_tag_data(source_path, self.detect_format(source_path))
        except ValueError as exc:
            validation_errors.append(UNREADABLE_TAG_ERROR.format(reason=exc))
            return []
        except OSError as exc:
            reason = exc.strerror or type(exc).__name__
            validation_errors.append(UNREADABLE_FILE_ERROR.format(reason=reason))
            return []
        if COMPRESSED_V22_TAG_NOTE in dropped:
            validation_errors.append(COMPRESSED_V22_TAG_ERROR)
            return []
        if not dropped:
            return []
        return [DROPPED_TAG_DATA_WARNING.format(names=", ".join(dropped))]

    def _check_container_write_support(
        self, source_path: Path, validation_errors: list[str]
    ) -> None:
        """Block an M4A or Ogg file that the writer cannot rewrite safely.

        A fragmented, chained, multiplexed, or protected file carries media the writer cannot
        move. The check runs before the plan is approved, so no file is touched.
        """
        audio_format = self.detect_format(source_path)
        if audio_format not in (AudioFormat.M4A, AudioFormat.OGG):
            return
        if not source_path.is_file():
            return
        try:
            data = source_path.read_bytes()
            if audio_format == AudioFormat.M4A:
                check_m4a_writable(data)
            else:
                check_ogg_writable(data)
        except (Mp4WriteError, OggWriteError, OSError) as exc:
            validation_errors.append(
                f"The {audio_format.value.upper()} file cannot carry a tag write ({exc}). "
                "The file stays unchanged."
            )

    def _validate_source_for_write(self, file_asset: FileAsset, source_path: Path) -> list[str]:
        """Validate write format support, file existence, and content hash match."""
        errors: list[str] = []
        if not file_asset.is_write_supported:
            errors.append(
                f"Format '{file_asset.format}' is not enabled for tag writing; "
                "use MP3, FLAC, WAV, AIFF, M4A, or OGG."
            )
        if not source_path.exists():
            errors.append(f"Source file missing at {source_path}; re-import or locate file.")
            return errors
        if not _file_is_writable(source_path):
            errors.append(
                "The file is read-only, so a tag write would fail. "
                "Fix the file permissions and try again."
            )
        errors.extend(self._validate_replaceable(source_path))
        if compute_sha256(source_path) != file_asset.content_hash:
            errors.append(
                "External modification detected: disk SHA-256 differs from imported content_hash; "
                "re-import file before writing."
            )
        return errors

    @staticmethod
    def _validate_replaceable(source_path: Path) -> list[str]:
        """Refuse files that a swap of a written copy would detach from their other names."""
        if source_path.is_symlink():
            return [
                "File is a symbolic link; writing would replace the link with a copy. "
                "Import the link target instead."
            ]
        errors: list[str] = []
        stat_result = source_path.stat()
        if stat_result.st_nlink > 1:
            errors.append(
                f"File has {stat_result.st_nlink} hard links; writing would split them. "
                "Copy the file to a single-link location before writing."
            )
        # Windows has no getuid. NTFS ownership does not change when a copy replaces a file.
        get_user_id = getattr(os, "getuid", None)
        if get_user_id is not None and stat_result.st_uid != get_user_id():
            errors.append(
                "File is owned by another user; writing would change its owner. "
                "Ask the owner to write it, or take ownership first."
            )
        return errors

    def _resolve_destination_path(
        self,
        source_path: Path,
        effective_tags: dict[str, str],
        rename_template: str | None,
        enable_rename: bool,
    ) -> tuple[Path, list[str]]:
        """Compute destination path and check for filename collisions within parent folder."""
        if not enable_rename or not rename_template:
            return source_path, []
        new_filename = self.render_filename(source_path, effective_tags, rename_template)
        destination_path = source_path.with_name(new_filename).resolve()
        allowed_root = source_path.parent.resolve()
        if not destination_path.is_relative_to(allowed_root):
            return source_path, ["Destination path escapes source directory boundary; blocked."]
        if destination_path != source_path.resolve() and destination_path.exists():
            return destination_path, [
                f"Destination file already exists ({destination_path}); collision blocked."
            ]
        return destination_path, []

    def apply(
        self, write_plan: FileWritePlan, operation_id: str, backup_path: Path | None = None
    ) -> ChangeRecord:
        """Apply approved tags and optional rename after verified backup creation.

        backup_path names the backup the caller journaled. Without it, the per-operation name
        in the plan's backup folder applies.
        """
        if not write_plan.is_safe_to_apply:
            reasons = "; ".join(write_plan.validation_errors + write_plan.collision_warnings)
            raise ValueError(f"Write plan failed preflight checks ({reasons}); aborting write.")

        source_path = write_plan.source_path
        current_hash = compute_sha256(source_path)
        if current_hash != write_plan.expected_content_hash:
            raise ValueError(
                "External file change detected prior to write; re-import file to refresh hash."
            )
        # The file can gain a link or change owner between preview and apply.
        replace_errors = self._validate_replaceable(source_path)
        if replace_errors:
            raise ValueError(f"{'; '.join(replace_errors)} Aborting write.")

        if backup_path is None:
            backup_path = operation_backup_path(
                write_plan.backup_destination_path.parent,
                write_plan.file_id,
                operation_id,
                portable_backup_name(source_path.name),
            )
        self._create_verified_backup(source_path, backup_path, current_hash)
        self._write_verified_copy(
            source_path,
            write_plan.proposed_tags_to_write,
            operation_id,
            current_hash,
            expected_tag_warnings=write_plan.tag_data_warnings,
        )
        final_path = self._execute_optional_rename(source_path, write_plan)
        post_hash = compute_sha256(final_path)

        return ChangeRecord(
            operation_id=operation_id,
            file_id=write_plan.file_id,
            previous_path=str(source_path),
            new_path=str(final_path),
            pre_write_hash=current_hash,
            post_write_hash=post_hash,
            previous_tags=write_plan.existing_tags,
            written_tags=write_plan.proposed_tags_to_write,
            backup_reference=str(backup_path),
            operation_status=OperationStatus.COMPLETED,
            timestamp=self._now_iso(),
        )

    def _write_verified_copy(
        self,
        source_path: Path,
        tags_to_write: dict[str, str],
        operation_id: str,
        expected_hash: str,
        expected_tag_warnings: list[str] | None = None,
    ) -> None:
        """Write tags to a sibling copy, verify it, then atomically swap it over the source.

        A crash at any point leaves the source with its original bytes. The copy name depends
        only on the operation id and the suffix, which detect_format reads.
        expected_tag_warnings holds the dropped tag data warnings of the preview. The check
        runs again on the copy. A different result stops the write. None skips the check.
        """
        staged = source_path.with_name(f".{operation_id}.staged{source_path.suffix}")
        try:
            shutil.copy2(source_path, staged)
            if expected_tag_warnings is not None:
                self._ensure_tag_check_unchanged(staged, expected_tag_warnings)
            baseline = self.read_metadata(staged)
            self._write_tags_by_format(staged, tags_to_write)
            self._verify_written_copy(baseline, staged, tags_to_write)
            self._ensure_source_unchanged(source_path, expected_hash)
            os.replace(staged, source_path)
        finally:
            self._discard_staged_copy(staged)

    def _ensure_tag_check_unchanged(self, staged: Path, expected_warnings: list[str]) -> None:
        """Raise TagCheckChangedError when the copy gives a different dropped tag data result."""
        errors: list[str] = []
        warnings = self._check_dropped_tag_data(staged, errors)
        if errors or warnings != expected_warnings:
            raise TagCheckChangedError(
                "The tag data check on the file to write differs from the preview; no tags "
                "were written. Refresh the preview and retry."
            )

    @staticmethod
    def _ensure_source_unchanged(source_path: Path, expected_hash: str) -> None:
        """Raise when another program changed the source while its copy was written."""
        if compute_sha256(source_path) != expected_hash:
            raise SourceChangedDuringWriteError(
                "The file changed in another program during the write; the change is kept and "
                "no tags were written. Re-import the file and retry."
            )

    @staticmethod
    def _discard_staged_copy(staged: Path) -> None:
        """Remove a leftover staged copy without hiding the error that ended the write."""
        try:
            staged.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("Could not remove staged copy %s (%s); delete it by hand.", staged, exc)

    def _verify_written_copy(
        self, baseline: TechnicalAndTagMetadata, staged: Path, tags_to_write: dict[str, str]
    ) -> None:
        """Check the copy parses, keeps its audio properties, and reads back each written tag."""
        after = self.read_metadata(staged)
        problems: list[str] = []
        if after.duration is None and baseline.duration is not None:
            problems.append("the audio no longer parses")
        if (after.sample_rate, after.channels) != (baseline.sample_rate, baseline.channels):
            problems.append("the sample rate or channel count changed")
        problems.extend(list_tag_mismatches(after, tags_to_write))
        if problems:
            raise OSError(
                f"Written copy failed verification ({'; '.join(problems)}); the original file "
                "is unchanged. Check the file with another tag editor and retry."
            )

    def _create_verified_backup(
        self, source_path: Path, backup_path: Path, expected_hash: str
    ) -> None:
        """Copy source file to a new backup path and verify SHA-256 integrity."""
        copy_to_new_verified_file(source_path, backup_path, expected_hash)

    def _execute_optional_rename(self, source_path: Path, write_plan: FileWritePlan) -> Path:
        """Perform atomic rename if enabled, refusing to overwrite any existing file."""
        if not write_plan.rename_enabled or write_plan.destination_path == source_path:
            return source_path
        try:
            move_to_new_path(source_path, write_plan.destination_path)
        except FileExistsError as exc:
            raise FileExistsError(
                f"Refusing to overwrite existing file {write_plan.destination_path}; "
                "adjust rename template."
            ) from exc
        return write_plan.destination_path

    def _write_tags_by_format(self, file_path: Path, tags_to_write: dict[str, str]) -> None:
        """Write approved tags to a staged file and verify its audio payload.

        Each writer reads the whole file into memory, so files past the rewrite limit are
        refused before any read.
        """
        size = file_path.stat().st_size
        if size > MAX_WAV_REWRITE_BYTES:
            raise ValueError(
                f"'{file_path.name}' is {size} bytes, past the {MAX_WAV_REWRITE_BYTES}-byte tag "
                "write limit; no tags were written. Split or re-encode the file, then retry."
            )
        audio_format = self.detect_format(file_path)
        writer = {
            AudioFormat.MP3: self._write_mp3_tags,
            AudioFormat.WAV: self._write_wav_tags,
            AudioFormat.AIFF: self._write_aiff_tags,
            AudioFormat.FLAC: self._write_flac_tags,
            AudioFormat.M4A: self._write_m4a_tags,
            AudioFormat.OGG: self._write_ogg_tags,
        }.get(audio_format)
        if writer is None:
            raise ValueError(
                f"Unsupported write format {audio_format}; use MP3, FLAC, WAV, AIFF, M4A, or OGG."
            )
        before = compute_audio_payload_digest(file_path, audio_format)
        writer(file_path, tags_to_write)
        after = compute_audio_payload_digest(file_path, audio_format)
        if before != after:
            raise AudioPayloadVerificationError(
                "The audio payload changed during the tag write. "
                "The app discarded the tag write. Check the file with another tag editor."
            )

    def _write_mp3_tags(self, file_path: Path, tags_to_write: dict[str, str]) -> None:
        """Write ID3v2.3 UTF-16 tags to an MP3 file. Every byte after the tag stays the same."""
        data = file_path.read_bytes()
        tag = _apply_id3_fields(read_mp3_tag(data), tags_to_write)
        file_path.write_bytes(write_mp3_tag(data, tag))

    def _write_wav_tags(self, file_path: Path, tags_to_write: dict[str, str]) -> None:
        """Write the ID3v2.3 UTF-16 chunk of a WAV file, then synchronize its LIST-INFO chunk."""
        data = file_path.read_bytes()
        tag = _apply_id3_fields(read_wav_tag(data), tags_to_write)
        file_path.write_bytes(write_wav_tag(data, tag))
        synchronize_wav_list_info_chunk(file_path, tags_to_write)

    def _write_aiff_tags(self, file_path: Path, tags_to_write: dict[str, str]) -> None:
        """Write the ID3v2.3 UTF-16 chunk of an AIFF file."""
        data = file_path.read_bytes()
        tag = _apply_id3_fields(read_aiff_tag(data), tags_to_write)
        file_path.write_bytes(write_aiff_tag(data, tag))

    def _write_flac_tags(self, file_path: Path, tags_to_write: dict[str, str]) -> None:
        """Write Vorbis comments to a FLAC file, writing both LABEL and ORGANIZATION for label."""
        data = file_path.read_bytes()
        comment = read_flac_comment(data) or VorbisComment(vendor=FLAC_VENDOR)
        for field_key, value in tags_to_write.items():
            vorbis_key = VORBIS_FIELD_MAP.get(field_key)
            if vorbis_key:
                comment = replace_field(comment, vorbis_key, [value])
            if field_key == FieldName.LABEL:
                comment = replace_field(comment, FLAC_ORGANIZATION_FIELD, [value])
        file_path.write_bytes(write_flac_comment(data, comment))

    def _write_m4a_tags(self, file_path: Path, tags_to_write: dict[str, str]) -> None:
        """Write iTunes-style tags to an M4A file, keeping the media data byte for byte."""
        data = file_path.read_bytes()
        try:
            written = write_m4a_tags(data, tags_to_write)
        except Mp4WriteError as exc:
            raise Mp4WriteError(
                f"The M4A file cannot carry a tag write ({exc}). No tags were written and the "
                "file is unchanged."
            ) from exc
        file_path.write_bytes(written)

    def _write_ogg_tags(self, file_path: Path, tags_to_write: dict[str, str]) -> None:
        """Write Vorbis comment tags to an Ogg file, keeping the audio packets unchanged."""
        data = file_path.read_bytes()
        fields = {
            VORBIS_FIELD_MAP[field]: value
            for field, value in tags_to_write.items()
            if field in VORBIS_FIELD_MAP
        }
        try:
            written = write_ogg_tags(data, fields)
        except OggWriteError as exc:
            raise OggWriteError(
                f"The Ogg file cannot carry a tag write ({exc}). No tags were written and the "
                "file is unchanged."
            ) from exc
        file_path.write_bytes(written)
