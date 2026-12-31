"""Safe XDJ-RX3 audio transcoder with Sibling/Export default mode and Backed-up In-Place mode."""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

import numpy as np
import soundfile as sf

from infiniteprep import storage_paths
from infiniteprep.adapters.metadata_io.metadata_tag_adapter import (
    MAX_WAV_REWRITE_BYTES,
    MetadataTagAdapter,
    approved_values_to_write,
    copy_to_new_verified_file,
    list_tag_mismatches,
    operation_backup_path,
    portable_backup_name,
)
from infiniteprep.adapters.metadata_io.no_clobber_move import move_to_new_path
from infiniteprep.adapters.transcoder.block_resampler import iter_resampled_blocks
from infiniteprep.adapters.transcoder.output_check import (
    RESAMPLE_HEADROOM,
    OutputCheckError,
    check_output_audio,
)
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.conversion_choice import (
    CD_RATE_FAMILY_HZ,
    pick_bit_depth,
    pick_sample_rate,
)
from infiniteprep.domain.device_profiles import DeviceCodec, SafeFormat
from infiniteprep.domain.enums import AudioFormat, OperationStatus
from infiniteprep.domain.models import ChangeRecord, FileAsset, utc_now_iso
from infiniteprep.hashing import compute_sha256

MAX_TRANSCODE_FILE_BYTES: Final[int] = 1_073_741_824  # 1 GiB
MAX_TRANSCODE_DURATION_SEC: Final[float] = 7200.0  # 2 hours
# A file header declares the channel count, the sample rate, and the frame count. A crafted
# header can claim a shape that decodes a small file to many gigabytes of float64 samples.
MAX_TRANSCODE_CHANNELS: Final[int] = 8
MAX_TRANSCODE_SAMPLE_RATE_HZ: Final[int] = 384_000
# The budget equals a 2 hour stereo file at 48 kHz.
MAX_TRANSCODE_DECODED_SAMPLES: Final[int] = 7200 * 48_000 * 2
# Bytes each sample takes in the uncompressed output subtypes.
PCM_SAMPLE_BYTES: Final[dict[str, int]] = {"PCM_16": 2, "PCM_24": 3}
# Room for the WAV or AIFF header and chunks next to the samples. A WAV header takes 44
# bytes and an AIFF header 54. The margin also covers a larger fmt or COMM chunk.
OUTPUT_CONTAINER_OVERHEAD_BYTES: Final[int] = 64 * 1024
SAMPLE_RATE_44K1: Final[int] = 44100
SAMPLE_RATE_48K: Final[int] = 48000
# Only MPEG-1 Layer III reaches 320 kbps, and it holds these sample rates.
MP3_SAMPLE_RATES: Final[frozenset[int]] = frozenset({32_000, SAMPLE_RATE_44K1, SAMPLE_RATE_48K})
MAX_MP3_CHANNELS: Final[int] = 2
SIBLING_OUTPUT_TAG: Final[str] = "_XDJ"
# Settings files written before 0.3.0 store the lossless auto preset under this value.
LEGACY_LOSSLESS_AUTO_VALUE: Final[str] = "XDJ_RX3_LOSSLESS_AUTO"
MP3_SUBTYPE: Final[str] = "MPEG_LAYER_III"
# The file extension and the soundfile format of each codec the encoder writes.
OUTPUT_CONTAINERS: Final[dict[DeviceCodec, tuple[str, str]]] = {
    DeviceCodec.FLAC: (".flac", "FLAC"),
    DeviceCodec.AIFF: (".aiff", "AIFF"),
    DeviceCodec.WAV: (".wav", "WAV"),
    DeviceCodec.MP3: (".mp3", "MP3"),
}


def _mp3_sample_rate(source_rate: int) -> int:
    """Return the sample rate of a 320 kbps MP3 made from a source at source_rate."""
    if source_rate in MP3_SAMPLE_RATES:
        return source_rate
    return SAMPLE_RATE_44K1 if source_rate % CD_RATE_FAMILY_HZ == 0 else SAMPLE_RATE_48K


def resolve_safe_target(source_rate: int, safe_format: SafeFormat) -> tuple[int, str, str, str]:
    """Return (sample rate, subtype, extension, soundfile format) for a safe format."""
    container = OUTPUT_CONTAINERS.get(safe_format.codec)
    if container is None:
        raise ValueError(
            f"InfinitePrep cannot write {safe_format.codec.value} files. Pick another format."
        )
    extension, soundfile_format = container
    if safe_format.codec is DeviceCodec.MP3:
        rates = safe_format.sample_rates_hz & MP3_SAMPLE_RATES
        if not rates:
            raise ValueError("No safe sample rate suits a 320 kbps MP3. Pick another format.")
        rate = pick_sample_rate(source_rate, replace(safe_format, sample_rates_hz=rates))
        return rate, MP3_SUBTYPE, extension, soundfile_format
    subtype = f"PCM_{pick_bit_depth(safe_format)}"
    return pick_sample_rate(source_rate, safe_format), subtype, extension, soundfile_format


def write_resampled_audio(
    source_path: Path, output_path: Path, target_rate: int, subtype: str, file_format: str
) -> None:
    """Resample source_path to target_rate block by block and write output_path.

    One block of input and output stays in memory at a time. Each block is clipped to the
    headroom guard before the write, as the whole-file path did. A source that decodes to no
    frame raises ValueError, so an empty output never replaces a file.
    """
    # libsndfile maps compression level 0 of a constant-bitrate MP3 to 320 kbps.
    encoder = {"compression_level": 0.0, "bitrate_mode": "CONSTANT"} if file_format == "MP3" else {}
    written_frames = 0
    with (
        sf.SoundFile(str(source_path)) as source,
        sf.SoundFile(
            str(output_path),
            "w",
            samplerate=target_rate,
            channels=source.channels,
            subtype=subtype,
            format=file_format,
            **encoder,
        ) as sink,
    ):
        for block in iter_resampled_blocks(source, target_rate):
            sink.write(np.clip(block, -RESAMPLE_HEADROOM, RESAMPLE_HEADROOM))
            written_frames += block.shape[0]
    if written_frames == 0:
        raise ValueError(f"'{source_path.name}' holds no audio that the decoder can read.")


class TranscodeMode(StrEnum):
    """Output strategy for SafeTranscoderAdapter."""

    SIBLING_EXPORT = "sibling_export"
    IN_PLACE_BACKED_UP = "in_place_backed_up"


class TranscodePreset(StrEnum):
    """Target audio format and resolution presets for XDJ-RX3 compatibility."""

    XDJ_LOSSLESS_AUTO = "XDJ_LOSSLESS_AUTO"
    FORCE_WAV_48K_24B = "FORCE_WAV_48K_24B"
    FORCE_WAV_44K_16B = "FORCE_WAV_44K_16B"
    MP3_320_CBR = "MP3_320_CBR"
    # Alias for callers written before 0.3.0. Iteration skips aliases, so menus list one entry.
    XDJ_RX3_LOSSLESS_AUTO = "XDJ_LOSSLESS_AUTO"

    @classmethod
    def _missing_(cls, value: object) -> TranscodePreset | None:
        """Map the pre-0.3.0 stored lossless auto value to its current member."""
        if value == LEGACY_LOSSLESS_AUTO_VALUE:
            return cls.XDJ_LOSSLESS_AUTO
        return None


@dataclass
class TranscodeResult:
    """Summary of a completed safe transcode operation."""

    file_id: str
    source_path: Path
    output_path: Path
    target_sample_rate: int
    target_subtype: str
    change_record_id: str | None = None


class SafeTranscoderAdapter:
    """Converts >48kHz, 32-bit float, or OGG files into XDJ-RX3 compatible audio.

    Input decodes through libsndfile, which has no M4A or AAC decoder, so an M4A
    source fails at the decode step.
    """

    def __init__(
        self,
        repository: Repository,
        tag_adapter: MetadataTagAdapter | None = None,
        backup_dir: Path | None = None,
        allowed_export_root: Path | None = None,
        *,
        now_iso: Callable[[], str] = utc_now_iso,
    ) -> None:
        """Initialize SafeTranscoderAdapter with Repository, MetadataTagAdapter, and backup_dir.

        now_iso supplies the journal timestamp of each transcode. A test passes a fixed clock.
        """
        self._now_iso = now_iso
        self.repo = repository
        self.tag_adapter = tag_adapter or MetadataTagAdapter()
        self.backup_dir = backup_dir or storage_paths.current().backup_dir
        self.allowed_export_root = allowed_export_root

    def transcode_file(
        self,
        file_id: str,
        *,
        preset: TranscodePreset = TranscodePreset.XDJ_LOSSLESS_AUTO,
        mode: TranscodeMode = TranscodeMode.SIBLING_EXPORT,
        export_dir: Path | None = None,
        allowed_export_root: Path | None = None,
        safe_format: SafeFormat | None = None,
    ) -> TranscodeResult:
        """Transcode a FileAsset using polyphase resampling and copy approved tags.

        A safe_format sets the output format and its limits in place of the preset.
        """
        asset = self.repo.get_file_by_id(file_id)
        if asset is None:
            raise ValueError(f"FileAsset {file_id} not found in database.")
        source_path = Path(asset.current_path).resolve()
        if not source_path.exists():
            raise FileNotFoundError(f"Source audio file missing at {source_path}.")
        self._verify_audio_bounds(source_path)
        info = sf.info(str(source_path))
        if safe_format is None:
            target = self._resolve_target_params(asset, int(info.samplerate), preset)
        else:
            target = resolve_safe_target(int(info.samplerate), safe_format)
        if target[1] == MP3_SUBTYPE and int(info.channels) > MAX_MP3_CHANNELS:
            raise ValueError(
                f"'{source_path.name}' has {info.channels} channels. An MP3 holds at most two "
                "channels. Pick a lossless format."
            )
        self._refuse_untaggable_output(asset, info, target)
        target_sample_rate, target_subtype, target_extension, soundfile_format = target

        out_path = self._determine_output_path(
            source_path, target_extension, mode, export_dir, allowed_export_root
        )
        out_path.parent.mkdir(parents=True, exist_ok=True)

        record_id = self._execute_transcode_write(
            asset=asset,
            source_path=source_path,
            out_path=out_path,
            target_sample_rate=target_sample_rate,
            target_subtype=target_subtype,
            soundfile_format=soundfile_format,
            mode=mode,
        )

        return TranscodeResult(
            file_id=asset.id,
            source_path=source_path,
            output_path=out_path,
            target_sample_rate=target_sample_rate,
            target_subtype=target_subtype,
            change_record_id=record_id,
        )

    def _execute_transcode_write(
        self,
        *,
        asset: FileAsset,
        source_path: Path,
        out_path: Path,
        target_sample_rate: int,
        target_subtype: str,
        soundfile_format: str,
        mode: TranscodeMode,
    ) -> str | None:
        """Write resampled audio via a temp file, verify hash, and update journal if in-place."""
        temporary_output = out_path.with_name(
            f".{out_path.stem}.tmp_{uuid.uuid4().hex}{out_path.suffix}"
        )
        record: ChangeRecord | None = None
        if mode == TranscodeMode.IN_PLACE_BACKED_UP:
            record = self._backup_and_journal_in_place(asset, source_path, out_path)
        try:
            write_resampled_audio(
                source_path, temporary_output, target_sample_rate, target_subtype, soundfile_format
            )
            written_tags = self._apply_effective_tags_to_output(asset, temporary_output)
            self._check_output(
                source_path, temporary_output, target_sample_rate, target_subtype, written_tags
            )
            post_hash = compute_sha256(temporary_output)
            if out_path == source_path:
                temporary_output.replace(out_path)
            else:
                # The name check ran before the encode. A file can appear there meanwhile.
                move_to_new_path(temporary_output, out_path)
        except BaseException as error:
            temporary_output.unlink(missing_ok=True)
            if record is None and isinstance(error, OutputCheckError):
                # Sibling output journals no success. A refused output still leaves its cause.
                record = self._start_sibling_record(asset, source_path, out_path)
            if record is not None:
                record.operation_status = OperationStatus.FAILED
                record.error_message = f"{error.__class__.__name__}: {error}"
                self.repo.upsert_change_record(record)
            raise

        if record is not None:
            if source_path != out_path and source_path.exists():
                source_path.unlink()
            record.post_write_hash = post_hash
            record.operation_status = OperationStatus.COMPLETED
            self.repo.upsert_change_record(record)
            self._point_asset_at_output(asset, out_path, post_hash)
            return record.operation_id
        return None

    def _check_output(
        self,
        source_path: Path,
        output_path: Path,
        target_sample_rate: int,
        target_subtype: str,
        written_tags: dict[str, str],
    ) -> None:
        """Raise OutputCheckError unless the output holds the source audio and every tag."""
        check_output_audio(
            source_path,
            output_path,
            target_rate=target_sample_rate,
            lossless=target_subtype in PCM_SAMPLE_BYTES,
        )
        if not written_tags:
            return
        problems = list_tag_mismatches(self.tag_adapter.read_metadata(output_path), written_tags)
        if problems:
            raise OutputCheckError(
                f"The converted file failed its tag check: {'; '.join(problems)}. The original "
                "file is unchanged. Check the tags and try again."
            )

    def _start_sibling_record(
        self, asset: FileAsset, source_path: Path, out_path: Path
    ) -> ChangeRecord:
        """Build the journal record of a refused sibling output. It has no backup."""
        return ChangeRecord(
            operation_id=str(uuid.uuid4()),
            file_id=asset.id,
            previous_path=str(source_path),
            new_path=str(out_path),
            previous_tags=asset.original_tags.get("standard_tags", {}),
            written_tags={},
            backup_reference="",
            operation_status=OperationStatus.FAILED,
            timestamp=self._now_iso(),
        )

    def _point_asset_at_output(self, asset: FileAsset, out_path: Path, post_hash: str) -> None:
        """Store the path, hash, size, and format of the file that replaced the source.

        A later tag write compares the stored hash with the file on disk. A stale row makes
        that write refuse the file as externally modified.
        """
        asset.current_path = str(out_path)
        asset.content_hash = post_hash
        asset.file_size = out_path.stat().st_size
        asset.format = self.tag_adapter.detect_format(out_path)
        self.repo.upsert_file_asset(asset)

    def _verify_audio_bounds(self, source_path: Path) -> None:
        """Reject audio files exceeding size or duration safety caps before PCM decode."""
        size_bytes = source_path.stat().st_size
        if size_bytes > MAX_TRANSCODE_FILE_BYTES:
            raise ValueError(
                f"Audio file '{source_path.name}' ({size_bytes} bytes) exceeds maximum "
                f"transcode limit ({MAX_TRANSCODE_FILE_BYTES} bytes)."
            )
        info = sf.info(str(source_path))
        if float(info.duration) > MAX_TRANSCODE_DURATION_SEC:
            raise ValueError(
                f"Audio file '{source_path.name}' duration ({info.duration:.1f}s) exceeds "
                f"maximum transcode limit ({MAX_TRANSCODE_DURATION_SEC:.0f}s)."
            )
        self._verify_decoded_size(
            source_path.name, int(info.channels), int(info.samplerate), int(info.frames)
        )

    def _verify_decoded_size(self, name: str, channels: int, sample_rate: int, frames: int) -> None:
        """Reject a declared stream shape whose decoded samples exceed the memory budget."""
        if channels <= 0 or channels > MAX_TRANSCODE_CHANNELS:
            raise ValueError(
                f"Audio file '{name}' declares {channels} channels; the transcoder accepts "
                f"1 to {MAX_TRANSCODE_CHANNELS}."
            )
        if sample_rate <= 0 or sample_rate > MAX_TRANSCODE_SAMPLE_RATE_HZ:
            raise ValueError(
                f"Audio file '{name}' declares a {sample_rate} Hz sample rate; the transcoder "
                f"accepts 1 to {MAX_TRANSCODE_SAMPLE_RATE_HZ} Hz."
            )
        decoded_samples = frames * channels
        if decoded_samples > MAX_TRANSCODE_DECODED_SAMPLES:
            raise ValueError(
                f"Audio file '{name}' decodes to {decoded_samples} samples, above the "
                f"transcode limit ({MAX_TRANSCODE_DECODED_SAMPLES}); split the file first."
            )

    def _resolve_target_params(
        self, asset: FileAsset, source_sample_rate: int, preset: TranscodePreset
    ) -> tuple[int, str, str, str]:
        """Determine (target_sample_rate, subtype, extension, sf_format) for preset."""
        if preset == TranscodePreset.FORCE_WAV_44K_16B:
            return SAMPLE_RATE_44K1, "PCM_16", ".wav", "WAV"
        if preset == TranscodePreset.FORCE_WAV_48K_24B:
            return SAMPLE_RATE_48K, "PCM_24", ".wav", "WAV"
        if preset == TranscodePreset.MP3_320_CBR:
            return _mp3_sample_rate(source_sample_rate), MP3_SUBTYPE, ".mp3", "MP3"

        target_sample_rate = (
            (SAMPLE_RATE_44K1 if (source_sample_rate % SAMPLE_RATE_44K1 == 0) else SAMPLE_RATE_48K)
            if source_sample_rate > SAMPLE_RATE_48K
            else source_sample_rate
        )

        if asset.format == AudioFormat.FLAC:
            return target_sample_rate, "PCM_24", ".flac", "FLAC"
        if asset.format == AudioFormat.AIFF:
            return target_sample_rate, "PCM_24", ".aiff", "AIFF"
        return target_sample_rate, "PCM_24", ".wav", "WAV"

    def _determine_output_path(
        self,
        source_path: Path,
        target_extension: str,
        mode: TranscodeMode,
        export_dir: Path | None,
        allowed_export_root: Path | None = None,
    ) -> Path:
        """Validate and canonicalize destination file path for SIBLING_EXPORT or IN_PLACE."""
        if mode == TranscodeMode.IN_PLACE_BACKED_UP:
            candidate = source_path.with_suffix(target_extension).resolve()
            if candidate != source_path and candidate.exists():
                raise FileExistsError(
                    f"Target output file '{candidate.name}' already exists; refusing to overwrite."
                )
            return candidate
        if export_dir is None:
            destination_folder = source_path.parent.resolve()
            root_boundary = destination_folder
        else:
            if ".." in export_dir.parts:
                raise ValueError("Path traversal '..' is not permitted in export_dir.")
            destination_folder = export_dir.resolve()
            effective_root = allowed_export_root or self.allowed_export_root or destination_folder
            root_boundary = effective_root.resolve()
            if not destination_folder.is_relative_to(root_boundary):
                raise ValueError(
                    f"Export directory '{destination_folder}' escapes allowed root "
                    f"'{root_boundary}'."
                )
        out_path = (
            destination_folder / f"{source_path.stem}{SIBLING_OUTPUT_TAG}{target_extension}"
        ).resolve()
        if not out_path.is_relative_to(destination_folder):
            raise ValueError("Resolved output path escapes destination folder boundary.")
        if out_path.exists():
            # Checked before the encode, so a doomed transcode fails at once.
            raise FileExistsError(
                f"Output file '{out_path.name}' already exists; refusing to overwrite. Move or "
                "rename it and retry."
            )
        return out_path

    def _backup_and_journal_in_place(
        self, asset: FileAsset, source_path: Path, out_path: Path
    ) -> ChangeRecord:
        """Create a SHA-256 verified backup and IN_PROGRESS ChangeRecord before replacement."""
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        operation_id = str(uuid.uuid4())
        backup_path = operation_backup_path(
            self.backup_dir,
            asset.id,
            operation_id,
            portable_backup_name(source_path.name),
            kind="transcode",
        )
        pre_hash = compute_sha256(source_path)
        copy_to_new_verified_file(source_path, backup_path, pre_hash)
        record = ChangeRecord(
            operation_id=operation_id,
            file_id=asset.id,
            previous_path=str(source_path),
            new_path=str(out_path),
            previous_tags=asset.original_tags.get("standard_tags", {}),
            written_tags={},
            backup_reference=str(backup_path),
            operation_status=OperationStatus.IN_PROGRESS,
            timestamp=self._now_iso(),
            pre_write_hash=pre_hash,
        )
        self.repo.upsert_change_record(record)
        return record

    def _effective_tags(self, asset: FileAsset) -> dict[str, str]:
        """Return the original standard tags merged with the user-approved fields."""
        standard_tags = dict(asset.original_tags.get("standard_tags", {}))
        approved = approved_values_to_write(self.repo.get_approved_fields_map(asset.id))
        return {**standard_tags, **approved}

    def _refuse_untaggable_output(
        self, asset: FileAsset, info: Any, target: tuple[int, str, str, str]
    ) -> None:
        """Refuse before decoding when the tag write would refuse the uncompressed output.

        The tag writer reads the whole file and refuses one above MAX_WAV_REWRITE_BYTES.
        A long WAV or AIFF output passes that size, so the transcode would fail only after
        the full decode, resample, and encode. FLAC output stays compressed.
        """
        target_sample_rate, target_subtype, _target_extension, soundfile_format = target
        bytes_per_sample = PCM_SAMPLE_BYTES.get(target_subtype)
        # Only the PCM subtypes have a fixed sample size. An MP3 of legal length stays small.
        if soundfile_format == "FLAC" or bytes_per_sample is None:
            return
        output_frames = math.ceil(int(info.frames) * target_sample_rate / int(info.samplerate))
        sample_bytes = output_frames * int(info.channels) * bytes_per_sample
        estimated_bytes = sample_bytes + OUTPUT_CONTAINER_OVERHEAD_BYTES
        if estimated_bytes <= MAX_WAV_REWRITE_BYTES or not self._effective_tags(asset):
            return
        raise ValueError(
            f"The {soundfile_format} output of '{Path(asset.current_path).name}' would hold about "
            f"{estimated_bytes} bytes, past the {MAX_WAV_REWRITE_BYTES}-byte tag write limit. "
            "Pick a FLAC output or split the file, then retry."
        )

    def _apply_effective_tags_to_output(self, asset: FileAsset, out_path: Path) -> dict[str, str]:
        """Write the original tags merged with user-approved fields. Return what was written."""
        effective = self._effective_tags(asset)
        if not effective:
            return {}
        output_tags = self.tag_adapter.format_output_tags(effective)
        self.tag_adapter._write_tags_by_format(out_path, output_tags)
        return output_tags
