"""Shared setup for the in-place FLAC to WAV transcode recovery and restore tests.

Each setup imports one real FLAC file into an in-memory library. The transcoder and the
write service share one backup folder, as the application wires them.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.adapters.transcoder.safe_transcoder import (
    SafeTranscoderAdapter,
    TranscodeMode,
    TranscodePreset,
    TranscodeResult,
)
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.hashing import compute_sha256
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.write_service import WriteService
from tests.fixtures.audio_factory import create_flac_fixture

IN_MEMORY_DATABASE = ":memory:"
CRATE_FOLDER = "crate"
BACKUP_FOLDER = "backups"
SOURCE_NAME = "track.flac"
TRANSCODED_SUFFIX = ".wav"
SOURCE_DURATION_SEC = 1.0
# The transcoder names its encode target with this marker before the move into place.
TEMPORARY_OUTPUT_GLOB = ".*.tmp_*"
PRE_RESTORE_WAV_GLOB = f"*_pre_restore_*{TRANSCODED_SUFFIX}"


@dataclass
class FormatChangeSetup:
    """One imported FLAC source with the services that transcode and restore it."""

    repo: Repository
    transcoder: SafeTranscoderAdapter
    writer: WriteService
    source: Path
    file_id: str
    original_hash: str
    original_size: int
    backup_dir: Path

    @property
    def transcoded(self) -> Path:
        """Return the WAV path that the in-place transcode writes beside the source."""
        return self.source.with_suffix(TRANSCODED_SUFFIX)

    @property
    def crate(self) -> Path:
        """Return the folder that holds the source file."""
        return self.source.parent


def build_format_change_setup(tmp_path: Path) -> Iterator[FormatChangeSetup]:
    """Yield a FormatChangeSetup below tmp_path and close its database afterward."""
    root = tmp_path.resolve()
    database = DatabaseManager(IN_MEMORY_DATABASE)
    repo = Repository(database)
    source_path = root / CRATE_FOLDER / SOURCE_NAME
    source = create_flac_fixture(source_path, duration_sec=SOURCE_DURATION_SEC)
    report = ImportService(repo, MetadataTagAdapter()).import_paths([source])
    backup_dir = root / BACKUP_FOLDER
    yield FormatChangeSetup(
        repo=repo,
        transcoder=SafeTranscoderAdapter(repo, backup_dir=backup_dir),
        writer=WriteService(repo, backup_dir=backup_dir),
        source=source,
        file_id=report.imported_files[0].id,
        original_hash=compute_sha256(source),
        original_size=source.stat().st_size,
        backup_dir=backup_dir,
    )
    database.close()


def transcode_in_place_to_wav(setup: FormatChangeSetup) -> TranscodeResult:
    """Run the backed-up in-place transcode that changes the FLAC source into a WAV file."""
    return setup.transcoder.transcode_file(
        setup.file_id,
        preset=TranscodePreset.FORCE_WAV_44K_16B,
        mode=TranscodeMode.IN_PLACE_BACKED_UP,
    )


def visible_crate_files(setup: FormatChangeSetup) -> list[str]:
    """Return the sorted names of the non-hidden files in the source folder."""
    return sorted(path.name for path in setup.crate.iterdir() if not path.name.startswith("."))


def temporary_outputs(setup: FormatChangeSetup) -> list[Path]:
    """Return every transcode temporary file left in the source folder."""
    return list(setup.crate.glob(TEMPORARY_OUTPUT_GLOB))
