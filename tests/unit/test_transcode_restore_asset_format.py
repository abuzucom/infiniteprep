"""A restored format-changing transcode stores the format and size of the original file.

The in-place FLAC to WAV transcode stores the WAV format and size on the library row. A
later restore of that operation puts the FLAC back on disk. The row then describes the
FLAC again. The library view and the next write read the true file type and size.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from infiniteprep.domain.enums import AudioFormat
from tests.unit.transcode_restore_support import (
    FormatChangeSetup,
    build_format_change_setup,
    transcode_in_place_to_wav,
)


@pytest.fixture
def setup(tmp_path: Path) -> Iterator[FormatChangeSetup]:
    """Yield one imported FLAC source with its transcoder and write service."""
    yield from build_format_change_setup(tmp_path)


def test_restore_operation_resets_format_size(setup: FormatChangeSetup) -> None:
    """After a restore the library row holds the FLAC format and the FLAC file size."""
    result = transcode_in_place_to_wav(setup)
    assert result.change_record_id is not None
    transcoded_asset = setup.repo.get_file_by_id(setup.file_id)
    assert transcoded_asset is not None
    assert transcoded_asset.format == AudioFormat.WAV

    setup.writer.restore_operation(result.change_record_id)

    asset = setup.repo.get_file_by_id(setup.file_id)
    assert asset is not None
    assert asset.format == AudioFormat.FLAC
    assert asset.file_size == setup.original_size
    assert asset.file_size == setup.source.stat().st_size
